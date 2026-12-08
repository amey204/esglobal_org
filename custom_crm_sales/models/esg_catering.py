# -*- coding: utf-8 -*-
"""Catering: the requirement sheet, the food sampling and the menu cycle.

ES Global Catering's agreed flow puts three things between the enquiry and the
quotation, and the quotation has to carry what they decided:

1. Site visit and requirement sheet -- headcount, meals per day, menu type,
   delivered or on-site kitchen, contract period.
2. Food sampling, mandatory before quoting -- a sample menu presented at the
   client site, feedback recorded, the menu cycle adjusted.
3. The catering quotation -- rate per head per meal, minimum headcount and the
   menu cycle.

Costing stays an assumption at BOQ level (the meal services' cost build-up);
this is what is promised on the plate and how it reaches the client. The
contract period reuses the opportunity's own start date and duration.
"""
import hashlib
import json

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .esg_meal_type import _selection as _meal_selection_fn, meal_label, meal_order, meal_selection

from .crm_stage_flow import ESG_STAGE_EVENTS

MEALS = [('breakfast', 'Breakfast'), ('lunch', 'Lunch'), ('dinner', 'Dinner'), ('snack', 'Snack / tea'),
         ('midnight', 'Midnight meal')]
CYCLE_PATTERNS = [
    ('days', 'Day-by-day'),
    ('weeks', 'By week'),
]
WEEKDAY_NAMES = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
MEAL_ORDER = {code: index for index, (code, _label) in enumerate(MEALS)}
COURSES = [
    ('main', 'Main'), ('side', 'Side / curry'), ('rice_bread', 'Rice / bread'),
    ('soup', 'Soup'), ('salad', 'Salad'), ('dessert', 'Dessert / fruit'),
    ('beverage', 'Beverage'), ('veg_option', 'Vegetarian option'),
]
MENU_TYPES = [
    ('labour', 'Labour camp standard'), ('executive', 'Executive / corporate'),
    ('healthcare', 'Healthcare / diet'), ('education', 'School / education'),
    ('event', 'Event / banquet'), ('other', 'Other'),
]
KITCHENS = [
    ('central', 'ECS central kitchen, meals delivered'),
    ('onsite', 'Client-premises kitchen, ECS cooks there'),
    ('ecs_operated', 'Dedicated kitchen operated by ECS for this client'),
]
FEEDBACK = [('approved', 'Approved'), ('change', 'Change requested'), ('rejected', 'Rejected')]

BILLING_RULES = [
    ('higher', 'Higher of actual heads and the minimum'),
    ('actual', 'Actual heads served'),
    ('fixed', 'Fixed headcount'),
]
RAMADAN = [
    ('none', 'Not applicable'),
    ('iftar_suhoor', 'Iftar and Suhoor replace lunch and dinner'),
    ('iftar_boxes', 'Iftar boxes in addition to normal service'),
    ('as_normal', 'Normal service continues'),
]
EQUIPMENT_OWNER = [
    ('ecs', 'ECS, removed at the end of the contract'),
    ('client', 'Client'),
    ('transfer', 'Transfers to the client at the end of the contract'),
]
WORKFORCE_GROUPS = [
    ('south_asian', 'South Asian'), ('filipino', 'Filipino / Southeast Asian'),
    ('arab', 'Arab'), ('african', 'African'), ('east_asian', 'East Asian'),
    ('western', 'Western'), ('other', 'Other'),
]
SPICE = [('mild', 'Mild'), ('medium', 'Medium'), ('hot', 'Hot')]
# Emirates Catering runs two kinds of catering through one company: contract
# feeding (Industrial) and one-off functions (Event). The document gives each
# its own pre-checks, quotation and terms, so the forms follow the service type.
CATERING_MODES = [('industrial', 'Industrial (contract feeding)'), ('event', 'Event')]
EVENT_STYLES = [('buffet', 'Buffet'), ('plated', 'Plated'), ('packed', 'Packed meals')]
EVENT_PRICING = [('per_head', 'Per head'), ('lump_sum', 'Lump sum')]
QUOTE_LAYOUTS = [('itemised', 'Itemised lines'), ('package', 'One package line')]
SCORES = [(str(n), str(n)) for n in range(1, 6)]

# The figures that travel from the opportunity onto its quotation. The
# incumbent, the deal economics and the sampling scores are internal and stay
# on the opportunity.
TERMS_FIELDS = [
    'esg_cat_headcount', 'esg_cat_min_headcount', 'esg_cat_max_headcount', 'esg_cat_meal_type_ids', 'esg_cat_cycle_id', 'esg_cat_menu_type', 'esg_cat_cuisine_ids', 'esg_cat_cuisines',
    'esg_cat_kitchen', 'esg_cat_drops_per_day', 'esg_cat_service_notes',
    'esg_cat_dietary_notes', 'esg_cat_cycle_days',
    'esg_cat_mandate_cutoff', 'esg_cat_mandate_tolerance', 'esg_cat_billing_rule',
    'esg_cat_ramadan', 'esg_cat_ramadan_notes', 'esg_cat_mobilisation_amount',
    'esg_cat_mobilisation_scope', 'esg_cat_equipment_owner',
    'esg_evt_date', 'esg_evt_venue', 'esg_evt_guests', 'esg_evt_style',
    'esg_evt_menu_preference', 'esg_evt_staffing', 'esg_evt_equipment',
    'esg_evt_transport', 'esg_evt_pricing', 'esg_evt_layout', 'esg_evt_headcount_lock_hours',
    'esg_evt_cancellation_term_id', 'esg_evt_cancellation_terms',
]
# Child lists that travel to the quotation, by field name.
TERMS_LISTS = ['esg_cat_mix_ids', 'esg_cat_site_ids', 'esg_cat_ramp_ids',
               'esg_cat_extra_ids', 'esg_cat_sla_ids']


