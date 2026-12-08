"""Kitchen screen: an installable web app with an offline queue.

Pages and the service worker live under /kitchen so the worker's scope covers the app.
The API authenticates the paired device by its secret token (X-Kitchen-Token header);
each entry also carries the cook's PIN proof.
"""
import logging

from odoo import http
from odoo.http import request
from odoo.tools import file_open

_logger = logging.getLogger(__name__)

STATIC = 'esglobal_ecs_kitchen/static/src/kitchen/'


def _file(name, mode='r'):
    with file_open(STATIC + name, mode) as handle:
        return handle.read()


class KitchenScreen(http.Controller):

    def _send(self, name, mimetype, extra=None):
        headers = [('Content-Type', mimetype), ('Cache-Control', 'no-cache')]
        headers += extra or []
        return request.make_response(_file(name), headers=headers)

    @http.route('/kitchen', type='http', auth='public', methods=['GET'], csrf=False, sitemap=False)
    def kitchen_app(self, **kw):
        return self._send('app.html', 'text/html; charset=utf-8',
                          [('X-Frame-Options', 'SAMEORIGIN'), ('Referrer-Policy', 'no-referrer')])

    @http.route('/kitchen/sw.js', type='http', auth='public', methods=['GET'], csrf=False, sitemap=False)
    def kitchen_worker(self, **kw):
        return self._send('sw.js', 'text/javascript; charset=utf-8', [('Service-Worker-Allowed', '/kitchen')])

    @http.route('/kitchen/manifest.webmanifest', type='http', auth='public', methods=['GET'], csrf=False,
                sitemap=False)
    def kitchen_manifest(self, **kw):
        return self._send('manifest.webmanifest', 'application/manifest+json')

    @http.route('/kitchen/icon.png', type='http', auth='public', methods=['GET'], csrf=False, sitemap=False)
    def kitchen_icon(self, **kw):
        with file_open('esglobal_ecs_kitchen/static/description/icon.png', 'rb') as handle:
            return request.make_response(handle.read(), headers=[('Content-Type', 'image/png'),
                                                                 ('Cache-Control', 'max-age=86400')])

    # ------------------------------------------------------------------ API
    def _device(self):
        token = request.httprequest.headers.get('X-Kitchen-Token', '')
        return request.env['ecs.kitchen.device'].sudo()._ecs_from_token(token)

    def _json(self, data, status=200):
        return request.make_json_response(data, status=status, headers=[('Cache-Control', 'no-store')])

    @http.route('/kitchen/api/data', type='http', auth='public', methods=['POST'], csrf=False, sitemap=False)
    def kitchen_data(self, **kw):
        device = self._device()
        if not device:
            return self._json({'error': 'unpaired'}, status=401)
        return self._json(device._ecs_snapshot())

    @http.route('/kitchen/api/sync', type='http', auth='public', methods=['POST'], csrf=False, sitemap=False)
    def kitchen_sync(self, **kw):
        device = self._device()
        if not device:
            return self._json({'error': 'unpaired'}, status=401)
        body = request.get_json_data() or {}
        events = body.get('events') or []
        if not isinstance(events, list) or len(events) > 200:
            return self._json({'error': 'bad request'}, status=400)
        results = device._ecs_apply_events(events)
        return self._json({'results': results, 'data': device._ecs_snapshot()})

    # ------------------------------------------------------------------ pairing from an Odoo session
    def _manager(self):
        user = request.env.user
        return (not user._is_public()) and user.has_group('esglobal_ecs_delivery.group_ecs_manager')

    @http.route('/kitchen/api/devices', type='http', auth='public', methods=['POST'], csrf=False, sitemap=False)
    def kitchen_devices(self, **kw):
        if not self._manager():
            return self._json({'manager': False})
        devices = request.env['ecs.kitchen.device'].search([('kitchen_id.company_id', 'in', request.env.user.company_ids.ids)])
        return self._json({'manager': True, 'devices': [
            {'id': d.id, 'name': d.name, 'kitchen': d.kitchen_id.display_name, 'paired': bool(d.paired_on)}
            for d in devices]})

    @http.route('/kitchen/api/pair_here', type='http', auth='public', methods=['POST'], csrf=False, sitemap=False)
    def kitchen_pair_here(self, **kw):
        if not self._manager():
            return self._json({'error': 'not allowed'}, status=403)
        body = request.get_json_data() or {}
        device = request.env['ecs.kitchen.device'].browse(int(body.get('device_id') or 0)).exists()
        if not device or device.kitchen_id.company_id not in request.env.user.company_ids:
            return self._json({'error': 'unknown device'}, status=404)
        return self._json({'token': device.sudo().access_token or device._ecs_new_token()})

