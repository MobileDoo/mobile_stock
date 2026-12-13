from odoo import _, api, models
from odoo.tools import float_round


class MobileFormSpec(models.AbstractModel):
    _inherit = 'mobile.form.spec'

    @api.model
    def _name_search_extras(self, comodel, ids):
        """The stock under each product to pick (API 1.27): a salesperson adding a product to a quotation sees at once
        whether it can be delivered, without calling the warehouse. Free quantity (on hand minus reserved) of the
        warehouse of the context when there is one; incoming quantity when nothing is free."""
        extras = super()._name_search_extras(comodel, ids)
        if comodel._name not in ('product.product', 'product.template'):
            return extras
        # Read with sudo: a salesperson may not read stock quants, and only the quantities of products they can
        # already see are given.
        products = comodel.sudo().browse(ids)
        for product in products:
            storable = product.is_storable if 'is_storable' in product._fields else product.type == 'product'
            if not storable:
                continue
            uom = product.uom_id
            rounding = getattr(uom, 'rounding', 0) or 0.01  # Odoo 20: no rounding on the unit
            free = float_round(product.free_qty, precision_rounding=rounding)
            incoming = float_round(product.incoming_qty, precision_rounding=rounding)
            if free > 0:
                extras[product.id] = {'text': _('%(qty)s %(uom)s available', qty=_number(free), uom=uom.name),
                                      'tone': 'success'}
            elif incoming > 0:
                extras[product.id] = {'text': _('Out of stock, %(qty)s %(uom)s coming', qty=_number(incoming),
                                                uom=uom.name), 'tone': 'warning'}
            else:
                extras[product.id] = {'text': _('Out of stock'), 'tone': 'danger'}
        return extras

    @api.model
    def _name_search_extras_changed(self, comodel, since):
        """Products whose stock moved since `since` (a move done, reserved or planned): their line changed."""
        ids = super()._name_search_extras_changed(comodel, since)
        if comodel._name != 'product.product':
            return ids
        moves = self.env['stock.move'].sudo().search([('write_date', '>=', since)])
        return list(set(ids) | set(moves.product_id.ids))


def _number(value):
    return ('%d' % value) if float(value).is_integer() else ('%g' % value)