class EsgCateringTermsMixin(models.AbstractModel):
    _name = 'esg.catering.terms.mixin'
    _description = 'Catering requirement and service terms'

    esg_cat_headcount = fields.Integer(string='Headcount', help='Heads to be fed, as quoted.')
    esg_cat_min_headcount = fields.Integer(
        string='Minimum Headcount',
        help='Minimum guaranteed heads per day: billing never falls below this, '
             'whatever the daily mandate.')
    esg_cat_max_headcount = fields.Integer(
        string='Maximum Headcount',
        help='Most heads the contract covers per day; a day above it needs agreement before it is served.')
    esg_cat_meal_type_ids = fields.Many2many('esg.catering.meal.type', string='Meals Served',
                                             help='Pick from the Meal Types master (Catering > Configuration).')
    # Kept for reports, portal pages and planning; follow the meal types above.
    esg_cat_breakfast = fields.Boolean(string='Breakfast', compute='_compute_esg_cat_meal_flags',
                                      inverse='_inverse_esg_cat_breakfast', store=True)
    esg_cat_lunch = fields.Boolean(string='Lunch', compute='_compute_esg_cat_meal_flags',
                                  inverse='_inverse_esg_cat_lunch', store=True)
    esg_cat_dinner = fields.Boolean(string='Dinner', compute='_compute_esg_cat_meal_flags',
                                   inverse='_inverse_esg_cat_dinner', store=True)
    esg_cat_snack = fields.Boolean(string='Snack / tea', compute='_compute_esg_cat_meal_flags',
                                  inverse='_inverse_esg_cat_snack', store=True)
    esg_cat_midnight = fields.Boolean(string='Midnight meal', compute='_compute_esg_cat_meal_flags',
                                     inverse='_inverse_esg_cat_midnight', store=True)
    esg_cat_meals_label = fields.Char(string='Meals', compute='_compute_esg_cat_meal_flags')

    @api.depends('esg_cat_meal_type_ids.code', 'esg_cat_meal_type_ids.name')
    def _compute_esg_cat_meal_flags(self):
        for record in self:
            codes = set(record.esg_cat_meal_type_ids.mapped('code'))
            for code in ('breakfast', 'lunch', 'dinner', 'snack', 'midnight'):
                record['esg_cat_%s' % code] = code in codes
            record.esg_cat_meals_label = ', '.join(record.esg_cat_meal_type_ids.mapped('name'))

    def _esg_set_meal_flag(self, code):
        meal = self.env['esg.catering.meal.type'].with_context(active_test=False).search([('code', '=', code)],
                                                                                         limit=1)
        if not meal:
            return
        for record in self:
            if record['esg_cat_%s' % code]:
                record.esg_cat_meal_type_ids = [fields.Command.link(meal.id)]
            else:
                record.esg_cat_meal_type_ids = [fields.Command.unlink(meal.id)]

    def _inverse_esg_cat_breakfast(self):
        self._esg_set_meal_flag('breakfast')

    def _inverse_esg_cat_lunch(self):
        self._esg_set_meal_flag('lunch')

    def _inverse_esg_cat_dinner(self):
        self._esg_set_meal_flag('dinner')

    def _inverse_esg_cat_snack(self):
        self._esg_set_meal_flag('snack')

    def _inverse_esg_cat_midnight(self):
        self._esg_set_meal_flag('midnight')
    esg_cat_cycle_id = fields.Many2one(
        'esg.catering.menu.cycle', string='Menu Cycle Pattern',
        help='From the Menu Cycle Patterns master (CRM > Configuration).')
    esg_cat_cycle_pattern = fields.Selection(
        CYCLE_PATTERNS, string='Cycle Mode', compute='_compute_esg_cat_cycle_pattern', store=True)

    @api.depends('esg_cat_cycle_id.mode')
    def _compute_esg_cat_cycle_pattern(self):
        for record in self:
            record.esg_cat_cycle_pattern = record.esg_cat_cycle_id.mode or 'days'
    esg_cat_meals_per_day = fields.Integer(string='Meals per Day', compute='_compute_esg_cat_meals_per_day')
    esg_cat_menu_type = fields.Selection(MENU_TYPES, string='Menu Type')
    esg_cat_cuisine_ids = fields.Many2many('esg.catering.cuisine', string='Cuisines')
    esg_cat_cuisines = fields.Char(
        string='Cuisines (text)', compute='_compute_esg_cat_cuisines', store=True, readonly=False,
        help='As printed: the selected cuisines, comma separated.')

    @api.depends('esg_cat_cuisine_ids')
    def _compute_esg_cat_cuisines(self):
        for record in self:
            if record.esg_cat_cuisine_ids:
                record.esg_cat_cuisines = ', '.join(record.esg_cat_cuisine_ids.mapped('name'))
            else:
                record.esg_cat_cuisines = record.esg_cat_cuisines
    esg_cat_kitchen = fields.Selection(KITCHENS, string='Kitchen')
    esg_cat_drops_per_day = fields.Integer(
        string='Deliveries per Day', help='Drops from the central kitchen each day.')
    esg_cat_service_notes = fields.Text(
        string='Service Arrangement',
        help='Dining hall, servery, utilities, equipment, wash-up: who provides what.')
    esg_cat_dietary_notes = fields.Text(string='Dietary Requirements')
    esg_cat_cycle_days = fields.Integer(
        string='Menu Cycle (days)', help='Days before the menu repeats. Optional.')
    # Mandate rules: what the daily headcount instruction and the monthly bill rest on.
    esg_cat_mandate_cutoff = fields.Char(
        string='Mandate Cut-off', help='When the client confirms tomorrow\'s heads, e.g. 16:00 the day before.')
    esg_cat_mandate_tolerance = fields.Float(
        string='Mandate Tolerance %', help='Variation accepted on the day without notice.')
    esg_cat_billing_rule = fields.Selection(BILLING_RULES, string='Billing Rule')
    esg_cat_ramadan = fields.Selection(RAMADAN, string='Ramadan Service')
    esg_cat_ramadan_notes = fields.Char(string='Ramadan Notes')
    esg_cat_currency_id = fields.Many2one(
        'res.currency', compute='_compute_esg_cat_currency_id', string='Catering Currency')
    esg_cat_mobilisation_amount = fields.Monetary(
        string='Mobilisation (one-off)', currency_field='esg_cat_currency_id',
        help='Start-up cost billed once: hot boxes, vans, equipment, kitchen set-up.')
    esg_cat_mobilisation_scope = fields.Text(string='Mobilisation Scope')
    esg_cat_equipment_owner = fields.Selection(EQUIPMENT_OWNER, string='Equipment at Exit')

    # Event brief: what the client wants on the day, and the terms the booking
    # is made on. All of it travels onto the event quotation.
    esg_evt_date = fields.Datetime(string='Event Date')
    esg_evt_venue = fields.Char(string='Venue')
    esg_evt_guests = fields.Integer(string='Guest Count')
    esg_evt_style = fields.Selection(EVENT_STYLES, string='Service Style')
    esg_evt_menu_preference = fields.Text(string='Menu Preference')
    esg_evt_staffing = fields.Text(string='Staffing Needs', help='Waiters, chefs at live stations, supervisors.')
    esg_evt_equipment = fields.Text(string='Equipment Needs', help='Chafing dishes, tables, linen, crockery, tents.')
    esg_evt_transport = fields.Text(string='Transport and Set-up', help='Vehicles, set-up and dismantling times.')
    esg_evt_pricing = fields.Selection(
        EVENT_PRICING, string='Pricing Basis', default='per_head',
        help='How the client pays for the event. The client rate is the same either way.\n\n'
             'Per head: line quantity = number of guests, unit price = rate per guest.\n'
             'Example: 600 guests x AED 109.24 = AED 65,544.00. The quotation column reads '
             '"Rate per head". If the confirmed headcount changes at the headcount lock, '
             'change the quantity and the total follows (650 x 109.24).\n\n'
             'Lump sum: line quantity = 1, unit price = the whole event price.\n'
             'Example: 1 x AED 65,545.70. The quotation column reads "Amount". The price '
             'stays fixed whatever the final guest count, unless a revision is agreed.\n\n'
             'With itemised lines the food stays per head and staff, equipment and '
             'transport stay fixed amounts; this setting then only changes the column heading.')
    esg_evt_layout = fields.Selection(
        QUOTE_LAYOUTS, string='Quotation Layout', default='itemised',
        help='Ask the client at the event brief how they want to see the price.\n\n'
             'Itemised lines: food, staff, equipment and transport each on their own line. '
             'Example: food 600 x 81.91 + staff 6,004.73 + equipment 7,308.11 + transport 3,086.86.\n\n'
             'One package line: one all-inclusive line listing what it includes.\n'
             'Per head: quantity = guests, unit price = client rate / guests (600 x 109.24).\n'
             'Lump sum: quantity = 1, unit price = client rate (1 x 65,545.70).')
    esg_evt_headcount_lock_hours = fields.Integer(
        string='Final Headcount Locked (hours before)', default=48,
        help='The guest count billed is fixed this many hours before the event.')
    esg_evt_cancellation_term_id = fields.Many2one(
        'esg.catering.cancellation.term', string='Cancellation Policy',
        domain="[('company_id', 'in', [company_id, False])]",
        help='Standard policy from Configuration; its wording is copied below and can be adjusted for this client.')
    esg_evt_cancellation_terms = fields.Text(string='Cancellation Terms')

    @api.onchange('esg_evt_cancellation_term_id')
    def _onchange_esg_evt_cancellation_term_id(self):
        for record in self:
            if record.esg_evt_cancellation_term_id:
                record.esg_evt_cancellation_terms = record.esg_evt_cancellation_term_id.terms

    @api.depends('company_id')
    def _compute_esg_cat_currency_id(self):
        for record in self:
            record.esg_cat_currency_id = (record.company_id or self.env.company).currency_id

    @api.depends('esg_cat_meal_type_ids')
    def _compute_esg_cat_meals_per_day(self):
        for record in self:
            record.esg_cat_meals_per_day = len(record.esg_cat_meal_type_ids)

    def _esg_cat_terms_values(self):
        self.ensure_one()
        values = {}
        for name in TERMS_FIELDS:
            value = self[name]
            if isinstance(value, models.BaseModel):
                value = ([fields.Command.set(value.ids)] if self._fields[name].type == 'many2many'
                         else value.id)
            values[name] = value
        return values


