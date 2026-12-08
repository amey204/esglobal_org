"""Vehicle positions from any GPS / tracker app, linked to the delivery on the road."""
import secrets

from odoo import _, api, fields, models


class EcsVehiclePosition(models.Model):
    _name = 'ecs.vehicle.position'
    _description = 'Vehicle Position'
    _order = 'recorded_at desc, id desc'

    vehicle_id = fields.Many2one('fleet.vehicle', required=True, ondelete='cascade', index=True)
    note_id = fields.Many2one('ecs.delivery.note', string='Delivery', ondelete='set null', index=True)
    company_id = fields.Many2one(related='vehicle_id.company_id', store=True)
    latitude = fields.Float(digits=(10, 7), required=True)
    longitude = fields.Float(digits=(10, 7), required=True)
    speed = fields.Float(string='Speed (km/h)')
    recorded_at = fields.Datetime(required=True, default=fields.Datetime.now)
    source = fields.Char(help='Tracker app or device that sent the position.')
    map_url = fields.Char(compute='_compute_map_url', string='Map')

    def _compute_map_url(self):
        for pos in self:
            pos.map_url = 'https://www.google.com/maps?q=%s,%s' % (pos.latitude, pos.longitude)

    @api.model
    def ecs_record(self, vehicle, latitude, longitude, recorded_at=None, speed=0.0, source=None):
        """Store a position and attach it to the vehicle's delivery that is on the road."""
        note = self.env['ecs.delivery.note'].sudo().search([
            ('vehicle_id', '=', vehicle.id), ('state', 'in', ('dispatched', 'arrived'))],
            order='dispatched_at desc', limit=1)
        return self.sudo().create({
            'vehicle_id': vehicle.id, 'note_id': note.id, 'latitude': latitude, 'longitude': longitude,
            'speed': speed or 0.0, 'recorded_at': recorded_at or fields.Datetime.now(), 'source': source,
        })


class FleetVehicleTracking(models.Model):
    _inherit = 'fleet.vehicle'

    ecs_tracking_token = fields.Char(string='Tracking Key', copy=False, groups='esglobal_ecs_delivery.group_ecs_manager',
                                     help='Give this key to the GPS / tracker app; it posts positions with it.')
    ecs_position_ids = fields.One2many('ecs.vehicle.position', 'vehicle_id', string='Positions')
    ecs_last_position_id = fields.Many2one('ecs.vehicle.position', compute='_compute_ecs_last_position',
                                           string='Last Position')
    ecs_last_seen = fields.Datetime(compute='_compute_ecs_last_position', string='Last Seen')
    ecs_last_map_url = fields.Char(compute='_compute_ecs_last_position', string='Where is it')

    def _compute_ecs_last_position(self):
        for vehicle in self:
            last = self.env['ecs.vehicle.position'].search([('vehicle_id', '=', vehicle.id)], limit=1)
            vehicle.ecs_last_position_id = last
            vehicle.ecs_last_seen = last.recorded_at
            vehicle.ecs_last_map_url = last.map_url if last else False

    def action_ecs_new_tracking_key(self):
        for vehicle in self:
            vehicle.sudo().ecs_tracking_token = secrets.token_urlsafe(24)
        return True


class EcsDeliveryNoteTracking(models.Model):
    _inherit = 'ecs.delivery.note'

    position_ids = fields.One2many('ecs.vehicle.position', 'note_id', string='Route')
    last_position_id = fields.Many2one('ecs.vehicle.position', compute='_compute_last_position')
    last_seen = fields.Datetime(compute='_compute_last_position', string='Vehicle Last Seen')
    last_map_url = fields.Char(compute='_compute_last_position', string='Vehicle Location')
    route_url = fields.Char(compute='_compute_last_position', string='Route on Map')

    def _compute_last_position(self):
        for note in self:
            positions = note.position_ids.sorted('recorded_at')
            last = positions[-1:] if positions else note.vehicle_id.ecs_last_position_id \
                if note.state in ('dispatched', 'arrived') else self.env['ecs.vehicle.position']
            note.last_position_id = last
            note.last_seen = last.recorded_at
            note.last_map_url = last.map_url if last else False
            if len(positions) > 1:
                points = positions[-20:]
                note.route_url = 'https://www.google.com/maps/dir/' + '/'.join(
                    '%s,%s' % (p.latitude, p.longitude) for p in points)
            else:
                note.route_url = False
