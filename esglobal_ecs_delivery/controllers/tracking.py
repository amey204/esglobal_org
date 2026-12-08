import json

from odoo import fields, http
from odoo.http import request


class EcsTracking(http.Controller):
    """Position feed for GPS / tracker apps.

    POST /ecs/tracking/<key>  JSON body: {"latitude": 25.2, "longitude": 55.3,
    "speed": 42, "timestamp": "2026-11-12 10:41:00" (UTC, optional), "source": "app name"}
    or a list of such objects. The key is the vehicle's Tracking Key in Fleet.
    """

    @http.route('/ecs/tracking/<string:key>', type='http', auth='none', methods=['POST'], csrf=False)
    def ecs_tracking(self, key, **kw):
        env = request.env(user=1)
        vehicle = env['fleet.vehicle'].sudo().search([('ecs_tracking_token', '=', key)], limit=1) if key else False
        if not vehicle:
            return request.make_json_response({'error': 'unknown key'}, status=403)
        try:
            payload = json.loads(request.httprequest.get_data() or b'{}')
        except ValueError:
            return request.make_json_response({'error': 'invalid JSON'}, status=400)
        points = payload if isinstance(payload, list) else [payload]
        stored = 0
        for point in points[:500]:
            try:
                lat, lng = float(point['latitude']), float(point['longitude'])
            except (KeyError, TypeError, ValueError):
                continue
            if not (-90 <= lat <= 90 and -180 <= lng <= 180):
                continue
            when = point.get('timestamp')
            env['ecs.vehicle.position'].ecs_record(
                vehicle, lat, lng, recorded_at=fields.Datetime.to_datetime(when) if when else None,
                speed=point.get('speed') or 0.0, source=(point.get('source') or '')[:64])
            stored += 1
        return request.make_json_response({'stored': stored})
