"""Labels printed from the app: products, lots / serial numbers, stock locations.

Odoo draws the label (label_draw.py) and hands it to the phone, which sends it to the printer over the warehouse network:
an Odoo in the cloud cannot reach that printer. Records are read with the user's own rights.
"""
import ipaddress

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools.misc import format_date, formatLang

from .label_draw import DOTS_PER_MM, LabelTooSmall, NoFont, draw_label, ean13_check_digit, to_png, to_zpl

KINDS = {'product.product': 'product', 'stock.lot': 'lot', 'stock.location': 'location'}
MAX_COPIES = 500
PRIVATE_NETWORKS = [ipaddress.ip_network(n) for n in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '169.254.0.0/16')]
# Raw printing (9100-9109) and mobile Zebra printers (6101). The app sends to these ports only (LabelPrinter).
PORTS = set(range(9100, 9110)) | {6101}


class MobileLabelTemplate(models.Model):
    _name = 'mobile.label.template'
    _description = 'Label Template'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    active = fields.Boolean(default=True)
    sequence = fields.Integer(default=10)
    company_id = fields.Many2one('res.company', help="Empty: every company.")
    kind = fields.Selection([('product', 'Product'), ('lot', 'Lot / serial number'), ('location', 'Stock location')],
                            string='Label for', required=True, default='product')
    width = fields.Integer('Width (mm)', required=True, default=50)
    height = fields.Integer('Height (mm)', required=True, default=30)
    columns = fields.Integer('Labels per row', required=True, default=1, help="Rolls with 2 or 3 labels side by side.")
    column_gap = fields.Integer('Gap between them (mm)', default=2)
    code_type = fields.Selection([('qr', 'QR code'), ('barcode', 'Barcode')], string='Code', required=True, default='qr')
    layout = fields.Selection([('left', 'Code on the left, text on the right'), ('top', 'Code above, text below')],
                              required=True, default='left', help="A barcode is always above the text.")
    text_size = fields.Selection([('small', 'Small'), ('medium', 'Medium'), ('large', 'Large')], required=True, default='medium')
    show_name = fields.Boolean('Product / location name', default=True)
    show_reference = fields.Boolean('Internal reference', default=True)
    show_price = fields.Boolean('Sales price')
    show_uom = fields.Boolean('Unit of measure')
    show_expiry = fields.Boolean('Expiration date', help="Lots, when Odoo follows expiration dates.")
    show_company = fields.Boolean('Company name')
    note = fields.Char('Fixed text', translate=True)
    preview = fields.Binary(compute='_compute_preview')
    preview_error = fields.Char(compute='_compute_preview')

    @api.constrains('width', 'height', 'columns', 'column_gap')
    def _check_sizes(self):
        for template in self:
            if not (20 <= template.width <= 110 and 10 <= template.height <= 150):
                raise ValidationError(_('A label is 20 to 110 mm wide and 10 to 150 mm high.'))
            if not 1 <= template.columns <= 4 or not 0 <= template.column_gap <= 20:
                raise ValidationError(_('A row has 1 to 4 labels, at most 20 mm apart.'))

    @api.depends('kind', 'width', 'height', 'code_type', 'layout', 'text_size', 'show_name', 'show_reference', 'show_price',
                 'show_uom', 'show_expiry', 'show_company', 'note')
    def _compute_preview(self):
        for template in self:
            template.preview = template.preview_error = False
            if not (20 <= template.width <= 110 and 10 <= template.height <= 150):
                continue
            try:
                template.preview = to_png(template._draw(template._sample_values()))
            except UserError as error:
                template.preview_error = str(error)

    def _sample_values(self):
        return {
            'code': {'lot': 'LOT-0001', 'location': 'WH/Stock/A-01'}.get(self.kind, '8934588012112'),
            'name': {'location': _('Shelf A-01')}.get(self.kind, _('Sample product 500 ml')),
            'reference': 'REF-0001', 'price': formatLang(self.env, 25000, currency_obj=self.env.company.currency_id),
            'uom': _('Unit'), 'lot': 'LOT-0001', 'expiry': format_date(self.env, fields.Date.context_today(self)),
            'company': self.env.company.name,
        }

    def _draw(self, values, dpi='203'):
        """The label of `values` (_label_values) as a picture."""
        self.ensure_one()
        texts = []
        if self.show_name and values.get('name'):
            texts.append((values['name'], 1.0, True, 2))
        if self.kind == 'lot' and self.code_type == 'qr' and values.get('lot'):
            texts.append((values['lot'], 1.0, False, 1))  # under a barcode the number is printed anyway
        if self.kind != 'location' and self.show_reference and values.get('reference'):
            texts.append((values['reference'], 0.85, False, 1))
        if self.kind != 'location' and self.show_price and values.get('price'):
            price = values['price'] + (f" / {values['uom']}" if self.show_uom and values.get('uom') else '')
            texts.append((price, 1.25, True, 1))
        elif self.kind != 'location' and self.show_uom and values.get('uom'):
            texts.append((values['uom'], 0.85, False, 1))
        if self.kind == 'lot' and self.show_expiry and values.get('expiry'):
            texts.append((_('Exp. %s', values['expiry']), 0.85, False, 1))
        if self.show_company and values.get('company'):
            texts.append((values['company'], 0.75, False, 1))
        if self.note:
            texts.append((self.note, 0.75, False, 2))
        try:
            return draw_label(self.width, self.height, dpi, values['code'], self.code_type, self.layout, texts, self.text_size,
                              self.env.lang)
        except NoFont as error:
            raise UserError(_('“%s” cannot be printed: the Odoo server has no font for these letters. '
                              'Install one on the server, e.g. the package fonts-noto-core.', error.args[0])) from error
        except LabelTooSmall as error:
            raise UserError({
                'code': _('The label is too small for the code %s: choose a QR code or a larger label.', values['code']),
                'charset': _('%s cannot be printed as a barcode: choose a QR code.', values['code']),
            }.get(error.args[0]) or _('The text does not fit on the label: print less or choose a larger label.')) from error


