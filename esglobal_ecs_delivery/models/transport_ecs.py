"""ECS on top of the Transport app: trips start from kitchens and carry delivery notes."""
from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .common import local_to_utc


class EcsTripEcs(models.Model):
    _inherit = 'ecs.trip'

    kitchen_id = fields.Many2one('ecs.kitchen', string='Kitchen')

    @api.onchange('kitchen_id')
    def _onchange_kitchen_id(self):
        k = self.kitchen_id
        if k:
            self.start_name = k.display_name
            self.start_address = k.address
            self.start_latitude = k.latitude
            self.start_longitude = k.longitude

    def _transport_origin(self):
        self.ensure_one()
        k = self.kitchen_id
        if k and not (self.start_address or self.start_latitude):
            return k.name, k.address, k.latitude, k.longitude
        return super()._transport_origin()

    @api.depends('stop_ids.sequence', 'stop_ids.address', 'stop_ids.latitude', 'stop_ids.longitude',
                 'start_name', 'start_address', 'start_latitude', 'start_longitude',
                 'kitchen_id.address', 'kitchen_id.latitude', 'kitchen_id.longitude')
    def _compute_route_url(self):
        return super()._compute_route_url()

    def action_start(self):
        res = super().action_start()
        for trip in self:
            notes = trip.stop_ids.mapped('delivery_note_id').filtered(lambda n: n.state in ('draft', 'packed'))
            vals = {'vehicle_id': trip.vehicle_id.id}
            if trip.driver_id:
                vals['driver_id'] = trip.driver_id.id
            notes.write(vals)
        return res

    def _transport_vehicle_changed(self, substitution):
        res = super()._transport_vehicle_changed(substitution)
        notes = self.stop_ids.mapped('delivery_note_id')
        if 'delivery_note_ids' in self.stop_ids._fields:
            notes |= self.stop_ids.mapped('delivery_note_ids')
        notes.filtered(lambda n: n.state not in ('signed', 'cancelled')).write(
            {'vehicle_id': substitution.to_vehicle_id.id})
        return res

    def action_done(self):
        res = super().action_done()
        hires = self.env['ecs.hire'].search([('trip_id', 'in', self.ids), ('kitchen_id', '=', False)])
        for hire in hires:
            hire.kitchen_id = hire.trip_id.kitchen_id
        return res


class EcsTripStopEcs(models.Model):
    _inherit = 'ecs.trip.stop'

    delivery_note_id = fields.Many2one('ecs.delivery.note', string='Delivery Note')

    @api.onchange('delivery_note_id')
    def _onchange_delivery_note(self):
        note = self.delivery_note_id
        if note:
            self.name = note.site_name
            self.partner_id = note.partner_id
            self.qty_note = '%s %s' % (note.delivered_qty or note.planned_qty,
                                       dict(note._fields['meal']._description_selection(self.env)).get(note.meal, ''))


class EcsRouteTemplateEcs(models.Model):
    _inherit = 'ecs.route.template'

    kitchen_id = fields.Many2one('ecs.kitchen', string='Kitchen')

    def _transport_departure(self, day):
        if self.company_id.ecs_delivery_enabled:
            return local_to_utc(self.company_id, day, self.departure)
        return super()._transport_departure(day)

    def _transport_trip_vals(self, day):
        vals = super()._transport_trip_vals(day)
        if self.kitchen_id:
            vals['kitchen_id'] = self.kitchen_id.id
        notes = self.env['ecs.delivery.note'].search([
            ('company_id', '=', self.company_id.id), ('date', '=', day), ('state', 'not in', ('cancelled', 'hold'))])
        if notes:
            for command in vals.get('stop_ids', []):
                stop = command[2]
                note = notes.filtered(lambda n: n.site_name == stop.get('name') and (
                    not self.meal or n.meal == self.meal or dict(n._fields['meal']._description_selection(self.env)).get(n.meal) == self.meal))[:1]
                if note:
                    stop['delivery_note_id'] = note.id
        return vals


class EcsHireEcs(models.Model):
    _inherit = 'ecs.hire'

    kitchen_id = fields.Many2one('ecs.kitchen')


class EcsDeliveryNoteTrip(models.Model):
    _inherit = 'ecs.delivery.note'

    trip_stop_ids = fields.One2many('ecs.trip.stop', 'delivery_note_id')
    trip_id = fields.Many2one('ecs.trip', compute='_compute_trip_id', string='Trip')

    def _compute_trip_id(self):
        for note in self:
            note.trip_id = note.trip_stop_ids[:1].trip_id
