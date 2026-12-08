"""One vehicle, many orders: each stop carries every delivery note (any order, any client) dropped
there, and the trip collects the empty boxes / vessels left at each client on the way."""
from collections import OrderedDict

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class EcsTripStopLoad(models.Model):
    _inherit = 'ecs.trip.stop'

    delivery_note_ids = fields.Many2many('ecs.delivery.note', 'ecs_trip_stop_note_rel', 'stop_id', 'note_id',
                                         string='Delivery Notes (all orders)')
    order_names = fields.Char(compute='_compute_load', string='Orders')
    meals_qty = fields.Integer(compute='_compute_load', string='Meals')
    boxes_out = fields.Integer(compute='_compute_load', string='Boxes Out',
                               help='Vessels / hot boxes leaving with the meals at this stop.')
    boxes_at_client = fields.Integer(compute='_compute_load', string='Empties to Collect',
                                     help='Vessels already at this client / delivery point from earlier drops.')
    collect_vessel_ids = fields.Many2many('ecs.vessel', 'ecs_trip_stop_collect_rel', 'stop_id', 'vessel_id',
                                          string='Empties Collected')
    boxes_collected = fields.Integer(compute='_compute_load', string='Collected')

    def _ecs_notes(self):
        self.ensure_one()
        return self.delivery_note_ids | self.delivery_note_id

    @api.depends('delivery_note_ids', 'delivery_note_id', 'collect_vessel_ids', 'partner_id', 'name')
    def _compute_load(self):
        Vessel = self.env['ecs.vessel']
        for stop in self:
            notes = stop._ecs_notes()
            stop.order_names = ', '.join(sorted(set(notes.mapped('order_id.name')))) or False
            stop.meals_qty = sum(n.delivered_qty or n.planned_qty for n in notes)
            stop.boxes_out = len(notes.mapped('vessel_ids'))
            domain = [('location', '=', 'client')]
            if stop.partner_id:
                domain.append(('partner_id', '=', stop.partner_id.id))
            elif stop.name:
                domain.append(('site_name', '=', stop.name))
            else:
                domain = [('id', '=', 0)]
            stop.boxes_at_client = Vessel.search_count(domain)
            stop.boxes_collected = len(stop.collect_vessel_ids)

    def action_ecs_collect_all(self):
        """Pick every vessel waiting at this client (except the ones dropped on this trip)."""
        Vessel = self.env['ecs.vessel']
        for stop in self:
            domain = [('location', '=', 'client')]
            if stop.partner_id:
                domain.append(('partner_id', '=', stop.partner_id.id))
            else:
                domain.append(('site_name', '=', stop.name))
            waiting = Vessel.search(domain) - stop._ecs_notes().mapped('vessel_ids')
            stop.collect_vessel_ids = [(6, 0, waiting.ids)]
        return True

    def action_done(self):
        for stop in self:
            notes = stop._ecs_notes()
            for note in notes.filtered('vessel_ids'):
                note.vessel_ids.filtered(lambda v: v.location != 'client')._ecs_move(
                    'client', partner=note.partner_id, site=note.site_name, trip=stop.trip_id, note=note.name)
            if stop.collect_vessel_ids:
                stop.collect_vessel_ids.filtered(lambda v: v.location == 'client')._ecs_move(
                    'washing', trip=stop.trip_id, note=_('Collected at %s', stop.name))
                notes.filtered('vessel_ids').write({'vessels_returned': True})
        return super().action_done()