class MobileLabelPrinter(models.Model):
    _name = 'mobile.label.printer'
    _description = 'Label Printer'
    _order = 'sequence, id'

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    sequence = fields.Integer(default=10)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    warehouse_id = fields.Many2one('stock.warehouse', help="Where it stands, shown in the app.")
    host = fields.Char('IP address', required=True, help="Address of the printer in the warehouse network, e.g. 192.168.1.50.")
    port = fields.Integer(required=True, default=9100)
    dpi = fields.Selection([('203', '203 dpi'), ('300', '300 dpi')], string='Resolution', required=True, default='203')

    @api.constrains('host', 'port')
    def _check_address(self):
        for printer in self:
            try:
                address = ipaddress.IPv4Address((printer.host or '').strip())
            except ValueError:
                address = None
            if not address or not any(address in network for network in PRIVATE_NETWORKS):
                raise ValidationError(_('Give the IP address of the printer in your own network, e.g. 192.168.1.50.'))
            if printer.port not in PORTS:
                raise ValidationError(_('Label printers listen on port 9100 (9100 to 9109, or 6101).'))


class MobileLabelService(models.AbstractModel):
    _name = 'mobile.label.service'
    _description = 'Mobile Label Service'

    @api.model
    def _record(self, model, record_id):
        # `search`: the rights and the companies of the user apply, on every Odoo version.
        record = self.env[model].with_context(active_test=False).search([('id', '=', record_id)])
        if not record:
            raise UserError(_('This record does not exist anymore.'))
        return record

    @api.model
    def _templates(self, model):
        return self.env['mobile.label.template'].search(
            [('kind', '=', KINDS[model]), ('company_id', 'in', [False, self.env.company.id])])

    @api.model
    def _printers(self):
        return self.env['mobile.label.printer'].search([('company_id', '=', self.env.company.id)])

    @api.model
    def _may_write_products(self):
        Product = self.env['product.product']
        return Product.has_access('write') if hasattr(Product, 'has_access') \
            else Product.check_access_rights('write', raise_exception=False)

    @api.model
    def _code(self, record):
        """What the code of the label says: exactly what the app and handheld scanners look up. False: nothing to print."""
        if record._name == 'stock.lot':
            return record.name
        if record._name == 'stock.location':
            return record.barcode or record.complete_name
        if record.barcode:
            return record.barcode
        reference = (record.default_code or '').strip()
        # Two products with the same reference: scanning it could find the other one.
        if reference and self.env['product.product'].search_count([('default_code', '=', reference)]) <= 1:
            return reference
        return False

    @api.model
    def _label_values(self, record):
        code = self._code(record)
        if not code:
            raise UserError(_('%s has no barcode yet: ask the warehouse manager to give it one.', record.display_name))
        values = {'code': code, 'company': self.env.company.name}
        if record._name == 'stock.location':
            return dict(values, name=record.complete_name if record.barcode else record.name)
        product = record if record._name == 'product.product' else record.product_id
        values.update({
            'name': product.with_context(display_default_code=False).display_name,
            'reference': product.default_code if product.default_code != code else False,
            'price': formatLang(self.env, product.lst_price, currency_obj=product.currency_id),
            'uom': product.uom_id.name,
        })
        if record._name == 'stock.lot':
            expiry = record.expiration_date if 'expiration_date' in record._fields else False
            values.update({'lot': record.name, 'expiry': format_date(self.env, expiry) if expiry else False})
        elif product.default_code == code:
            values['reference'] = code  # the code itself, readable
        return values

    @api.model
    def _options(self, model, record_id):
        record = self._record(model, record_id)
        has_code = bool(self._code(record))
        return {
            'templates': [{'id': t.id, 'name': t.name, 'width_mm': t.width, 'height_mm': t.height} for t in self._templates(model)],
            'printers': [{'id': p.id, 'name': p.name, 'warehouse': p.warehouse_id.name or False} for p in self._printers()],
            'has_code': has_code,
            'can_create_code': not has_code and model == 'product.product' and self._may_write_products(),
            'max_copies': MAX_COPIES,
        }

    @api.model
    def _chosen(self, model, template_id, printer_id):
        template = self._templates(model).filtered(lambda t: t.id == template_id)
        if not template:
            raise UserError(_('This label template does not exist anymore.'))
        printer = self._printers().filtered(lambda p: p.id == printer_id)
        if printer_id and not printer:
            raise UserError(_('This label printer does not exist anymore.'))
        return template, printer

    @api.model
    def _preview(self, model, record_id, template_id, printer_id=None):
        template, printer = self._chosen(model, template_id, printer_id)
        image = template._draw(self._label_values(self._record(model, record_id)), printer.dpi or '203')
        return {'png': to_png(image), 'width_mm': template.width, 'height_mm': template.height}

    @api.model
    def _print(self, model, record_id, template_id, printer_id, copies):
        if not 1 <= copies <= MAX_COPIES:
            raise UserError(_('Print 1 to %s labels at a time.', MAX_COPIES))
        template, printer = self._chosen(model, template_id, printer_id)
        image = template._draw(self._label_values(self._record(model, record_id)), printer.dpi)
        gap = template.column_gap * DOTS_PER_MM[printer.dpi]
        return {'zpl': to_zpl(image, copies, template.columns, gap), 'host': printer.host.strip(), 'port': printer.port,
                'copies': copies}

    @api.model
    def _create_code(self, product_id):
        """An EAN-13 starting with 20 (codes for use inside a company), made from the product's id."""
        product = self._record('product.product', product_id)
        if not product.barcode:
            for attempt in range(10):
                digits = f'20{product.id % 10**9:09d}{attempt}'
                code = digits + ean13_check_digit(digits)
                # Any product of any company, packagings...: what a scan would find.
                if self.env['mobile.stock.service'].sudo()._find(code)[0] == 'none':
                    break
            else:
                raise UserError(_('No free internal barcode for %s: enter one in Odoo.', product.display_name))
            product.write({'barcode': code})  # with the user's rights
        return {'barcode': product.barcode}
