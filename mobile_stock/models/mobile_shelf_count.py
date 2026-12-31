"""Counting a whole shelf on the phone: what Odoo has there, then the counts of the shelf in one go.

The phone counts by itself (scans keep working without network) and compares before anything is written. Each count comes
with the stock the phone knew (`expected`): goods moved meanwhile are asked again instead of being overwritten, and the
same counts sent twice change nothing.

Only loose goods of the company are counted: what is in a package or belongs to someone else is reported, never written.
The file is the same for every Odoo version.
"""
from odoo import _, api, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare

# Over this, a "shelf" is a whole warehouse: the phone asks product by product, and does not look for missing ones.
MAX_SHELF_LINES = 1000
MAX_SAVE_LINES = 500


def _same(a, b):
    return float_compare(a, b, precision_digits=5) == 0


class MobileStockService(models.AbstractModel):
    _inherit = 'mobile.stock.service'

    # ------------------------------------------------------------------
    # What Odoo has on the shelf
    # ------------------------------------------------------------------

    @api.model
    def _shelf_location(self, location_id):
        location = self.env['stock.location'].search([('id', '=', location_id), ('usage', '=', 'internal')])
        if not location:
            raise UserError(_('Choose a product and a stock location.'))
        return location

    @api.model
    def _is_counted(self, product):
        return product.is_storable if 'is_storable' in product._fields else product.type == 'product'

    @api.model
    def _shelf_quants(self, location, products=None):
        """The stock lines exactly there (not under it). Lines Odoo has not merged yet are merged, as the web does."""
        domain = [('location_id', '=', location.id)]
        if products is not None:
            domain.append(('product_id', 'in', products.ids))
        Quant = self.env['stock.quant']
        quants = Quant.search(domain)
        keys = [(q.product_id.id, q.lot_id.id, q.package_id.id, q.owner_id.id, q.company_id.id) for q in quants]
        if len(set(keys)) < len(keys):
            self.env.flush_all()
            Quant.sudo()._merge_quants()
            self.env.invalidate_all()
            quants = Quant.search(domain)
        return quants

    @api.model
    def _product_codes(self, products):
        """{product id: [{code, quantity}]}: the barcode, and those of its boxes with what they hold."""
        codes = {p.id: [{'code': p.barcode, 'quantity': 1.0}] if p.barcode else [] for p in products}
        if 'product.packaging' in self.env:
            for box in self.env['product.packaging'].search([('product_id', 'in', products.ids), ('barcode', '!=', False)]):
                codes[box.product_id.id].append({'code': box.barcode, 'quantity': box.qty or 1.0})
        else:  # since Odoo 19 boxes are units of measure with a barcode
            for box in self.env['product.uom'].search([('product_id', 'in', products.ids), ('barcode', '!=', False)]):
                quantity = box.uom_id._compute_quantity(1.0, box.product_id.uom_id) or 1.0
                codes[box.product_id.id].append({'code': box.barcode, 'quantity': quantity})
        return codes

    @api.model
    def _shelf_data(self, location, quants, products=None):
        loose = quants.filtered(lambda q: not q.package_id and not q.owner_id and (q.quantity or q.inventory_quantity_set))
        aside = quants.filtered(lambda q: (q.package_id or q.owner_id) and q.quantity)
        products = products if products is not None else loose.product_id
        codes = self._product_codes(products)
        return {
            'location': self._ref(location),
            'products': [dict(self._product_ref(p), codes=codes[p.id]) for p in products],
            'lines': [{
                'product_id': q.product_id.id,
                'lot': q.lot_id.name or False,
                'quantity': q.quantity,
                # A count waiting to be applied: saving replaces it.
                'counted': {'quantity': q.inventory_quantity, 'by': q.user_id.sudo().name or False}
                if q.inventory_quantity_set else False,
            } for q in loose],
            'skipped': [{
                'name': q.product_id.display_name, 'lot': q.lot_id.name or False, 'quantity': q.quantity,
                'reason': 'package' if q.package_id else 'owner',
            } for q in aside],
        }

    @api.model
    def _shelf(self, location_id):
        location = self._shelf_location(location_id)
        if self.env['stock.quant'].search_count([('location_id', '=', location.id)]) > MAX_SHELF_LINES:
            return {'location': self._ref(location), 'products': [], 'lines': [], 'skipped': [], 'truncated': True}
        return dict(self._shelf_data(location, self._shelf_quants(location)), truncated=False)

    @api.model
    def _shelf_find(self, location_id, code):
        """A code that is not on the list of the shelf: the product, with its stock on this very shelf."""
        location = self._shelf_location(location_id)
        kind, record, quantity = self._find(code)
        if kind == 'location':
            return {'type': 'location', 'location': self._ref(record)}
        if kind not in ('product', 'lot'):
            return {'type': 'none'}
        product = record.product_id if kind == 'lot' else record
        if not self._is_counted(product):
            raise UserError(_('%s is not a storable product: its stock is not counted.', product.display_name))
        data = self._shelf_data(location, self._shelf_quants(location, product), product)
        return dict(data, type='product', lot=record.name if kind == 'lot' else False, quantity=quantity)

    # ------------------------------------------------------------------
    # Saving
    # ------------------------------------------------------------------

    @api.model
    def _save_shelf_line(self, location, line):
        """The quant with its count written, or the quantity Odoo has now when it is not the one the phone knew."""
        product = self.env['product.product'].browse(line['product_id']).exists()
        if not product:
            raise UserError(_('This product does not exist anymore.'))
        if not self._is_counted(product):
            raise UserError(_('%s is not a storable product: its stock is not counted.', product.display_name))
        quantity, name = line['quantity'], (line['lot'] or '').strip()
        if quantity < 0:
            raise UserError(_('The quantity cannot be negative.'))
        tracked = product.tracking in ('lot', 'serial')
        if tracked and quantity and not name:
            raise UserError(_('%s is tracked by lot / serial number: scan or enter the lot.', product.display_name))
        if product.tracking == 'serial' and quantity > 1:
            raise UserError(_('%s is tracked by serial number: one unit per serial number.', product.display_name))
        lot = self._lot_of(product, name) if tracked and name else self.env['stock.lot']
        loose = self._shelf_quants(location, product).filtered(
            lambda q: not q.package_id and not q.owner_id and q.lot_id == lot)
        # A lot Odoo does not know has no stock (and an empty lot would find the goods without one).
        now = 0.0 if name and tracked and not lot else sum(loose.mapped('quantity'))
        if not _same(now, line['expected']) and not _same(now, quantity):
            return None, now
        if not quantity and not loose:  # nothing there, nothing in Odoo: no empty line or lot is created for it
            return loose, now
        values = {'product_id': product.id, 'location_id': location.id, 'inventory_quantity': quantity}
        if tracked and name:
            values['lot_id'] = (lot or self.env['stock.lot'].create(
                {'name': name, 'product_id': product.id, 'company_id': self.env.company.id})).id
        quant = self.env['stock.quant'].with_context(inventory_mode=True).create(values)
        quant.user_id = self.env.user
        return quant, now

    @api.model
    def _apply_counts(self, quants):
        if not quants:
            return
        # Every line was compared with the stock just before: nothing is left for the wizards of the web to ask.
        if isinstance(quants.action_apply_inventory(), dict):
            raise UserError(_('Odoo could not update the stock of this line: apply it in Odoo.'))

    @api.model
    def _save_shelf(self, location_id, lines, apply=False):
        location = self._shelf_location(location_id)
        if apply and not self.env.user.has_group('stock.group_stock_manager'):
            raise UserError(_('Only inventory administrators can apply counts.'))
        changed, failed, written = [], [], []

        def key(line):
            return {'product_id': line['product_id'], 'lot': line['lot'] or False}
        # One line Odoo refuses must not lose the others: each has its own savepoint.
        for line in lines:
            try:
                with self.env.cr.savepoint():
                    quant, now = self._save_shelf_line(location, line)
            except (UserError, ValidationError) as error:
                failed.append(dict(key(line), message=str(error)))
                continue
            if quant is None:
                changed.append(dict(key(line), quantity=now))
            else:
                written.append((line, quant))
        if apply and written:
            try:
                with self.env.cr.savepoint():
                    self._apply_counts(self.env['stock.quant'].union(*[quant for _line, quant in written]))
            except (UserError, ValidationError):
                # One of them is the reason: one by one, to know which.
                done = []
                for line, quant in written:
                    try:
                        with self.env.cr.savepoint():
                            self._apply_counts(quant)
                        done.append((line, quant))
                    except (UserError, ValidationError) as error:
                        failed.append(dict(key(line), message=str(error)))
                written = done
        return {'saved': len(written), 'applied': bool(apply), 'changed': changed, 'failed': failed}
