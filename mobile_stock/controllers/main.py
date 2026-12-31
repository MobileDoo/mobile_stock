from odoo import http
from odoo.http import request

from odoo.addons.mobile_connector.controllers.utils import MobileApiError, mobile_route, require_access
from odoo.addons.mobile_stock.models.mobile_label import KINDS as LABEL_KINDS
from odoo.addons.mobile_stock.models.mobile_receive import MAX_RECEIVE_LINES
from odoo.addons.mobile_stock.models.mobile_shelf_count import MAX_SAVE_LINES


def _number(payload, key, required=True):
    value = payload.get(key)
    if value is None and not required:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        raise MobileApiError('bad_request', f'{key} must be a number')


def _id(payload, key):
    try:
        return int(payload[key])
    except (KeyError, TypeError, ValueError):
        raise MobileApiError('bad_request', f'{key} is required')


class MobileStockController(http.Controller):
    """Barcode work: lookup, transfers (lists/buttons: record service `picking`), inventory counts."""

    @mobile_route('/mobile/api/v1/stock/summary')
    def summary(self, payload):
        require_access('stock', 'view')
        return request.env['mobile.stock.service']._summary()

    @mobile_route('/mobile/api/v1/stock/lookup')
    def lookup(self, payload):
        require_access('stock', 'view')
        return request.env['mobile.stock.service']._lookup(payload.get('code'))

    @mobile_route('/mobile/api/v1/stock/locations')
    def locations(self, payload):
        require_access('stock', 'view')
        return request.env['mobile.stock.service']._locations()

    @mobile_route('/mobile/api/v1/stock/picking/get')
    def picking_get(self, payload):
        require_access('stock', 'view')
        service = request.env['mobile.stock.service']
        return service._picking_data(service._get_picking(_id(payload, 'id')))

    @mobile_route('/mobile/api/v1/stock/picking/scan')
    def picking_scan(self, payload):
        require_access('stock', 'view')
        return request.env['mobile.stock.service']._scan_picking(_id(payload, 'id'), payload.get('code'))

    @mobile_route('/mobile/api/v1/stock/picking/set_quantity')
    def picking_set_quantity(self, payload):
        require_access('stock', 'view')
        return request.env['mobile.stock.service']._set_line(
            _id(payload, 'id'), _id(payload, 'move_id'), _number(payload, 'quantity'))

    @mobile_route('/mobile/api/v1/stock/picking/set_lot')
    def picking_set_lot(self, payload):
        require_access('stock', 'view')
        return request.env['mobile.stock.service']._set_lot(
            _id(payload, 'id'), _id(payload, 'move_id'), payload.get('lot'), _number(payload, 'quantity'))

    @mobile_route('/mobile/api/v1/stock/lots')
    def lots(self, payload):
        require_access('stock', 'view')
        return request.env['mobile.stock.service']._lots(_id(payload, 'product_id'), payload.get('location_id'))

    @mobile_route('/mobile/api/v1/stock/count')
    def count(self, payload):
        require_access('stock', 'count')
        return request.env['mobile.stock.service']._count(
            _id(payload, 'product_id'), payload.get('location_id'), _number(payload, 'quantity'),
            apply=bool(payload.get('apply')), lot=payload.get('lot'))

    # A whole shelf, counted on the phone (models/mobile_shelf_count.py).

    @mobile_route('/mobile/api/v1/stock/count/shelf')
    def count_shelf(self, payload):
        require_access('stock', 'count')
        return request.env['mobile.stock.service']._shelf(_id(payload, 'location_id'))

    @mobile_route('/mobile/api/v1/stock/count/find')
    def count_find(self, payload):
        require_access('stock', 'count')
        return request.env['mobile.stock.service']._shelf_find(_id(payload, 'location_id'), payload.get('code'))

    @mobile_route('/mobile/api/v1/stock/count/save')
    def count_save(self, payload):
        require_access('stock', 'count')
        lines = payload.get('lines')
        if not isinstance(lines, list) or not 1 <= len(lines) <= MAX_SAVE_LINES or not all(isinstance(x, dict) for x in lines):
            raise MobileApiError('bad_request', f'lines must be a list of 1 to {MAX_SAVE_LINES} counts')
        return request.env['mobile.stock.service']._save_shelf(_id(payload, 'location_id'), [{
            'product_id': _id(line, 'product_id'), 'lot': str(line.get('lot') or ''),
            'quantity': _number(line, 'quantity'), 'expected': _number(line, 'expected'),
        } for line in lines], apply=bool(payload.get('apply')))

    # A receipt, with the phone on a stand (models/mobile_receive.py).

    @mobile_route('/mobile/api/v1/stock/receive/open')
    def receive_open(self, payload):
        require_access('stock', 'receive')
        return request.env['mobile.stock.service']._receive_open(_id(payload, 'picking_id'))

    @mobile_route('/mobile/api/v1/stock/receive/save')
    def receive_save(self, payload):
        require_access('stock', 'receive')
        lines, batch = payload.get('lines'), payload.get('batch')
        if not isinstance(batch, str) or not 8 <= len(batch) <= 64:
            raise MobileApiError('bad_request', 'batch must be a text of 8 to 64 characters')
        if not isinstance(lines, list) or not 1 <= len(lines) <= MAX_RECEIVE_LINES or not all(isinstance(x, dict) for x in lines):
            raise MobileApiError('bad_request', f'lines must be a list of 1 to {MAX_RECEIVE_LINES} counts')
        return request.env['mobile.stock.service']._receive_save(_id(payload, 'picking_id'), batch, [{
            'move_id': _id(line, 'move_id'), 'lot': str(line.get('lot') or ''), 'add': _number(line, 'add'),
        } for line in lines])

    @mobile_route('/mobile/api/v1/stock/receive/assign')
    def receive_assign(self, payload):
        require_access('stock', 'receive')
        return request.env['mobile.stock.service']._receive_assign(
            _id(payload, 'picking_id'), str(payload.get('code') or ''), _id(payload, 'product_id'), _number(payload, 'quantity'))

    # Labels: drawn here, sent to the printer by the phone (models/mobile_label.py).

    def _label_target(self, payload):
        require_access('stock', 'label')
        model = payload.get('model')
        if model not in LABEL_KINDS:
            raise MobileApiError('bad_request', 'model must be one of ' + ', '.join(LABEL_KINDS))
        return request.env['mobile.label.service'], model, _id(payload, 'id')

    @mobile_route('/mobile/api/v1/stock/label/options')
    def label_options(self, payload):
        service, model, record_id = self._label_target(payload)
        return service._options(model, record_id)

    @mobile_route('/mobile/api/v1/stock/label/preview')
    def label_preview(self, payload):
        service, model, record_id = self._label_target(payload)
        printer = _id(payload, 'printer_id') if payload.get('printer_id') else None
        return service._preview(model, record_id, _id(payload, 'template_id'), printer)

    @mobile_route('/mobile/api/v1/stock/label/print')
    def label_print(self, payload):
        service, model, record_id = self._label_target(payload)
        return service._print(model, record_id, _id(payload, 'template_id'), _id(payload, 'printer_id'), _id(payload, 'copies'))

    @mobile_route('/mobile/api/v1/stock/label/create_code')
    def label_create_code(self, payload):
        require_access('stock', 'label')
        return request.env['mobile.label.service']._create_code(_id(payload, 'product_id'))
