"""Transport: vehicle trips with ordered stops (delivery, vessel return, supplier pickup,
warehouse transfer), vehicle reservation, substitutions, shareable route and standard routes.

Technical names keep the ``ecs.`` prefix they were created with, so existing trips carry on."""
from datetime import datetime, time, timedelta
from urllib.parse import quote

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import UserError

TRIP_TYPES = [
    ('food_delivery', 'Delivery to Client'),
    ('vessel_return', 'Vessel / Container Return'),
    ('supplier_pickup', 'Supplier Pickup'),
    ('warehouse_transfer', 'Warehouse Transfer'),
    ('other', 'Other'),
]
TRIP_STATES = [('planned', 'Planned'), ('loading', 'Loading'), ('on_route', 'On Route'),
               ('done', 'Completed'), ('cancelled', 'Cancelled')]


def _place(name, address, lat, lng):
    if lat or lng:
        return '%s,%s' % (lat, lng)
    return address or name or ''


class EcsTrip(models.Model):
    _name = 'ecs.trip'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Vehicle Trip'
    _order = 'date desc, start_at, id desc'

    name = fields.Char(default=lambda self: _('New'), readonly=True, copy=False)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    date = fields.Date(required=True, default=fields.Date.context_today, index=True)
    trip_type = fields.Selection(TRIP_TYPES, required=True, default='food_delivery', tracking=True)
    meal = fields.Char(string='Service / Slot', help='e.g. lunch run, morning shift.')
    state = fields.Selection(TRIP_STATES, default='planned', required=True, tracking=True, index=True)
    start_name = fields.Char(string='Start From', help='Warehouse, kitchen or yard the vehicle leaves from.')
    start_address = fields.Char(string='Start Address')
    start_latitude = fields.Float(digits=(10, 7))
    start_longitude = fields.Float(digits=(10, 7))
    vehicle_id = fields.Many2one('fleet.vehicle', string='Vehicle', tracking=True,
                                 domain="[('company_id', 'in', (False, company_id))]")
    vehicle_third_party = fields.Boolean(related='vehicle_id.ecs_third_party', string='Hired Vehicle')
    vehicle_vendor_id = fields.Many2one(related='vehicle_id.ecs_vendor_id', string='Hired From')
    driver_id = fields.Many2one('hr.employee', string='Driver', tracking=True)
    third_party_driver = fields.Char(string='Driver (hired)')
    driver_phone = fields.Char()
    start_at = fields.Datetime(string='Departure', tracking=True)
    end_at = fields.Datetime(string='Expected Back')
    actual_start = fields.Datetime(readonly=True)
    actual_end = fields.Datetime(readonly=True)
    stop_ids = fields.One2many('ecs.trip.stop', 'trip_id', string='Stops', copy=True)
    stop_count = fields.Integer(compute='_compute_progress')
    stops_done = fields.Integer(compute='_compute_progress')
    progress = fields.Float(compute='_compute_progress')
    substitution_ids = fields.One2many('ecs.trip.substitution', 'trip_id', string='Vehicle Changes')
    route_url = fields.Char(compute='_compute_route_url', string='Route Map (share with driver)')
    template_id = fields.Many2one('ecs.route.template', string='Standard Route', readonly=True)
    hire_cost = fields.Monetary(string='Hire Cost', help='Cost of a hired vehicle / driver for this trip.')
    currency_id = fields.Many2one(related='company_id.currency_id')
    distance_km = fields.Float(string='Distance (km)')
    notes = fields.Text()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('ecs.trip') or _('New')
        return super().create(vals_list)

    @api.depends('stop_ids.state')
    def _compute_progress(self):
        for trip in self:
            trip.stop_count = len(trip.stop_ids)
            trip.stops_done = len(trip.stop_ids.filtered(lambda s: s.state in ('done', 'skipped')))
            trip.progress = (trip.stops_done / trip.stop_count * 100.0) if trip.stop_count else 0.0

    def _transport_origin(self):
        """(name, address, latitude, longitude) the trip starts from; other apps may override."""
        self.ensure_one()
        return self.start_name, self.start_address, self.start_latitude, self.start_longitude

    @api.depends('stop_ids.sequence', 'stop_ids.address', 'stop_ids.latitude', 'stop_ids.longitude',
                 'start_name', 'start_address', 'start_latitude', 'start_longitude')
    def _compute_route_url(self):
        for trip in self:
            stops = trip.stop_ids.sorted('sequence')
            points = [_place(s.name, s.address, s.latitude, s.longitude) for s in stops]
            points = [p for p in points if p]
            if not points:
                trip.route_url = False
                continue
            origin = _place(*trip._transport_origin())
            dest = points[-1]
            url = 'https://www.google.com/maps/dir/?api=1&travelmode=driving&destination=%s' % quote(dest)
            if origin:
                url += '&origin=%s' % quote(origin)
            if len(points) > 1:
                url += '&waypoints=%s' % quote('|'.join(points[:-1]))
            trip.route_url = url

    @api.constrains('vehicle_id', 'start_at', 'end_at', 'state')
    def _check_vehicle_reserved(self):
        for trip in self.filtered(lambda t: t.vehicle_id and t.start_at and t.state not in ('done', 'cancelled')):
            end = trip.end_at or trip.start_at
            clash = self.search([
                ('id', '!=', trip.id), ('vehicle_id', '=', trip.vehicle_id.id),
                ('state', 'not in', ('done', 'cancelled')), ('start_at', '!=', False),
                ('start_at', '<', end), '|', ('end_at', '>', trip.start_at),
                '&', ('end_at', '=', False), ('start_at', '>=', trip.start_at)], limit=1)
            if clash:
                raise UserError(_('%(vehicle)s is reserved by %(trip)s at that time. Pick another vehicle '
                                  'or time.', vehicle=trip.vehicle_id.display_name, trip=clash.name))

    # -------------------------------------------------------------- flow
    def action_load(self):
        self.write({'state': 'loading'})
        return True

    def action_start(self):
        for trip in self:
            if not trip.vehicle_id:
                raise UserError(_('Assign a vehicle before the trip leaves.'))
            trip.write({'state': 'on_route', 'actual_start': fields.Datetime.now()})
        return True

    def _transport_vehicle_changed(self, substitution):
        """Hook: documents carried by the trip follow the new vehicle."""
        return True

    def action_done(self):
        self.write({'state': 'done', 'actual_end': fields.Datetime.now()})
        return True

    def action_cancel(self):
        self.write({'state': 'cancelled'})
        return True

    def action_reset(self):
        self.write({'state': 'planned'})
        return True

    def action_open_route(self):
        self.ensure_one()
        if not self.route_url:
            raise UserError(_('Add stops with an address or coordinates first.'))
        return {'type': 'ir.actions.act_url', 'url': self.route_url, 'target': 'new'}

    def action_substitute_vehicle(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Change Vehicle'), 'res_model': 'ecs.trip.substitution',
            'view_mode': 'form', 'target': 'new',
            'context': {'default_trip_id': self.id, 'default_from_vehicle_id': self.vehicle_id.id},
        }


