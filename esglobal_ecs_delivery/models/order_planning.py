"""Order Planning: the planning department's sheet for each confirmed catering order.

The sales order carries the commercial agreement. Once it is confirmed, planning takes over in its own
record: what was sold (BOQ, menu), where and when it is served, which kitchen cooks it, the team, the
preparation and procurement lead times, equipment and transport. When planning hands the order over,
production prepares it automatically within the lead time; until then the Kitchen Planner flags it.
"""
from markupsafe import escape as e

from odoo import _, api, fields, models
from odoo.exceptions import UserError

PLANNING_STATES = [('new', 'To Plan'), ('planning', 'In Planning'), ('handed_over', 'Planned'),
                   ('done', 'Done'), ('cancel', 'Cancelled')]


class EcsOrderPlanning(models.Model):
    _name = 'ecs.order.planning'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Order Planning'
    _order = 'service_date, id desc'

    name = fields.Char(compute='_compute_name', store=True)
    order_id = fields.Many2one('sale.order', required=True, ondelete='cascade', index=True, readonly=True)
    company_id = fields.Many2one(related='order_id.company_id', store=True)
    currency_id = fields.Many2one(related='order_id.currency_id')
    partner_id = fields.Many2one(related='order_id.partner_id', string='Client', store=True)
    opportunity_id = fields.Many2one(related='order_id.opportunity_id', string='Enquiry')
    kind = fields.Selection(related='order_id.esg_cat_mode', string='Service', store=True)
    state = fields.Selection(PLANNING_STATES, default='new', required=True, tracking=True, index=True,
                             group_expand='_group_expand_state')
    planner_id = fields.Many2one('res.users', string='Planner', tracking=True,
                                 default=lambda self: self.env.company.ecs_ops_manager_id)

    # when and where (from the order)
    service_date = fields.Date(string='Service Date', compute='_compute_service', store=True,
                               help='Event date, or the contract start for a recurring service.')
    service_end = fields.Date(string='Service Ends', compute='_compute_service', store=True)
    service_time = fields.Char(string='Service Time', compute='_compute_service')
    location = fields.Char(string='Location', compute='_compute_service')
    guests = fields.Integer(string='Guests / Heads', compute='_compute_service')
    kitchen_ids = fields.Many2many(related='order_id.ecs_kitchen_ids', string='Kitchen', readonly=False)
    style = fields.Selection(related='order_id.esg_evt_style', string='Service Style')

    # industrial service (contract)
    min_headcount = fields.Integer(related='order_id.esg_cat_min_headcount', string='Minimum Headcount')
    meal_type_ids = fields.Many2many(related='order_id.esg_cat_meal_type_ids', string='Meals Served')
    cycle_id = fields.Many2one(related='order_id.esg_cat_cycle_id', string='Menu Cycle')
    menu_type = fields.Selection(related='order_id.esg_cat_menu_type', string='Menu Type')
    drops_per_day = fields.Integer(related='order_id.esg_cat_drops_per_day', string='Deliveries per Day')
    mandate_cutoff = fields.Char(related='order_id.esg_cat_mandate_cutoff', string='Client Cut-off')
    service_notes = fields.Text(related='order_id.esg_cat_service_notes', string='Service Arrangement')
    sites_html = fields.Html(string='Delivery Points', compute='_compute_sold', sanitize=False)

    # what was sold
    boq_html = fields.Html(string='BOQ', compute='_compute_sold', sanitize=False)
    menu_html = fields.Html(string='Menu', compute='_compute_sold', sanitize=False)
    dietary_notes = fields.Text(related='order_id.esg_cat_dietary_notes', string='Dietary Requirements')
    amount_untaxed = fields.Monetary(related='order_id.amount_untaxed', string='Order Value')
    advance_status = fields.Selection(related='order_id.esg_advance_status', string='Advance')

    # planning
    prep_lead_days = fields.Integer(
        string='Preparation Lead Time (days)', tracking=True,
        help='How many days before service the production plan must be ready (dishes, raw materials).')
    procurement_lead_days = fields.Integer(
        string='Procurement Lead Time (days)', tracking=True,
        help='How many days suppliers need to deliver. Purchasing is raised this many days before the '
             'preparation date at the latest.')
    plan_from = fields.Date(string='Prepare From', compute='_compute_plan_dates', store=True,
                            help='The day production prepares this order (service date minus the preparation '
                                 'and procurement lead times).')
    team_line_ids = fields.One2many('ecs.order.planning.team', 'planning_id', string='Team')
    team_needed = fields.Integer(compute='_compute_team', string='People Needed')
    team_assigned = fields.Integer(compute='_compute_team', string='People Assigned')
    staffing_brief = fields.Text(related='order_id.esg_evt_staffing', string='Staffing in the Brief')
    equipment = fields.Text(string='Equipment', tracking=True)
    transport = fields.Text(string='Transport and Set-up', tracking=True)
    notes = fields.Html(string='Planning Notes')
    handed_over_on = fields.Datetime(readonly=True, copy=False)
    handed_over_by = fields.Many2one('res.users', readonly=True, copy=False)
    missing = fields.Char(string='Still to Plan', compute='_compute_missing')
    late_warning = fields.Char(compute='_compute_missing')

    _order_unique = models.Constraint('UNIQUE(order_id)', 'This order already has a planning sheet.')

    @api.depends('order_id.name', 'partner_id')
    def _compute_name(self):
        for sheet in self:
            sheet.name = '%s · %s' % (sheet.order_id.name or '', sheet.partner_id.commercial_partner_id.name or '')

    @api.depends('order_id.esg_evt_date', 'order_id.esg_expected_start_date', 'order_id.ecs_service_end',
                 'order_id.esg_cat_mode')
    def _compute_service(self):
        for sheet in self:
            order = sheet.order_id
            if order.esg_cat_mode == 'event':
                when = fields.Datetime.context_timestamp(order, order.esg_evt_date) if order.esg_evt_date else False
                sheet.service_date = when.date() if when else False
                sheet.service_end = sheet.service_date
                sheet.service_time = when.strftime('%H:%M') if when else ''
                sheet.location = order.esg_evt_venue or ''
                sheet.guests = order.esg_evt_guests
            else:
                sheet.service_date = order.esg_expected_start_date
                sheet.service_end = order.ecs_service_end if 'ecs_service_end' in order._fields else False
                sheet.service_time = ''
                sheet.location = ', '.join(order.esg_cat_site_ids.mapped('name')) or \
                    (order.partner_shipping_id.name or '')
                sheet.guests = order.esg_cat_headcount

    @api.depends('service_date', 'prep_lead_days', 'procurement_lead_days')
    def _compute_plan_dates(self):
        from datetime import timedelta
        for sheet in self:
            days = (sheet.prep_lead_days or 0) + (sheet.procurement_lead_days or 0)
            sheet.plan_from = sheet.service_date - timedelta(days=days) if sheet.service_date and days else False

    @api.depends('team_line_ids.qty', 'team_line_ids.employee_ids')
    def _compute_team(self):
        for sheet in self:
            sheet.team_needed = sum(sheet.team_line_ids.mapped('qty'))
            sheet.team_assigned = len(sheet.team_line_ids.employee_ids)

    def _compute_sold(self):
        for sheet in self:
            order = sheet.order_id
            rows = ''.join(
                '<tr><td>%s</td><td class="text-end">%s</td><td class="text-end">%s</td></tr>' % (
                    e((line.name or '').split('\n')[0]), '{:,.0f}'.format(line.product_uom_qty),
                    '{:,.2f}'.format(line.price_subtotal))
                for line in order.order_line.filtered(lambda l: not l.display_type and not l.is_downpayment))
            sheet.boq_html = ('<table class="table table-sm mb-0"><thead><tr><th>%s</th><th class="text-end">%s</th>'
                              '<th class="text-end">%s</th></tr></thead><tbody>%s</tbody></table>' % (
                                  e(_('Item')), e(_('Qty')), e(_('Amount')), rows)) if rows else False
            site_rows = ''.join(
                '<tr><td><b>%s</b><div class="text-muted small">%s</div></td><td class="text-end">%s</td>'
                '<td>%s</td><td>%s</td><td>%s</td></tr>' % (
                    e(site.name), e(site.address or ''), site.headcount or 0,
                    e(', '.join(site.meal_type_ids.mapped('name'))), e(site.drop_times or ''),
                    e(site.ecs_kitchen_id.display_name or '') if 'ecs_kitchen_id' in site._fields else '')
                for site in order.esg_cat_site_ids)
            sheet.sites_html = (
                '<table class="table table-sm mb-0"><thead><tr><th>%s</th><th class="text-end">%s</th><th>%s</th>'
                '<th>%s</th><th>%s</th></tr></thead><tbody>%s</tbody></table>' % (
                    e(_('Delivery point')), e(_('Heads')), e(_('Meals')), e(_('Drop times')), e(_('Kitchen')),
                    site_rows)) if site_rows else False
            groups = {}
            for line in order.esg_cat_offered_line_ids.filtered('dish_id'):
                course = (line.course_id.name or _('Other')) if order.esg_cat_mode == 'event' else \
                    _('Day %(d)s · %(m)s', d=line.day, m=line.meal)
                groups.setdefault(course, []).append(line.dish_id.name + (
                    ' (%s)' % line.custom_note if getattr(line, 'custom_note', False) else ''))
            sheet.menu_html = ''.join(
                '<div class="mb-2"><div class="fw-bold text-uppercase small">%s</div><div>%s</div></div>' % (
                    e(course), e(', '.join(dishes))) for course, dishes in groups.items()) or False

    @api.depends('kitchen_ids', 'prep_lead_days', 'procurement_lead_days', 'team_line_ids', 'service_date')
    def _compute_missing(self):
        for sheet in self:
            missing = []
            if not sheet.kitchen_ids:
                missing.append(_('kitchen'))
            if not sheet.prep_lead_days:
                missing.append(_('preparation lead time'))
            if not sheet.procurement_lead_days:
                missing.append(_('procurement lead time'))
            if not sheet.team_line_ids:
                missing.append(_('team'))
            sheet.missing = ', '.join(missing)
            today = fields.Date.context_today(sheet)
            sheet.late_warning = _(
                'Prepare-from date %(d)s has passed: only %(left)s day(s) remain before service, the lead times '
                'need %(need)s. Shorten the lead times (rush purchase) or agree a later date.',
                d=sheet.plan_from.strftime('%d %b'), left=max((sheet.service_date - today).days, 0),
                need=sheet.prep_lead_days + sheet.procurement_lead_days) \
                if sheet.plan_from and sheet.service_date and sheet.plan_from < today else False

    @api.model
    def _group_expand_state(self, states, domain):
        return ['new', 'planning', 'handed_over']

    # ------------------------------------------------------------------ actions
    def action_start(self):
        self.filtered(lambda s: s.state == 'new').write({'state': 'planning'})
        return True

    def action_hand_over(self):
        for sheet in self:
            if sheet.missing:
                raise UserError(_('Plan these before handing over to production: %s.', sheet.missing))
            sheet.write({'state': 'handed_over', 'handed_over_on': fields.Datetime.now(),
                         'handed_over_by': self.env.uid})
            sheet.activity_ids.action_done()
            sheet.order_id.message_post(body=_('Planning handed over to production by %(u)s: prepare %(p)s day(s) '
                                               'before service, suppliers need %(q)s day(s).',
                                               u=self.env.user.name, p=sheet.prep_lead_days,
                                               q=sheet.procurement_lead_days))
        return True

    def action_reopen(self):
        self.write({'state': 'planning'})
        return True

    def action_open_order(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'sale.order', 'res_id': self.order_id.id,
                'views': [(False, 'form')]}

    def action_open_planner(self):
        return {'type': 'ir.actions.client', 'tag': 'ecs_kitchen_planner', 'name': _('Kitchen Planner')}

    @api.model
    def _ecs_ensure_sheets(self, orders=None):
        """One sheet per confirmed catering order; the planner is asked to plan it."""
        if orders is None:
            orders = self.env['sale.order'].search([('state', '=', 'sale'), ('company_id.ecs_delivery_enabled', '=', True)])
        orders = orders.filtered(lambda o: o.ecs_delivery_active and o.state == 'sale')
        have = set(self.sudo().search([('order_id', 'in', orders.ids)]).mapped('order_id').ids)
        created = self.browse()
        for order in orders.filtered(lambda o: o.id not in have):
            sheet = self.sudo().create({
                'order_id': order.id,
                'equipment': order.esg_evt_equipment or False,
                'transport': order.esg_evt_transport or False,
                'planner_id': order.company_id.ecs_ops_manager_id.id or False,
            })
            sheet.activity_schedule('mail.mail_activity_data_todo',
                                    user_id=(sheet.planner_id or self.env.user).id,
                                    summary=_('Plan %s', order.name),
                                    note=_('Confirmed order: set the kitchen, team, preparation and procurement '
                                           'lead times, then hand it over to production.'))
            created |= sheet
        return created