class EsgCateringChild(models.AbstractModel):
    """A list that belongs to an opportunity and is copied onto its quotation."""
    _name = 'esg.catering.child'
    _description = 'Catering opportunity / quotation list'
    _order = 'sequence, id'

    lead_id = fields.Many2one('crm.lead', ondelete='cascade', index=True)
    order_id = fields.Many2one('sale.order', ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)


class EsgCateringMix(models.Model):
    _name = 'esg.catering.mix'
    _inherit = 'esg.catering.child'
    _description = 'Catering Workforce Mix'

    group = fields.Selection(WORKFORCE_GROUPS, required=True, default='south_asian')
    # Heads are what the site visit counts; the share follows from them.
    heads = fields.Integer(string='Heads')
    share = fields.Float(string='Share %', compute='_compute_share', store=True, digits=(5, 1))
    cuisine_id = fields.Many2one('esg.catering.cuisine', string='Preferred Cuisine', ondelete='restrict')
    cuisine = fields.Char(string='Preferred Cuisine (text)', compute='_compute_cuisine_text', store=True, readonly=False)

    @api.depends('cuisine_id')
    def _compute_cuisine_text(self):
        for record in self:
            record.cuisine = record.cuisine_id.name if record.cuisine_id else record.cuisine
    spice = fields.Selection(SPICE, string='Spice Level')
    notes = fields.Char()

    @api.depends('heads', 'lead_id.esg_cat_headcount', 'order_id.esg_cat_headcount')
    def _compute_share(self):
        for line in self:
            total = (line.lead_id or line.order_id).esg_cat_headcount or 0
            line.share = (line.heads or 0) * 100.0 / total if total else 0.0


class EsgCateringSite(models.Model):
    _name = 'esg.catering.site'
    _inherit = 'esg.catering.child'
    _description = 'Catering Delivery Point'

    name = fields.Char(string='Site / Camp', required=True)
    address = fields.Char()
    headcount = fields.Integer()
    meal_type_ids = fields.Many2many('esg.catering.meal.type', 'esg_catering_site_meal_type_rel', 'site_id',
                                     'meal_type_id', string='Meals')
    breakfast = fields.Boolean(compute='_compute_meal_flags', inverse='_inverse_breakfast', store=True)
    lunch = fields.Boolean(compute='_compute_meal_flags', inverse='_inverse_lunch', store=True)
    dinner = fields.Boolean(compute='_compute_meal_flags', inverse='_inverse_dinner', store=True)

    @api.depends('meal_type_ids.code')
    def _compute_meal_flags(self):
        for site in self:
            codes = set(site.meal_type_ids.mapped('code'))
            site.breakfast = 'breakfast' in codes
            site.lunch = 'lunch' in codes
            site.dinner = 'dinner' in codes

    def _set_flag(self, code):
        meal = self.env['esg.catering.meal.type'].with_context(active_test=False).search([('code', '=', code)],
                                                                                         limit=1)
        for site in self.filtered(lambda s: meal):
            site.meal_type_ids = [fields.Command.link(meal.id) if site[code] else fields.Command.unlink(meal.id)]

    def _inverse_breakfast(self):
        self._set_flag('breakfast')

    def _inverse_lunch(self):
        self._set_flag('lunch')

    def _inverse_dinner(self):
        self._set_flag('dinner')

    drop_times = fields.Char(string='Drop Times', help='E.g. 05:30 / 11:30 / 18:30.')
    distance_km = fields.Float(string='Distance (km)', help='From the central kitchen.')
    notes = fields.Char()


class EsgCateringRamp(models.Model):
    _name = 'esg.catering.ramp'
    _inherit = 'esg.catering.child'
    _description = 'Catering Headcount Ramp-up'
    _order = 'date_from, id'

    date_from = fields.Date(string='From', required=True)
    headcount = fields.Integer()
    min_headcount = fields.Integer(string='Minimum')
    notes = fields.Char()


class EsgCateringExtraItem(models.Model):
    """Priced add-ons the client can tick on an industrial contract (juice, buttermilk, fruit ...)."""
    _name = 'esg.catering.extra.item'
    _description = 'Catering Add-on'
    _order = 'sequence, name'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company)
    meal = fields.Selection(selection=_meal_selection_fn, string='Served With')
    unit = fields.Char(default='Per head per day')
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.company.currency_id)
    rate = fields.Monetary(currency_field='currency_id', help='Standard selling rate; can be changed per client.')
    product_id = fields.Many2one('product.product', string='Billing Product',
                                 help='Product invoiced for this add-on.')


class EsgCateringExtra(models.Model):
    _name = 'esg.catering.extra'
    _inherit = 'esg.catering.child'
    _description = 'Catering Additional Service'

    item_id = fields.Many2one('esg.catering.extra.item', string='Add-on', ondelete='restrict')
    name = fields.Char(string='Service', required=True)
    unit = fields.Char(default='Per head')
    currency_id = fields.Many2one(
        'res.currency', compute='_compute_currency_id')
    rate = fields.Monetary(currency_field='currency_id')
    meal = fields.Selection(selection=_meal_selection_fn, string='With Meal')
    notes = fields.Char()

    @api.onchange('item_id')
    def _onchange_item_id(self):
        if self.item_id:
            self.name = self.item_id.name
            self.unit = self.item_id.unit
            self.rate = self.item_id.rate
            self.meal = self.item_id.meal

    @api.depends('lead_id.company_id', 'order_id.company_id')
    def _compute_currency_id(self):
        for line in self:
            company = (line.lead_id or line.order_id).company_id or self.env.company
            line.currency_id = company.currency_id


class EsgCateringSla(models.Model):
    _name = 'esg.catering.sla'
    _inherit = 'esg.catering.child'
    _description = 'Catering Service Level'

    name = fields.Char(string='Measure', required=True)
    target = fields.Char()
    penalty = fields.Char(string='Remedy / Penalty')


class EsgCateringCancellationTerm(models.Model):
    """Standard cancellation policies for event bookings, chosen per quotation."""
    _name = 'esg.catering.cancellation.term'
    _description = 'Event Cancellation Policy'
    _order = 'sequence, name'

    name = fields.Char(string='Policy', required=True)
    sequence = fields.Integer(default=10)
    terms = fields.Text(string='Wording on the Quotation', required=True)
    company_id = fields.Many2one('res.company', string='Company', default=lambda self: self.env.company)
    active = fields.Boolean(default=True)