class EcsTripStop(models.Model):
    _name = 'ecs.trip.stop'
    _description = 'Trip Stop'
    _order = 'trip_id, sequence, id'

    trip_id = fields.Many2one('ecs.trip', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    stop_no = fields.Integer(compute='_compute_stop_no', string='#')
    kind = fields.Selection([('drop', 'Drop'), ('pickup', 'Pick-up'), ('return', 'Collect Vessels')],
                            default='drop', required=True)
    name = fields.Char(string='Stop', required=True)
    partner_id = fields.Many2one('res.partner', string='Client / Supplier')
    address = fields.Char()
    latitude = fields.Float(digits=(10, 7))
    longitude = fields.Float(digits=(10, 7))
    eta = fields.Datetime(string='Expected')
    arrived_at = fields.Datetime(readonly=True)
    left_at = fields.Datetime(readonly=True)
    picking_id = fields.Many2one('stock.picking', string='Transfer / Receipt')
    purchase_id = fields.Many2one('purchase.order', string='Purchase Order')
    qty_note = fields.Char(string='Load', help='e.g. 120 lunch meals, 14 hot boxes.')
    state = fields.Selection([('todo', 'Pending'), ('arrived', 'Arrived'), ('done', 'Done'),
                              ('skipped', 'Skipped')], default='todo', required=True)
    note = fields.Char()

    @api.depends('sequence', 'trip_id.stop_ids')
    def _compute_stop_no(self):
        for trip in self.mapped('trip_id'):
            for no, stop in enumerate(trip.stop_ids.sorted(lambda s: (s.sequence, s.id)), start=1):
                stop.stop_no = no
        for stop in self.filtered(lambda s: not s.trip_id):
            stop.stop_no = 0

    def action_arrived(self):
        self.write({'state': 'arrived', 'arrived_at': fields.Datetime.now()})
        return True

    def action_done(self):
        self.write({'state': 'done', 'left_at': fields.Datetime.now()})
        for trip in self.mapped('trip_id'):
            if trip.stop_ids and all(s.state in ('done', 'skipped') for s in trip.stop_ids):
                trip.action_done()
        return True

    def action_skip(self):
        self.write({'state': 'skipped'})
        return True


class EcsTripSubstitution(models.Model):
    _name = 'ecs.trip.substitution'
    _description = 'Vehicle Substitution'
    _order = 'changed_at desc'

    trip_id = fields.Many2one('ecs.trip', required=True, ondelete='cascade', index=True)
    from_vehicle_id = fields.Many2one('fleet.vehicle', string='From Vehicle')
    to_vehicle_id = fields.Many2one('fleet.vehicle', string='To Vehicle', required=True)
    reason = fields.Selection([('breakdown', 'Breakdown'), ('diverted', 'Diverted to another area'),
                               ('capacity', 'Load / capacity'), ('temperature', 'Cooling failure'),
                               ('other', 'Other')], required=True, default='breakdown')
    note = fields.Char()
    changed_at = fields.Datetime(default=fields.Datetime.now, required=True)
    changed_by = fields.Many2one('res.users', default=lambda self: self.env.user, readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for sub in records:
            trip = sub.trip_id
            trip.vehicle_id = sub.to_vehicle_id
            trip._transport_vehicle_changed(sub)
            trip.message_post(body=_('Vehicle changed from %(old)s to %(new)s (%(reason)s).',
                                     old=sub.from_vehicle_id.display_name or '-',
                                     new=sub.to_vehicle_id.display_name,
                                     reason=dict(sub._fields['reason'].selection)[sub.reason]))
        return records

    def action_save(self):
        return {'type': 'ir.actions.act_window_close'}


class EcsRouteTemplate(models.Model):
    """Standard recurring route: same vehicle, same stops on given weekdays."""
    _name = 'ecs.route.template'
    _description = 'Standard Route'
    _order = 'name'

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    trip_type = fields.Selection(TRIP_TYPES, required=True, default='food_delivery')
    start_name = fields.Char(string='Start From')
    start_address = fields.Char(string='Start Address')
    start_latitude = fields.Float(digits=(10, 7))
    start_longitude = fields.Float(digits=(10, 7))
    meal = fields.Char(string='Service / Slot')
    vehicle_id = fields.Many2one('fleet.vehicle', string='Usual Vehicle')
    driver_id = fields.Many2one('hr.employee', string='Usual Driver')
    departure = fields.Float(string='Departure Time', default=11.0)
    duration = fields.Float(string='Round Trip (h)', default=3.0)
    mon = fields.Boolean(default=True)
    tue = fields.Boolean(default=True)
    wed = fields.Boolean(default=True)
    thu = fields.Boolean(default=True)
    fri = fields.Boolean(default=True)
    sat = fields.Boolean(default=True)
    sun = fields.Boolean()
    stop_ids = fields.One2many('ecs.route.template.stop', 'template_id', string='Stops')

    def _runs_on(self, day):
        return getattr(self, ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')[day.weekday()])

    def _transport_tz(self):
        self.ensure_one()
        return pytz.timezone(self.env.user.tz or self.company_id.partner_id.tz or 'Asia/Dubai')

    def _transport_departure(self, day):
        """UTC departure datetime for a date, from the local departure time."""
        tz = self._transport_tz()
        hours = int(self.departure or 0)
        minutes = int(round(((self.departure or 0) - hours) * 60))
        local = tz.localize(datetime.combine(day, time(hours % 24, minutes % 60)))
        return local.astimezone(pytz.utc).replace(tzinfo=None)

    def _transport_stop_vals(self, stop, day):
        return {'sequence': stop.sequence, 'name': stop.name, 'kind': stop.kind,
                'partner_id': stop.partner_id.id, 'address': stop.address,
                'latitude': stop.latitude, 'longitude': stop.longitude}

    def _transport_trip_vals(self, day):
        start = self._transport_departure(day)
        return {
            'company_id': self.company_id.id, 'date': day, 'trip_type': self.trip_type, 'meal': self.meal,
            'start_name': self.start_name, 'start_address': self.start_address,
            'start_latitude': self.start_latitude, 'start_longitude': self.start_longitude,
            'vehicle_id': self.vehicle_id.id, 'driver_id': self.driver_id.id,
            'start_at': start, 'end_at': start + timedelta(hours=self.duration or 3.0),
            'template_id': self.id,
            'stop_ids': [(0, 0, self._transport_stop_vals(stop, day)) for stop in self.stop_ids],
        }

    def action_generate_trips(self, day=None):
        Trip = self.env['ecs.trip']
        created = Trip
        for tpl in self:
            target = day or (fields.Date.context_today(tpl) + timedelta(days=1))
            if not tpl._runs_on(target) or Trip.search_count([('template_id', '=', tpl.id), ('date', '=', target)]):
                continue
            created |= Trip.create(tpl._transport_trip_vals(target))
        if self.env.context.get('ecs_silent'):
            return created
        return {'type': 'ir.actions.act_window', 'name': _('Trips'), 'res_model': 'ecs.trip',
                'view_mode': 'list,form', 'domain': [('id', 'in', created.ids)]}

    @api.model
    def _cron_generate_trips(self):
        self.search([]).with_context(ecs_silent=True).action_generate_trips()


class EcsRouteTemplateStop(models.Model):
    _name = 'ecs.route.template.stop'
    _description = 'Standard Route Stop'
    _order = 'template_id, sequence, id'

    template_id = fields.Many2one('ecs.route.template', required=True, ondelete='cascade')
    sequence = fields.Integer(default=10)
    kind = fields.Selection([('drop', 'Drop'), ('pickup', 'Pick-up'), ('return', 'Collect Vessels')],
                            default='drop', required=True)
    name = fields.Char(string='Stop (delivery point)', required=True)
    partner_id = fields.Many2one('res.partner', string='Client / Supplier')
    address = fields.Char()
    latitude = fields.Float(digits=(10, 7))
    longitude = fields.Float(digits=(10, 7))