class EcsOrderPlanningTeam(models.Model):
    _name = 'ecs.order.planning.team'
    _description = 'Order Planning Team'
    _order = 'sequence, id'

    planning_id = fields.Many2one('ecs.order.planning', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    role = fields.Char(required=True, help='e.g. Waiter, Live-station chef, Supervisor, Driver')
    qty = fields.Integer(string='Needed', default=1)
    employee_ids = fields.Many2many('hr.employee', string='Assigned')
    shift = fields.Char(string='Shift / Time', help='e.g. 15:00 – 23:30')
    gap = fields.Integer(compute='_compute_gap')

    @api.depends('qty', 'employee_ids')
    def _compute_gap(self):
        for line in self:
            line.gap = max(line.qty - len(line.employee_ids), 0)


class SaleOrderPlanning(models.Model):
    _inherit = 'sale.order'

    ecs_planning_id = fields.Many2one('ecs.order.planning', compute='_compute_ecs_planning',
                                      string='Order Planning')
    ecs_planning_state = fields.Selection(related='ecs_planning_id.state', string='Planning')

    def _compute_ecs_planning(self):
        sheets = self.env['ecs.order.planning'].search([('order_id', 'in', self.ids)])
        by_order = {s.order_id.id: s for s in sheets}
        for order in self:
            order.ecs_planning_id = by_order.get(order.id, False)

    def action_confirm(self):
        result = super().action_confirm()
        self.env['ecs.order.planning']._ecs_ensure_sheets(self)
        return result

    def action_ecs_open_planning(self):
        self.ensure_one()
        sheet = self.ecs_planning_id or self.env['ecs.order.planning']._ecs_ensure_sheets(self)
        return {'type': 'ir.actions.act_window', 'res_model': 'ecs.order.planning', 'res_id': sheet.id,
                'views': [(False, 'form')]}