class EsgCateringCertificate(models.Model):
    """ECS's own certificates and permits, offered in tender compliance packs."""
    _name = 'esg.catering.certificate'
    _description = 'Catering Certificate'
    _order = 'valid_until, name'

    name = fields.Char(required=True)
    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company, index=True)
    authority = fields.Char(string='Issued By')
    reference = fields.Char()
    valid_until = fields.Date(string='Valid Until')
    state = fields.Selection(
        [('valid', 'Valid'), ('expiring', 'Expires within 60 days'), ('expired', 'Expired')],
        compute='_compute_state')
    attachment_ids = fields.Many2many(
        'ir.attachment', 'esg_catering_certificate_attachment_rel', 'certificate_id',
        'attachment_id', string='Document')
    active = fields.Boolean(default=True)

    @api.depends('valid_until')
    def _compute_state(self):
        today = fields.Date.context_today(self)
        for cert in self:
            if not cert.valid_until or cert.valid_until > fields.Date.add(today, days=60):
                cert.state = 'valid'
            elif cert.valid_until < today:
                cert.state = 'expired'
            else:
                cert.state = 'expiring'


class EsgCateringMenu(models.Model):
    """A standard menu cycle the commercial team starts each client's menu from."""
    _name = 'esg.catering.menu'
    _description = 'Catering Menu Cycle'
    _order = 'name'

    name = fields.Char(required=True)
    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company, index=True)
    active = fields.Boolean(default=True)
    menu_type = fields.Selection(MENU_TYPES, string='Menu Type')
    cycle_days = fields.Integer(string='Cycle (days)')
    notes = fields.Text()
    line_ids = fields.One2many('esg.catering.menu.line', 'menu_id', string='Dishes', copy=True)


class EsgCateringCuisine(models.Model):
    _name = 'esg.catering.cuisine'
    _description = 'Catering Cuisine'
    _order = 'sequence, name'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)

    _unique_name = models.Constraint('UNIQUE(name)', 'This cuisine already exists.')


class EsgCateringFeedback(models.Model):
    """Standard client feedback at a tasting, each tied to its outcome."""
    _name = 'esg.catering.feedback'
    _description = 'Catering Tasting Feedback'
    _order = 'sequence, name'

    name = fields.Char(string='Feedback', required=True, translate=True)
    outcome = fields.Selection(FEEDBACK, required=True, default='approved',
                               help='Rejected dishes never reach the quotation.')
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)

    _unique_name = models.Constraint('UNIQUE(name)', 'This feedback already exists.')


class EsgCateringCourse(models.Model):
    _name = 'esg.catering.course'
    _description = 'Catering Course'
    _order = 'sequence, name'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    code = fields.Char(help='Technical key of the course list it replaced.')
    active = fields.Boolean(default=True)
    service_kind = fields.Selection([('both', 'Event and industrial'), ('event', 'Event catering'),
                                     ('industrial', 'Industrial catering')], string='Used For', default='both',
                                    required=True, help='Which catering service offers this course.')
    company_ids = fields.Many2many('res.company', 'esg_catering_course_company_rel', 'course_id', 'company_id',
                                   string='Companies', help='Empty = every catering company.')
    allow_repeat = fields.Boolean(
        string='May Repeat Daily',
        help='Staples served every day (rice, bread, tea): exempt from the no-repeat-in-a-week rule.')


class EsgCateringDish(models.Model):
    """A dish the kitchen offers, with its standard portion and dietary facts."""
    _name = 'esg.catering.dish'
    _inherit = ['image.mixin']
    _description = 'Catering Dish'
    _order = 'course_sequence, name'

    name = fields.Char(string='Dish', required=True)
    course_id = fields.Many2one('esg.catering.course', string='Course', ondelete='restrict')
    course_sequence = fields.Integer(related='course_id.sequence', store=True)
    cuisine_id = fields.Many2one('esg.catering.cuisine', string='Cuisine', ondelete='restrict')
    cuisine = fields.Char(string='Cuisine (text)', compute='_compute_cuisine_text', store=True, readonly=False)

    @api.depends('cuisine_id')
    def _compute_cuisine_text(self):
        for record in self:
            record.cuisine = record.cuisine_id.name if record.cuisine_id else record.cuisine

    is_veg = fields.Boolean(string='Vegetarian')
    menu_description = fields.Char(string='Menu Description', translate=True,
                                   help='One line the client reads on the digital menu.')
    spicy = fields.Boolean(string='Spicy')
    chef_special = fields.Boolean(string="Chef's Special")
    portion = fields.Char(help='Standard portion, e.g. 350 g, 1 piece.')
    calories = fields.Integer(string='kcal per portion')
    allergens = fields.Char()
    diet = fields.Char(help='E.g. diabetic, low-salt, soft, gluten-free.')
    notes = fields.Text()
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company, index=True)
    active = fields.Boolean(default=True)