class EcsTripLoad(models.Model):
    _inherit = 'ecs.trip'

    driver_token = fields.Char(copy=False, groups='esglobal_ecs_delivery.group_ecs_user')
    driver_url = fields.Char(compute='_compute_driver_url', string='Driver Page (works offline)')

    def _compute_driver_url(self):
        for trip in self:
            token = trip.sudo().driver_token
            trip.driver_url = '%s/ecs/driver/%s?token=%s' % (trip.get_base_url(), trip.id, token) if token else False

    def action_driver_link(self):
        import secrets
        for trip in self:
            if not trip.sudo().driver_token:
                trip.sudo().driver_token = secrets.token_urlsafe(16)
        self.ensure_one()
        return {'type': 'ir.actions.act_url', 'url': self.driver_url, 'target': 'new'}

    order_count = fields.Integer(compute='_compute_trip_load', string='Orders')
    meals_total = fields.Integer(compute='_compute_trip_load', string='Meals on Board')
    boxes_out_total = fields.Integer(compute='_compute_trip_load', string='Boxes Out')
    empties_expected = fields.Integer(compute='_compute_trip_load', string='Empties to Collect')
    empties_collected = fields.Integer(compute='_compute_trip_load', string='Empties Collected')

    @api.depends('stop_ids.delivery_note_ids', 'stop_ids.delivery_note_id', 'stop_ids.collect_vessel_ids')
    def _compute_trip_load(self):
        for trip in self:
            notes = trip.stop_ids.mapped('delivery_note_ids') | trip.stop_ids.mapped('delivery_note_id')
            trip.order_count = len(notes.mapped('order_id'))
            trip.meals_total = sum(n.delivered_qty or n.planned_qty for n in notes)
            trip.boxes_out_total = len(notes.mapped('vessel_ids'))
            trip.empties_expected = sum(trip.stop_ids.mapped('boxes_at_client'))
            trip.empties_collected = sum(trip.stop_ids.mapped('boxes_collected'))

    def action_start(self):
        res = super().action_start()
        for trip in self:
            notes = trip.stop_ids.mapped('delivery_note_ids').filtered(lambda n: n.state in ('draft', 'packed'))
            vals = {'vehicle_id': trip.vehicle_id.id}
            if trip.driver_id:
                vals['driver_id'] = trip.driver_id.id
            notes.write(vals)
        return res


class EcsDeliveryNoteTripLoad(models.Model):
    _inherit = 'ecs.delivery.note'

    def _compute_trip_id(self):
        Stop = self.env['ecs.trip.stop']
        for note in self:
            stop = note.trip_stop_ids[:1] or Stop.search([('delivery_note_ids', 'in', note.id)], limit=1)
            note.trip_id = stop.trip_id

    def action_ecs_plan_trip(self):
        """Several orders on one vehicle: one stop per delivery point, carrying every order's note for it."""
        notes = self.filtered(lambda n: n.state not in ('signed', 'cancelled'))
        if not notes:
            raise UserError(_('Select delivery notes that are not signed yet.'))
        if len(set(notes.mapped('date'))) > 1:
            raise UserError(_('A trip runs on one day: select delivery notes of the same date.'))
        stops = OrderedDict()
        for note in notes:
            stops.setdefault((note.partner_id.id, (note.site_name or '').strip().lower()), self.browse())
            stops[(note.partner_id.id, (note.site_name or '').strip().lower())] |= note
        first = notes[0]
        meals = sorted(set(dict(first._fields['meal']._description_selection(self.env)).get(n.meal) for n in notes))
        trip = self.env['ecs.trip'].create({
            'company_id': first.company_id.id, 'date': first.date, 'trip_type': 'food_delivery',
            'meal': ', '.join(m for m in meals if m),
            'kitchen_id': (first.mandate_id.kitchen_id or self.env['ecs.kitchen']._ecs_default(first.company_id)).id,
            'vehicle_id': first.vehicle_id.id, 'driver_id': first.driver_id.id,
            'stop_ids': [(0, 0, {
                'sequence': (i + 1) * 10, 'name': group[0].site_name, 'partner_id': group[0].partner_id.id,
                'delivery_note_ids': [(6, 0, group.ids)],
                'qty_note': _('%(meals)s meals · %(orders)s order(s)', meals=sum(
                    n.delivered_qty or n.planned_qty for n in group), orders=len(group.mapped('order_id'))),
            }) for i, group in enumerate(stops.values())],
        })
        trip.stop_ids.action_ecs_collect_all()
        return {'type': 'ir.actions.act_window', 'res_model': 'ecs.trip', 'res_id': trip.id, 'view_mode': 'form'}
