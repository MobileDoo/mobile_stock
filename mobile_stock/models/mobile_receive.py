"""Receiving with the phone on a stand: goods pass under the camera, the phone counts them and tells Odoo in the background.

The phone counts by itself (the sound cannot wait for the network) and sends what was counted since the last time, in
batches: a batch sent twice because its answer was lost counts once, and what two people count on one receipt adds up.

Quantities here are in the unit of the product, whatever the unit of the order: one bottle is not 0.09 dozen.
The file is the same for every Odoo version.
"""
import json

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare

MAX_RECEIVE_LINES = 200


class MobileProductCode(models.Model):
    """What suppliers print on their goods when Odoo does not know it: assigned once on the phone."""
    _name = 'mobile.product.code'
    _description = 'Additional Product Code'
    _order = 'confirmed, id desc'
    _rec_name = 'code'

    code = fields.Char(required=True, index=True)
    product_id = fields.Many2one('product.product', required=True, ondelete='cascade', index=True)
    quantity = fields.Float('Units per scan', required=True, default=1.0, help="24 for the code of a box of 24.")
    confirmed = fields.Boolean(
        default=True, help="Not confirmed: assigned by a clerk, used on that receipt only. Confirmed: known everywhere in the app.")
    partner_id = fields.Many2one('res.partner', 'Supplier')
    picking_id = fields.Many2one('stock.picking', 'Assigned on', ondelete='set null', index=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)

    @api.constrains('code', 'product_id', 'quantity', 'confirmed', 'company_id')
    def _check_code(self):
        for record in self:
            if record.quantity <= 0:
                raise ValidationError(_('A code stands for at least one unit.'))
            if not record.confirmed:
                continue
            other = self.search([('code', '=', record.code), ('confirmed', '=', True), ('id', '!=', record.id),
                                 ('company_id', '=', record.company_id.id)], limit=1).product_id
            other = other or self.env['mobile.stock.service']._barcode_product(record.code)
            if other and other != record.product_id:
                raise ValidationError(_('%(code)s already is a code of %(product)s.', code=record.code,
                                        product=other.display_name))


class MobileReceiveBatch(models.Model):
    """Batches already received, with their answer: the phone sends one again when the answer was lost."""
    _name = 'mobile.receive.batch'
    _description = 'Received Batch of Counts'

    batch = fields.Char(required=True)
    picking_id = fields.Many2one('stock.picking', required=True, ondelete='cascade', index=True)
    failed = fields.Text()

    def init(self):
        self.env.cr.execute("""CREATE UNIQUE INDEX IF NOT EXISTS mobile_receive_batch_unique
                               ON mobile_receive_batch (picking_id, batch)""")

    @api.model
    def _start(self, picking, batch):
        # The same batch arriving twice at once: the second insert waits for the first one, then PostgreSQL refuses it as a
        # concurrent update, and Odoo runs the request again: this time the batch is found.
        self.env.cr.execute("""INSERT INTO mobile_receive_batch (picking_id, batch, create_uid, create_date)
                               VALUES (%s, %s, %s, now() at time zone 'UTC')
                               ON CONFLICT (picking_id, batch) DO NOTHING RETURNING id""", (picking.id, batch, self.env.uid))
        return self.browse(self.env.cr.fetchone()[0])

    @api.autovacuum
    def _gc_batches(self):
        self.sudo().search([('create_date', '<', fields.Datetime.subtract(fields.Datetime.now(), days=30))]).unlink()