class EsgCateringMenuLine(models.Model):
    _name = 'esg.catering.menu.line'
    _description = 'Catering Menu Dish'
    _order = 'day, meal_sequence, sequence, id'

    menu_id = fields.Many2one('esg.catering.menu', ondelete='cascade', index=True)
    lead_id = fields.Many2one('crm.lead', ondelete='cascade', index=True)
    order_id = fields.Many2one('sale.order', ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    day = fields.Integer(string='Day', default=1, help='Day of the menu cycle.', aggregator=None)
    cycle_week = fields.Integer(string='Menu Week', compute='_compute_cycle_week', inverse='_inverse_cycle_week',
                                store=True, aggregator=None, help='Which menu week of the cycle: 1, 2, 3 ...')
    dow = fields.Selection([('0', 'Monday'), ('1', 'Tuesday'), ('2', 'Wednesday'), ('3', 'Thursday'),
                            ('4', 'Friday'), ('5', 'Saturday'), ('6', 'Sunday')], string='Day of Week',
                           compute='_compute_cycle_week', inverse='_inverse_cycle_week', store=True)
    weekday = fields.Char(string='Weekday', compute='_compute_weekday')
    repeats_in = fields.Char(string='Served in Contract Weeks', compute='_compute_repeats_in',
                             help='Which weeks of the contract use this menu week.')
    meal = fields.Selection(selection=_meal_selection_fn, required=True, default='lunch')
    meal_sequence = fields.Integer(compute='_compute_meal_sequence', store=True)
    course = fields.Selection(COURSES, string='Course (old list)')
    # Dishes are limited to the user's companies by their record rule.
    dish_id = fields.Many2one('esg.catering.dish', string='Dish', ondelete='restrict')
    course_id = fields.Many2one('esg.catering.course', string='Course', ondelete='restrict',
                                compute='_compute_from_dish', store=True, readonly=False, precompute=True)
    dish = fields.Char(string='Dish Name', required=True,
                       compute='_compute_from_dish', store=True, readonly=False, precompute=True)
    cuisine_id = fields.Many2one('esg.catering.cuisine', string='Cuisine', ondelete='restrict')
    cuisine = fields.Char(string='Cuisine (text)', compute='_compute_cuisine_text', store=True, readonly=False)

    @api.depends('cuisine_id')
    def _compute_cuisine_text(self):
        for record in self:
            record.cuisine = record.cuisine_id.name if record.cuisine_id else record.cuisine
    @api.depends('day')
    def _compute_cycle_week(self):
        for line in self:
            day = max(line.day or 1, 1)
            line.cycle_week = (day - 1) // 7 + 1
            line.dow = str((day - 1) % 7)

    @api.depends('day')
    def _compute_weekday(self):
        for line in self:
            line.weekday = WEEKDAY_NAMES[(max(line.day or 1, 1) - 1) % 7]

    def _inverse_cycle_week(self):
        for line in self:
            week = max(line.cycle_week or 1, 1)
            dow = int(line.dow or 0)
            line.day = (week - 1) * 7 + dow + 1

    @api.onchange('cycle_week', 'dow')
    def _onchange_week_dow(self):
        for line in self:
            line.day = (max(line.cycle_week or 1, 1) - 1) * 7 + int(line.dow or 0) + 1

    @api.depends('cycle_week', 'lead_id.esg_cat_cycle_id.length', 'order_id.esg_cat_cycle_id.length',
                 'lead_id.esg_cat_cycle_id.mode', 'order_id.esg_cat_cycle_id.mode')
    def _compute_repeats_in(self):
        for line in self:
            cycle = (line.lead_id or line.order_id).esg_cat_cycle_id if (line.lead_id or line.order_id) else False
            if not cycle or cycle.mode != 'weeks' or not cycle.length:
                line.repeats_in = False
                continue
            first = line.cycle_week or 1
            weeks = [first + i * cycle.length for i in range(4)]
            line.repeats_in = _('Weeks %s ...') % ', '.join(str(w) for w in weeks)

    def _esg_menu_owner(self):
        return self.menu_id or self.lead_id or self.order_id

    def _esg_overlaps(self, other):
        """Two versions of a menu slot overlap in time (dates empty = open-ended)."""
        self.ensure_one()
        return (not self.valid_to or not other.valid_from or other.valid_from <= self.valid_to) and \
            (not other.valid_to or not self.valid_from or self.valid_from <= other.valid_to)

    @api.constrains('dish_id', 'dish', 'day', 'meal', 'feedback', 'valid_from', 'valid_to')
    def _check_no_repeat_in_week(self):
        """Industrial cycle menus: a dish is served at most once per meal in a cycle week."""
        for line in self:
            owner = line._esg_menu_owner()
            if not owner or line.feedback == 'rejected':
                continue
            if owner._name != 'esg.catering.menu' and getattr(owner, 'esg_cat_mode', False) == 'event':
                continue
            field = {'esg.catering.menu': 'menu_id', 'crm.lead': 'lead_id', 'sale.order': 'order_id'}[owner._name]
            week = (max(line.day or 1, 1) - 1) // 7
            key = line.dish_id.id or (line.dish or '').strip().lower()
            if not key:
                continue
            if (line.course_id or line.dish_id.course_id).allow_repeat:
                continue
            siblings = self.search([(field, '=', owner.id), ('id', '!=', line.id), ('meal', '=', line.meal),
                                    ('day', '>=', week * 7 + 1), ('day', '<=', week * 7 + 7),
                                    ('feedback', '!=', 'rejected')])
            clash = siblings.filtered(lambda l: (l.dish_id.id or (l.dish or '').strip().lower()) == key
                                      and line._esg_overlaps(l))
            if clash:
                raise ValidationError(_(
                    '"%(dish)s" is already on the %(meal)s menu on day %(other)s of week %(week)s. '
                    'A dish cannot repeat in the same meal within a week.',
                    dish=line.dish_id.name or line.dish, meal=meal_label(self.env, line.meal),
                    other=clash[0].day, week=week + 1))
    is_veg = fields.Boolean(string='Veg')
    portion = fields.Char(help='E.g. 350 g, 1 piece.')
    sampled = fields.Boolean(help='Presented at the food sampling.')
    valid_from = fields.Date(string='Served From', copy=False,
                             help='Contracts: first day this version of the menu is served (empty = from the start).')
    valid_to = fields.Date(string='Served Until', copy=False,
                           help='Contracts: last day this version is served; a planned change replaces it after.')
    feedback_id = fields.Many2one('esg.catering.feedback', string='Feedback', ondelete='restrict',
                                  help='What the client said at the tasting, from the feedback list.')
    feedback = fields.Selection(FEEDBACK, string='Outcome', compute='_compute_feedback_outcome',
                                store=True, readonly=False, precompute=True,
                                help='Approved, change requested or rejected; set by the feedback chosen.')
    feedback_note = fields.Char(string='Feedback Note')
    score_taste = fields.Selection(SCORES, string='Taste')
    score_portion = fields.Selection(SCORES, string='Portion')
    score_presentation = fields.Selection(SCORES, string='Presentation')
    score_temperature = fields.Selection(SCORES, string='Temperature')
    score = fields.Float(string='Score', compute='_compute_score', store=True, digits=(3, 1),
                         help='Average of the sampling scores given, out of 5.')
    calories = fields.Integer(string='kcal')
    allergens = fields.Char()
    diet = fields.Char(help='E.g. diabetic, low-salt, soft.')

    @api.depends('score_taste', 'score_portion', 'score_presentation', 'score_temperature')
    def _compute_score(self):
        for line in self:
            given = [int(v) for v in (line.score_taste, line.score_portion,
                                      line.score_presentation, line.score_temperature) if v]
            line.score = sum(given) / len(given) if given else 0.0

    @api.depends('feedback_id')
    def _compute_feedback_outcome(self):
        for line in self:
            line.feedback = line.feedback_id.outcome if line.feedback_id else line.feedback

    @api.depends('dish_id')
    def _compute_from_dish(self):
        for line in self:
            if line.dish_id:
                line.dish = line.dish_id.name
                line.course_id = line.dish_id.course_id or line.course_id
            else:
                line.dish = line.dish
                line.course_id = line.course_id

    @api.onchange('dish_id')
    def _onchange_dish_id(self):
        for line in self.filtered('dish_id'):
            dish = line.dish_id
            line.is_veg = dish.is_veg
            line.cuisine_id = dish.cuisine_id or line.cuisine_id
            line.portion = dish.portion or line.portion
            line.calories = dish.calories or line.calories
            line.allergens = dish.allergens or line.allergens
            line.diet = dish.diet or line.diet

    @api.depends('meal')
    def _compute_meal_sequence(self):
        for line in self:
            line.meal_sequence = meal_order(self.env).get(line.meal, 99)

    def _esg_copy_values(self):
        return [{
            'sequence': line.sequence, 'day': line.day, 'meal': line.meal,
            'course': line.course, 'course_id': line.course_id.id, 'dish_id': line.dish_id.id,
            'dish': line.dish, 'cuisine_id': line.cuisine_id.id, 'cuisine': line.cuisine,
            'is_veg': line.is_veg, 'portion': line.portion, 'sampled': line.sampled,
            'feedback_id': line.feedback_id.id,
            'feedback': line.feedback, 'feedback_note': line.feedback_note,
            'score_taste': line.score_taste, 'score_portion': line.score_portion,
            'score_presentation': line.score_presentation,
            'score_temperature': line.score_temperature,
            'calories': line.calories, 'allergens': line.allergens, 'diet': line.diet,
        } for line in self]


def _esg_is_catering(record):
    # Company-specific by design: the catering steps belong to the company that
    # runs the catering proposal, not to any service whose name says catering.
    return record.company_id.esg_portal_offer_template == 'catering'


def _esg_cat_mode(record):
    if not _esg_is_catering(record):
        return False
    return record.esg_service_type_id.esg_catering_mode or 'industrial'


class EsgCateringServiceType(models.Model):
    _inherit = 'esg.crm.service.type'

    esg_catering_mode = fields.Selection(
        CATERING_MODES, string='Catering Kind',
        help='For the catering company: which requirement sheet, pre-quote '
             'checks and quotation layout this service uses.')


class CrmLeadCatering(models.Model):
    _name = 'crm.lead'
    _inherit = ['crm.lead', 'esg.catering.terms.mixin']

    esg_is_catering = fields.Boolean(compute='_compute_esg_is_catering')
    esg_cat_mode = fields.Selection(CATERING_MODES, compute='_compute_esg_cat_mode', string='Catering Kind')

    def action_esg_weekly_menu(self):
        """The menu cycle as a weekly grid: one group per week, day by day, meal by meal."""
        self.ensure_one()
        field = 'lead_id' if self._name == 'crm.lead' else 'order_id'
        return {
            'type': 'ir.actions.act_window', 'name': _('Weekly Menu Plan'),
            'res_model': 'esg.catering.menu.line', 'view_mode': 'list,pivot',
            'views': [(self.env.ref('custom_crm_sales.esg_catering_menu_line_list').id, 'list'), (False, 'pivot')],
            'domain': [(field, '=', self.id)],
            'context': {'default_%s' % field: self.id, 'group_by': ['cycle_week', 'dow'],
                        'create': self._name == 'crm.lead'},
        }
    esg_evt_venue_check_date = fields.Date(string='Venue Check Date')
    esg_evt_venue_notes = fields.Text(
        string='Venue Findings',
        help='Access, power, water, kitchen or holding area, set-up space, restrictions.')
    esg_cat_site_visit_date = fields.Date(string='Site Visit Date')
    esg_cat_visit_employee_ids = fields.Many2many(
        'hr.employee', 'esg_crm_lead_visit_employee_rel', 'lead_id', 'employee_id',
        string='Visited By', domain="[('company_id', 'in', [company_id, False])]",
        help='The ECS team who went to the site or venue: sales, chef, operations.')
    esg_cat_sampling_date = fields.Date(string='Sampling Date')
    esg_cat_sampling_location = fields.Char(string='Sampling Location')
    esg_cat_sampling_feedback = fields.Text(string='Overall Feedback')
    esg_cat_menu_adjusted = fields.Boolean(
        string='Menu Cycle Adjusted',
        help='The menu has been changed to reflect the sampling feedback.')
    esg_cat_menu_template_id = fields.Many2one(
        'esg.catering.menu', string='Start from Menu',
        domain="[('company_id', 'in', [company_id, False])]")
    esg_cat_menu_line_ids = fields.One2many('esg.catering.menu.line', 'lead_id', string='Menu Cycle')
    esg_cat_mix_ids = fields.One2many('esg.catering.mix', 'lead_id', string='Workforce Mix')
    esg_cat_mix_total = fields.Float(string='Mix Total %', compute='_compute_esg_cat_mix_total')
    esg_cat_site_ids = fields.One2many('esg.catering.site', 'lead_id', string='Delivery Points')
    esg_cat_ramp_ids = fields.One2many('esg.catering.ramp', 'lead_id', string='Headcount Ramp-up')
    esg_cat_extra_ids = fields.One2many('esg.catering.extra', 'lead_id', string='Additional Services')
    esg_cat_sla_ids = fields.One2many('esg.catering.sla', 'lead_id', string='Service Levels')

    @api.depends('esg_cat_mix_ids.share')
    def _compute_esg_cat_mix_total(self):
        for record in self:
            record.esg_cat_mix_total = sum(record.esg_cat_mix_ids.mapped('share'))
    # 9 - compliance pack, 10 - deal economics, 12 - incumbent: internal.
    esg_cat_certificate_ids = fields.Many2many(
        'esg.catering.certificate', 'esg_crm_lead_catering_certificate_rel', 'lead_id',
        'certificate_id', string='Compliance Pack',
        domain="[('company_id', '=', company_id)]")
    esg_cat_compliance_issue = fields.Boolean(compute='_compute_esg_cat_compliance_issue')
    esg_cat_sampling_attendees = fields.Char(string='Attended By')
    esg_cat_sampling_score = fields.Float(
        string='Average Score', compute='_compute_esg_cat_sampling_score', digits=(3, 1))
    esg_cat_days_per_month = fields.Integer(string='Service Days / Month', default=30)
    esg_cat_service_days = fields.Selection(
        [('5', 'Monday to Friday'), ('6', 'Monday to Saturday'), ('7', 'Monday to Sunday')],
        string='Service Days', default='7', required=True,
        help='Days of the week the menu cycle covers. The client menu planner link shows exactly these days.')
    esg_cat_fixed_cost = fields.Monetary(
        string='Fixed Monthly Cost', currency_field='esg_cat_currency_id',
        help='Costs that do not move with headcount: site staff, vehicles, '
             'equipment rental. Already inside the BOQ cost; stated here so the '
             'margin can be read at a lower headcount.')
    esg_cat_margin_quoted = fields.Float(
        string='Margin at Quoted Heads %', compute='_compute_esg_cat_economics', digits=(16, 1))
    esg_cat_margin_minimum = fields.Float(
        string='Margin at Minimum Heads %', compute='_compute_esg_cat_economics', digits=(16, 1))
    esg_cat_breakeven_heads = fields.Integer(
        string='Break-even Headcount', compute='_compute_esg_cat_economics')
    esg_cat_incumbent = fields.Char(string='Current Caterer')
    esg_cat_incumbent_rate = fields.Monetary(
        string='Their Rate / Head / Day', currency_field='esg_cat_currency_id')
    esg_cat_switch_reason = fields.Text(string='Why They Are Switching')

    @api.depends('esg_cat_certificate_ids.valid_until')
    def _compute_esg_cat_compliance_issue(self):
        for lead in self:
            lead.esg_cat_compliance_issue = any(
                cert.state != 'valid' for cert in lead.esg_cat_certificate_ids)

    @api.depends('esg_cat_menu_line_ids.score')
    def _compute_esg_cat_sampling_score(self):
        for lead in self:
            scored = lead.esg_cat_menu_line_ids.filtered('score').mapped('score')
            lead.esg_cat_sampling_score = sum(scored) / len(scored) if scored else 0.0

    @api.depends('esg_cat_headcount', 'esg_cat_min_headcount', 'esg_cat_fixed_cost',
                 'esg_boq_client_rate', 'esg_boq_cost_with_overhead')
    def _compute_esg_cat_economics(self):
        """Margin at the quoted and at the minimum headcount, and where it breaks even.

        Revenue and variable cost scale with heads; the fixed cost does not. So
        a deal at 23% on 850 heads can be well under the floor at 600 -- the
        risk a caterer prices for and a per-meal BOQ cannot show.
        """
        for lead in self:
            heads = lead.esg_cat_headcount
            revenue = lead.esg_boq_client_rate
            cost = lead.esg_boq_cost_with_overhead
            lead.esg_cat_margin_quoted = (revenue - cost) / revenue * 100.0 if revenue else 0.0
            lead.esg_cat_margin_minimum = 0.0
            lead.esg_cat_breakeven_heads = 0
            if not (heads and revenue):
                continue
            fixed = min(lead.esg_cat_fixed_cost, cost)
            variable_per_head = (cost - fixed) / heads
            revenue_per_head = revenue / heads
            minimum = lead.esg_cat_min_headcount or heads
            revenue_min = revenue_per_head * minimum
            cost_min = variable_per_head * minimum + fixed
            lead.esg_cat_margin_minimum = (
                (revenue_min - cost_min) / revenue_min * 100.0 if revenue_min else 0.0)
            contribution = revenue_per_head - variable_per_head
            lead.esg_cat_breakeven_heads = (
                int(-(-fixed // contribution)) if contribution > 0 and fixed else 0)

    @api.depends('company_id.esg_portal_offer_template')
    def _compute_esg_is_catering(self):
        for lead in self:
            lead.esg_is_catering = _esg_is_catering(lead)

    @api.depends('company_id.esg_portal_offer_template', 'esg_service_type_id.esg_catering_mode')
    def _compute_esg_cat_mode(self):
        for lead in self:
            lead.esg_cat_mode = _esg_cat_mode(lead)

    def _esg_prequote_digest(self, include_catalog=True):
        """For catering, the scope checked is the requirement sheet, not the BOQ.

        Catering checks come before costing: the site visit or event brief,
        the tasting, then the Service Required and BOQ lines are priced. The
        generic fingerprint counts those lines, so pricing a deal after its
        checks marked them "requirements changed" and blocked the quotation.
        Here the fingerprint covers the enquiry, the service and the
        requirement sheet itself; changing the headcount, meals, kitchen,
        event date, venue or guests still sends the checks round again.
        """
        if not (include_catalog and len(self) == 1 and self.esg_is_catering):
            return super()._esg_prequote_digest(include_catalog=include_catalog)
        base = super()._esg_prequote_digest(include_catalog=False)
        sheet = [self.esg_service_line.id, self.esg_service_type_id.id,
                 self.esg_cat_headcount, self.esg_cat_min_headcount, self.esg_cat_meals_per_day,
                 self.esg_cat_menu_type, self.esg_cat_kitchen,
                 str(self.esg_evt_date), self.esg_evt_venue, self.esg_evt_guests, self.esg_evt_style]
        return hashlib.sha256(json.dumps([base, sheet], default=str).encode()).hexdigest()

    # -- One button per step -------------------------------------------------
    # Each section of the catering requirement sheet ends with the button that
    # completes its pre-quote check, so the salesperson fills the section and
    # moves the deal on from the same place, in the document's order.
    esg_cat_next_event = fields.Selection(
        ESG_STAGE_EVENTS, compute='_compute_esg_cat_next_event', string='Next Catering Step')

    esg_cat_done_requirements = fields.Boolean(compute='_compute_esg_cat_next_event')
    esg_cat_done_proposal = fields.Boolean(compute='_compute_esg_cat_next_event')
    esg_cat_done_sampling = fields.Boolean(compute='_compute_esg_cat_next_event')
    esg_cat_docs_requirements = fields.Integer(compute='_compute_esg_cat_next_event')
    esg_cat_docs_proposal = fields.Integer(compute='_compute_esg_cat_next_event')
    esg_cat_docs_sampling = fields.Integer(compute='_compute_esg_cat_next_event')

    @api.depends('esg_prequote_check_ids.state', 'esg_prequote_check_ids.active',
                 'esg_prequote_check_ids.stage_event')
    def _compute_esg_cat_next_event(self):
        for lead in self:
            checks = lead.esg_prequote_check_ids.filtered('active')
            pending = checks.filtered(lambda check: check.state == 'pending').sorted('id')
            lead.esg_cat_next_event = pending[:1].stage_event if pending else False
            for event in ('requirements', 'proposal', 'sampling'):
                mine = checks.filtered(lambda check: check.stage_event == event)
                lead['esg_cat_done_' + event] = bool(mine) and all(c.state == 'done' for c in mine)
                lead['esg_cat_docs_' + event] = len(mine.attachment_ids)

    def action_esg_cat_step_documents(self):
        """Attach or review the documents of one step (signed sheet, photos, notes)."""
        self.ensure_one()
        event = self.env.context.get('esg_step')
        check = self.esg_prequote_check_ids.filtered(
            lambda c: c.active and c.stage_event == event).sorted('id')[:1]
        if not check:
            raise UserError(_('Start the pre-quote checks first.'))
        action = check.action_open_documents()
        action['context'] = {}
        return action

    def action_esg_cat_print_step(self):
        """The step's sign-off sheet as a PDF, to sign on paper at the client."""
        self.ensure_one()
        step = self.env.context.get('esg_step') or self.esg_cat_next_event or 'requirements'
        # The step travels in the context: report data replaces the record ids
        # in the print URL, which printed an empty page.
        action = self.env.ref('custom_crm_sales.action_report_esg_cat_step').report_action(self)
        action['context'] = dict(action.get('context') or {}, esg_cat_step=step)
        return action

    def action_esg_cat_complete_step(self):
        self.ensure_one()
        event = self.env.context.get('esg_step')
        check = self.esg_prequote_check_ids.filtered(
            lambda c: c.active and c.state == 'pending' and c.stage_event == event).sorted('id')[:1]
        if not check:
            raise UserError(_('This step is already complete.'))
        if event == 'sampling' and not check.attachment_ids:
            # The signed sheet is the evidence: ask for it, then complete.
            action = check.action_open_documents()
            action['context'] = {'esg_complete_after_save': True}
            action['name'] = _('Attach the signed sampling sheet')
            return action
        check.action_complete()
        return True

    def _esg_prequote_digest_generic(self):
        """The fingerprint as computed before catering had its own (migration)."""
        return super()._esg_prequote_digest()

    def action_esg_load_menu_template(self):
        for lead in self:
            menu = lead.esg_cat_menu_template_id
            if not menu:
                raise UserError(_('Pick a menu to start from first.'))
            lead.esg_cat_menu_line_ids.unlink()
            lead.write({
                'esg_cat_menu_line_ids': [fields.Command.create(vals)
                                          for vals in menu.line_ids._esg_copy_values()],
                'esg_cat_cycle_days': lead.esg_cat_cycle_days or menu.cycle_days,
                'esg_cat_menu_type': lead.esg_cat_menu_type or menu.menu_type,
            })
        return True


class SaleOrderCatering(models.Model):
    _name = 'sale.order'
    _inherit = ['sale.order', 'esg.catering.terms.mixin']

    esg_is_catering = fields.Boolean(compute='_compute_esg_is_catering')
    esg_cat_mode = fields.Selection(CATERING_MODES, compute='_compute_esg_cat_mode', string='Catering Kind')

    def action_esg_weekly_menu(self):
        """The menu cycle as a weekly grid: one group per week, day by day, meal by meal."""
        self.ensure_one()
        field = 'lead_id' if self._name == 'crm.lead' else 'order_id'
        return {
            'type': 'ir.actions.act_window', 'name': _('Weekly Menu Plan'),
            'res_model': 'esg.catering.menu.line', 'view_mode': 'list,pivot',
            'views': [(self.env.ref('custom_crm_sales.esg_catering_menu_line_list').id, 'list'), (False, 'pivot')],
            'domain': [(field, '=', self.id)],
            'context': {'default_%s' % field: self.id, 'group_by': ['cycle_week', 'dow'],
                        'create': self._name == 'crm.lead'},
        }
    esg_cat_menu_line_ids = fields.One2many(
        'esg.catering.menu.line', 'order_id', string='Menu Cycle', copy=True)
    esg_cat_mix_ids = fields.One2many('esg.catering.mix', 'order_id', string='Workforce Mix', copy=True)
    esg_cat_mix_total = fields.Float(string='Mix Total %', compute='_compute_esg_cat_mix_total')
    esg_cat_site_ids = fields.One2many('esg.catering.site', 'order_id', string='Delivery Points', copy=True)
    esg_cat_ramp_ids = fields.One2many('esg.catering.ramp', 'order_id', string='Headcount Ramp-up', copy=True)
    esg_cat_extra_ids = fields.One2many('esg.catering.extra', 'order_id', string='Additional Services', copy=True)
    esg_cat_sla_ids = fields.One2many('esg.catering.sla', 'order_id', string='Service Levels', copy=True)

    @api.depends('esg_cat_mix_ids.share')
    def _compute_esg_cat_mix_total(self):
        for record in self:
            record.esg_cat_mix_total = sum(record.esg_cat_mix_ids.mapped('share'))
    esg_cat_certificate_ids = fields.Many2many(
        'esg.catering.certificate', 'esg_sale_order_catering_certificate_rel', 'order_id',
        'certificate_id', string='Compliance Pack', copy=True)
    # Rejected dishes are kept on the order for the record but never offered.
    esg_cat_offered_line_ids = fields.One2many(
        'esg.catering.menu.line', compute='_compute_esg_cat_offered_line_ids')

    @api.depends('company_id.esg_portal_offer_template')
    def _compute_esg_is_catering(self):
        for order in self:
            order.esg_is_catering = _esg_is_catering(order)

    @api.depends('company_id.esg_portal_offer_template', 'esg_service_type_id.esg_catering_mode')
    def _compute_esg_cat_mode(self):
        for order in self:
            order.esg_cat_mode = _esg_cat_mode(order)

    @api.depends('esg_cat_menu_line_ids.feedback')
    def _compute_esg_cat_offered_line_ids(self):
        for order in self:
            order.esg_cat_offered_line_ids = order.esg_cat_menu_line_ids.filtered(
                lambda line: line.feedback != 'rejected')

    def _esg_cat_menu_days(self):
        """The offered menu as [(day, [(meal label, [dish, ...]), ...]), ...]."""
        self.ensure_one()
        meal_labels = dict(meal_selection(self.env))
        days = {}
        for line in self.esg_cat_offered_line_ids:
            days.setdefault(line.day, {}).setdefault(line.meal, []).append(
                line.dish + (' (V)' if line.is_veg else ''))
        return [(day, [(meal_labels[meal], days[day][meal])
                       for meal, _label in meal_selection(self.env) if meal in days[day]])
                for day in sorted(days)]

    @api.model_create_multi
    def create(self, vals_list):
        orders = super().create(vals_list)
        for order in orders:
            lead = order.opportunity_id
            if not lead or not lead.esg_is_catering or order.esg_cat_menu_line_ids:
                continue
            values = lead._esg_cat_terms_values()
            if lead.esg_cat_menu_line_ids:
                values['esg_cat_menu_line_ids'] = [
                    fields.Command.create(vals)
                    for vals in lead.esg_cat_menu_line_ids._esg_copy_values()]
            for name in TERMS_LISTS:
                rows = []
                for line in lead[name]:
                    vals = line.copy_data()[0]
                    vals.update(lead_id=False, order_id=False)
                    rows.append(fields.Command.create(vals))
                if rows:
                    values[name] = rows
            if lead.esg_cat_certificate_ids:
                values['esg_cat_certificate_ids'] = [
                    fields.Command.set(lead.esg_cat_certificate_ids.ids)]
            order.write(values)
        return orders


class PrequoteCheckCateringEvidence(models.Model):
    """A catering check is done when its evidence is on the opportunity.

    Ticking "site visit done" with no headcount recorded, or "food sampling
    done" with no feedback, made the checklist a formality. Each of these
    checks now refuses to complete until what it stands for has been entered.
    Matched on the summaries of the catering pre-quote plan; checks from other
    plans are unaffected.
    """
    _inherit = 'esg.crm.prequote.check'

    def _esg_check_reviewer(self):
        super()._esg_check_reviewer()
        lead = self.lead_id
        if not lead.esg_is_catering:
            return
        title = (self.name or '').lower()
        event = self.stage_event or (
            'requirements' if title.startswith('site visit and requirement sheet')
            else 'sampling' if title.startswith('food sampling')
            else 'costing' if title.startswith('menu cycle') else False)
        missing = []
        if lead.esg_cat_mode == 'event':
            missing = self._esg_event_missing(lead, event)
        elif event == 'requirements':
            if not lead.esg_cat_headcount:
                missing.append(_('headcount'))
            if not lead.esg_cat_meals_per_day:
                missing.append(_('meals served'))
            if not lead.esg_cat_menu_type:
                missing.append(_('menu type'))
            if not lead.esg_cat_kitchen:
                missing.append(_('kitchen (delivered or on-site)'))
            if not (lead.expected_start_date and lead.duration):
                missing.append(_('contract start and period'))
        elif event == 'sampling':
            if not lead.esg_cat_sampling_date:
                missing.append(_('sampling date'))
            if not lead.esg_cat_menu_line_ids.filtered(lambda line: line.sampled and line.feedback):
                missing.append(_('at least one sampled dish with the client\'s feedback'))
            if not self.attachment_ids:
                missing.append(_('the signed sampling sheet (Documents on this check)'))
        elif event == 'costing':
            if not lead.esg_cat_menu_line_ids:
                missing.append(_('a menu cycle with its dishes'))
        if missing:
            raise UserError(_(
                '"%(check)s" cannot be completed yet. Record on the Catering '
                'Requirements tab: %(missing)s.',
                check=self.name, missing=', '.join(missing)))

    def _esg_event_missing(self, lead, event):
        """What an event check still lacks: brief, venue and menu, tasting."""
        missing = []
        if event == 'requirements':
            if not lead.esg_evt_date:
                missing.append(_('event date'))
            if not lead.esg_evt_venue:
                missing.append(_('venue'))
            if not lead.esg_evt_guests:
                missing.append(_('guest count'))
            if not lead.esg_evt_style:
                missing.append(_('service style'))
        elif event == 'proposal':
            if not lead.esg_evt_venue_check_date:
                missing.append(_('venue check date'))
            if not lead.esg_cat_menu_line_ids:
                missing.append(_('the proposed menu'))
        elif event == 'sampling':
            if not lead.esg_cat_sampling_date:
                missing.append(_('tasting date'))
            if not lead.esg_cat_menu_line_ids.filtered(lambda line: line.sampled and line.feedback):
                missing.append(_('at least one tasted dish with the client\'s feedback'))
            if not self.attachment_ids:
                missing.append(_('the signed tasting sheet (Documents on this check)'))
        return missing


class PrequoteCheckDocumentComplete(models.TransientModel):
    _inherit = 'esg.prequote.check.document'

    def action_save(self):
        res = super().action_save()
        if self.env.context.get('esg_complete_after_save'):
            self.check_id.action_complete()
            return {'type': 'ir.actions.client', 'tag': 'soft_reload'}
        return res


class PrequoteCheckStage(models.Model):
    """Completing a check moves the deal to the stage its plan names.

    Each check carries the event set on its plan line ("Moves Deal To"). A
    stage-tagged event is only reached once every open check for it is done,
    and only pipelines with a stage tagged for that event move at all.
    """
    _inherit = 'esg.crm.prequote.check'

    def write(self, values):
        res = super().write(values)
        if values.get('state') == 'done':
            for check in self.filtered('stage_event'):
                lead = check.lead_id
                if lead._esg_stage_event_met(check.stage_event):
                    lead._esg_advance_stage(check.stage_event)
        return res
