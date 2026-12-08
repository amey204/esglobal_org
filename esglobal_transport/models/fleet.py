from odoo import fields, models


class FleetVehicleTransport(models.Model):
    _inherit = 'fleet.vehicle'

    ecs_third_party = fields.Boolean(
        string='Third-party Vehicle', help='Hired from a transport vendor rather than owned.')
    ecs_vendor_id = fields.Many2one('res.partner', string='Transport Vendor')
    ecs_temperature_controlled = fields.Boolean(string='Temperature Controlled',
                                                help='Hot box / refrigerated vehicle.')
    ecs_trip_ids = fields.One2many('ecs.trip', 'vehicle_id', string='Trips')
    ecs_status = fields.Selection([('free', 'Available'), ('reserved', 'Reserved'), ('on_route', 'On Route')],
                                  compute='_compute_ecs_status', string='Trip Status')
    ecs_hire_cost = fields.Monetary(compute='_compute_ecs_status', string='Hire Cost (trips)',
                                    currency_field='currency_id')

    def _compute_ecs_status(self):
        for vehicle in self:
            open_trips = vehicle.ecs_trip_ids.filtered(lambda t: t.state not in ('done', 'cancelled'))
            vehicle.ecs_status = 'on_route' if open_trips.filtered(lambda t: t.state == 'on_route') else \
                ('reserved' if open_trips else 'free')
            vehicle.ecs_hire_cost = sum(vehicle.ecs_trip_ids.filtered(lambda t: t.state == 'done').mapped('hire_cost'))