class MobileStockService(models.AbstractModel):
    _inherit = 'mobile.stock.service'

    # ------------------------------------------------------------------
    # Units: the phone counts pieces, the order may be in dozens
    # ------------------------------------------------------------------

    @api.model
    def _uom_of(self, move):
        return move.uom_id if 'uom_id' in move._fields else move.product_uom

    @api.model
    def _to_line_uom(self, move, units):
        return move.product_id.uom_id._compute_quantity(units, self._uom_of(move), rounding_method='HALF-UP')

    @api.model
    def _units(self, move, quantity):
        """A quantity of the line in units of the product: 0.42 dozen, once 5 pieces, is 5 pieces again."""
        exact = self._uom_of(move)._compute_quantity(quantity, move.product_id.uom_id, round=False)
        whole = float(round(exact))
        if float_compare(self._to_line_uom(move, whole), quantity, precision_digits=5) == 0:
            return whole
        return round(exact, 5)

    # ------------------------------------------------------------------
    # Codes
    # ------------------------------------------------------------------

    @api.model
    def _barcode_product(self, code):
        """The product a barcode of Odoo itself belongs to (its own, or one of its boxes)."""
        product = self.env['product.product'].search([('barcode', '=', code)], limit=1)
        if product:
            return product
        Box = self.env['product.packaging' if 'product.packaging' in self.env else 'product.uom']
        return Box.search([('barcode', '=', code)], limit=1).product_id

    @api.model
    def _find(self, code):
        kind, record, quantity = super()._find(code)
        if kind == 'none':
            extra = self.env['mobile.product.code'].search([
                ('code', '=', (code or '').strip()), ('confirmed', '=', True), ('company_id', '=', self.env.company.id)], limit=1)
            if extra:
                return 'product', extra.product_id, extra.quantity
        return kind, record, quantity

    @api.model
    def _product_codes(self, products):
        codes = super()._product_codes(products)
        for extra in self.env['mobile.product.code'].search([
                ('product_id', 'in', products.ids), ('confirmed', '=', True), ('company_id', '=', self.env.company.id)]):
            codes[extra.product_id.id].append({'code': extra.code, 'quantity': extra.quantity})
        return codes

    @api.model
    def _receive_codes(self, picking, products):
        """Every code of the goods of a receipt: Odoo's, those assigned on it, the references of its supplier."""
        codes = self._product_codes(products)
        for extra in self.env['mobile.product.code'].search([
                ('picking_id', '=', picking.id), ('confirmed', '=', False), ('product_id', 'in', products.ids)]):
            codes[extra.product_id.id].append({'code': extra.code, 'quantity': extra.quantity})
        supplier = picking.partner_id.commercial_partner_id
        if supplier:
            taken = {c['code'] for rows in codes.values() for c in rows} | set(products.mapped('default_code'))
            references = {}
            for info in self.env['product.supplierinfo'].search([
                    ('partner_id', 'child_of', supplier.id), ('product_code', '!=', False),
                    ('product_tmpl_id', 'in', products.product_tmpl_id.ids)]):
                variants = info.product_id or info.product_tmpl_id.product_variant_ids
                # A reference of several variants says nothing about which one is here.
                references.setdefault(info.product_code.strip(), set()).update(variants.ids)
            for code, ids in references.items():
                if code and code not in taken and len(ids) == 1 and ids <= set(products.ids):
                    codes[next(iter(ids))].append({'code': code, 'quantity': 1.0})
        return codes

    # ------------------------------------------------------------------
    # The receipt
    # ------------------------------------------------------------------

    @api.model
    def _get_receipt(self, picking_id):
        picking = self._get_picking(picking_id)
        if picking.picking_type_code != 'incoming':
            raise UserError(_('%s is not a receipt.', picking.name))
        return picking

    @api.model
    def _receive_moves(self, picking):
        return picking.move_ids.filtered(lambda m: m.state != 'cancel').sorted(lambda m: (m.sequence, m.id))

    @api.model
    def _receive_state(self, picking):
        lines = []
        for move in self._receive_moves(picking):
            tracked = move.product_id.tracking in ('lot', 'serial')
            lots = {}
            for ml in move.move_line_ids if tracked and move.picked else []:
                name = ml.lot_id.name or ml.lot_name
                if name:
                    lots[name] = lots.get(name, 0.0) + ml.quantity
            lines.append({
                'move_id': move.id,
                'product_id': move.product_id.id,
                'demand': self._units(move, move.product_uom_qty),
                'quantity': self._units(move, self._counted(move)),
                'lots': [{'name': name, 'quantity': self._units(move, quantity)} for name, quantity in lots.items()],
                'lots_needed': tracked and not self._lot_optional(move),
            })
        return {'picking': self._picking_data(picking), 'lines': lines}

    @api.model
    def _receive_open(self, picking_id):
        picking = self._get_receipt(picking_id)
        products = self._receive_moves(picking).product_id
        codes = self._receive_codes(picking, products)
        return dict(self._receive_state(picking), products=[dict(self._product_ref(p), codes=codes[p.id]) for p in products])

    @api.model
    def _receive_line(self, picking, line):
        move = self._receive_moves(picking).filtered(lambda m: m.id == line['move_id'])
        if not move:
            raise UserError(_('This line is not on the transfer.'))
        name = line['lot'].strip()
        if move.product_id.tracking in ('lot', 'serial') and not self._lot_optional(move):
            if not name:
                raise UserError(_('%s is tracked by lot / serial number: scan or choose the lot.', move.product_id.display_name))
            now = self._units(move, self._lot_counted(move, name))
            if move.product_id.tracking == 'serial' and now and line['add'] > 0:
                raise UserError(_('Serial number %s is already on this transfer.', name))
            self._set_lot_quantity(move, name, self._to_line_uom(move, max(now + line['add'], 0.0)))
        else:
            now = self._units(move, self._counted(move))
            self._set_move_quantity(move, self._to_line_uom(move, max(now + line['add'], 0.0)))

    @api.model
    def _lot_counted(self, move, name):
        return sum(self._lot_lines(move, self._lot_of(move.product_id, name), name).mapped('quantity')) if move.picked else 0.0

    @api.model
    def _receive_save(self, picking_id, batch, lines):
        picking = self._get_receipt(picking_id)
        Batch = self.env['mobile.receive.batch'].sudo()
        known = Batch.search([('picking_id', '=', picking.id), ('batch', '=', batch)], limit=1)
        if known:
            return dict(self._receive_state(picking), failed=json.loads(known.failed or '[]'))
        if picking.state in ('done', 'cancel', 'draft'):
            raise UserError(_('This transfer cannot be changed anymore.'))
        received = Batch._start(picking, batch)
        failed = []
        for line in lines:
            try:
                # One line Odoo refuses must not lose the others.
                with self.env.cr.savepoint():
                    self._receive_line(picking, line)
            except (UserError, ValidationError) as error:
                failed.append(dict(line, message=str(error)))
        received.failed = json.dumps(failed)
        return dict(self._receive_state(picking), failed=failed)

    @api.model
    def _receive_assign(self, picking_id, code, product_id, quantity):
        """An unknown code gets its product: for good by an administrator, for this receipt by a clerk until confirmed."""
        picking = self._get_receipt(picking_id)
        product = self._receive_moves(picking).product_id.filtered(lambda p: p.id == product_id)
        code = (code or '').strip()
        if not product:
            raise UserError(_('This product is not on the receipt.'))
        if not code:
            raise UserError(_('Nothing was scanned.'))
        Code = self.env['mobile.product.code']
        company = picking.company_id
        confirmed = Code.search([('code', '=', code), ('confirmed', '=', True), ('company_id', '=', company.id)], limit=1)
        owner = confirmed.product_id or self._barcode_product(code)
        if owner:
            if owner != product:
                raise UserError(_('%(code)s already is a code of %(product)s.', code=code, product=owner.display_name))
            # Known since the receipt was opened: what Odoo says, not what was typed.
            quantity = next(c['quantity'] for c in self._product_codes(product)[product.id] if c['code'] == code)
            return {'code': code, 'quantity': quantity, 'confirmed': True}
        manager = self.env.user.has_group('stock.group_stock_manager')
        values = {'code': code, 'product_id': product.id, 'quantity': quantity, 'confirmed': manager, 'picking_id': picking.id,
                  'partner_id': picking.partner_id.commercial_partner_id.id, 'company_id': company.id}
        # Clerks have no right on the table: they only assign, and only to goods of a receipt they process.
        mine = Code.sudo().search([('code', '=', code), ('picking_id', '=', picking.id), ('confirmed', '=', False)], limit=1)
        if mine:
            mine.write(values)
        else:
            Code.sudo().create(values)
        return {'code': code, 'quantity': quantity, 'confirmed': manager}
