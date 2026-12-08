"""Industrial contracts: the week plan as the planner's workspace (sub-plan of the contract plan).

Contract plan (parent) -> one week plan per week (created automatically, with a "Prepare week" to-do):
  1. Procurement  what this week needs, raise a purchase request, progress to received
  2. Team         who works this week, clashes and leave
  3. Equipment    what goes out, what is short
  4. Delivery points and heads
  5. Days         one row per day: confirm tomorrow's numbers -> kitchen production plan (MOs with the
                  allowance for wastage) -> fleet (trips from the delivery points). The day before, to-dos
                  ask the kitchen to confirm numbers and production and transport to plan the fleet.
"""
from collections import defaultdict
from datetime import datetime, time, timedelta

from markupsafe import escape as e

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .common import local_today


def _chip(text, tone):
    colors = {'ok': ('#e7f3ec', '#1e6b43'), 'warn': ('#fdf1dc', '#8a5a00'), 'bad': ('#fbe6e3', '#a3412f'),
              'idle': ('#eef0f2', '#55606b'), 'info': ('#e6eef8', '#2c5a8c')}
    bg, fg = colors.get(tone, colors['idle'])
    return '<span style="background:%s;color:%s;border-radius:999px;padding:2px 10px;font-size:12px;' \
           'font-weight:600;white-space:nowrap">%s</span>' % (bg, fg, e(text))


class EcsWeekPlanWorkspace(models.Model):
    _inherit = 'ecs.week.plan'

    prep_state = fields.Selection([('to_prepare', 'To Prepare'), ('prepared', 'Prepared')], default='to_prepare',
                                  required=True, tracking=True, string='Preparation')
    prepared_by = fields.Many2one('res.users', readonly=True, copy=False)
    day_ids = fields.One2many('ecs.week.plan.day', 'week_plan_id', string='Days')
    checklist_html = fields.Html(compute='_compute_workspace', sanitize=False)
    procurement_html = fields.Html(compute='_compute_workspace', sanitize=False)
    equipment_html = fields.Html(compute='_compute_workspace', sanitize=False)
    proc_to_buy = fields.Integer(compute='_compute_workspace', string='Items to buy')

    @api.model_create_multi
    def create(self, vals_list):
        plans = super().create(vals_list)
        plans._ecs_ensure_days()
        plans._ecs_prepare_todo()
        return plans

    # ------------------------------------------------------------------ set-up
    def _ecs_ensure_days(self):
        Day = self.env['ecs.week.plan.day'].sudo()
        for plan in self.filtered('week_start'):
            have = set(plan.day_ids.mapped('date'))
            sheet = plan.planning_id
            end = sheet._ecs_end() if sheet else plan.week_end
            start = sheet.service_date or plan.week_start
            Day.create([{'week_plan_id': plan.id, 'date': d}
                        for d in (plan.week_start + timedelta(days=i) for i in range(7))
                        if d not in have and start <= d <= end])

    @api.model
    def _ecs_ensure_all_days(self):
        plans = self.sudo().search([('state', '!=', 'cancel')])
        plans._ecs_ensure_days()
        plans.filtered(lambda p: p.week_end and p.week_end >= local_today(p.company_id))._ecs_prepare_todo()
        self.env['ecs.week.plan.day'].sudo()._cron_ecs_day_todos()
        return True

    def _ecs_prepare_todo(self):
        for plan in self.filtered(lambda p: p.prep_state == 'to_prepare'):
            user = plan.planning_id.planner_id or plan.company_id.ecs_ops_manager_id or self.env.user
            summary = _('Prepare %s', plan.name)
            if plan.activity_ids.filtered(lambda a: a.summary == summary):
                continue
            plan.activity_schedule(
                'mail.mail_activity_data_todo', date_deadline=plan.due_date or fields.Date.context_today(plan),
                user_id=user.id, summary=summary,
                note=_('Check procurement, team, equipment and delivery points for the week, then mark it '
                       'Prepared. Numbers, production and fleet follow day by day.'))

    # ------------------------------------------------------------------ figures
    def _ecs_forecast_lines(self):
        self.ensure_one()
        return self.env['ecs.procurement.forecast.line'].sudo().search([
            ('order_id', '=', self.order_id.id), ('date', '>=', self.week_start), ('date', '<=', self.week_end)])

    @api.depends('week_start', 'planning_id', 'day_ids.trip_count', 'day_ids.numbers_state')
    def _compute_workspace(self):
        stage_tone = {'plan': 'warn', 'requested': 'info', 'pr': 'info', 'rfq': 'info', 'po': 'info',
                      'grn': 'ok', 'received': 'ok', 'cancel': 'idle'}
        for plan in self:
            plan.checklist_html = plan.procurement_html = plan.equipment_html = False
            plan.proc_to_buy = 0
            if not plan.planning_id or not plan.week_start:
                continue
            sheet = plan.planning_id
            symbol = plan.company_id.currency_id.symbol or ''
            # procurement
            flines = plan._ecs_forecast_lines()
            labels = dict(flines._fields['stage']._description_selection(self.env)) if 'stage' in flines._fields else {}
            items = defaultdict(lambda: {'qty': 0.0, 'amount': 0.0, 'stages': set(), 'vendor': '', 'uom': '',
                                         'kitchens': set(), 'first': None})
            for line in flines:
                it = items[line.product_id]
                it['qty'] += line.to_buy
                it['amount'] += line.amount
                it['stages'].add(line.stage or 'plan')
                it['vendor'] = it['vendor'] or line.vendor_id.name or ''
                it['uom'] = line.product_id.uom_id.name or ''
                it['kitchens'].add(line.kitchen_id.code or line.kitchen_id.name or '')
                it['first'] = min(filter(None, [it['first'], line.order_by]), default=None)
            open_items = [p for p, it in items.items() if it['stages'] & {'plan'} and it['qty'] > 0]
            in_purchase = [p for p, it in items.items() if not it['stages'] & {'plan'} and
                           it['stages'] - {'grn', 'received'}]
            received = [p for p, it in items.items() if it['stages'] <= {'grn', 'received'}]
            plan.proc_to_buy = len(open_items)
            rows = []
            for product, it in sorted(items.items(), key=lambda kv: (kv[1]['first'] or plan.week_start,
                                                                     kv[0].display_name)):
                stage = 'plan' if 'plan' in it['stages'] else sorted(it['stages'])[0]
                rows.append('<tr><td>%s</td><td class="text-end">%s %s</td><td>%s</td><td>%s</td><td>%s</td>'
                            '<td class="text-end">%s %s</td><td>%s</td></tr>' % (
                                e(product.display_name), '{:,.1f}'.format(it['qty']), e(it['uom']),
                                e(', '.join(sorted(filter(None, it['kitchens'])))), e(it['vendor'] or '—'),
                                e(it['first'].strftime('%a %d %b') if it['first'] else ''),
                                e(symbol), '{:,.0f}'.format(it['amount']),
                                _chip(labels.get(stage, stage), stage_tone.get(stage, 'idle'))))
            plan.procurement_html = (
                '<div class="table-responsive"><table class="table table-sm align-middle o_ecs_ws_table">'
                '<thead><tr><th>Item</th><th class="text-end">To buy</th><th>Kitchen</th><th>Vendor</th>'
                '<th>Order by</th><th class="text-end">Value</th><th>Status</th></tr></thead><tbody>%s</tbody>'
                '</table></div>' % ''.join(rows)) if rows else \
                '<div class="text-muted">%s</div>' % e(_('Nothing in the procurement forecast for this week yet: it '
                                                          'looks %s days ahead (window + lead times).') % (
                    (plan.company_id.ecs_proc_forecast_days or 5) + sheet._ecs_lead()))
            # equipment
            eq = sheet.equipment_line_ids if 'equipment_line_ids' in sheet._fields else []
            eq_rows = ''.join('<tr><td>%s</td><td class="text-end">%s</td><td>%s</td><td>%s</td><td>%s</td></tr>' % (
                e(l.name), l.qty, e(dict(l._fields['source']._description_selection(self.env)).get(l.source, '')),
                e(l.kitchen_id.display_name or ''),
                _chip(_('%s short', l.short), 'bad') if l.short else _chip(_('available'), 'ok')) for l in eq)
            short = sum(getattr(l, 'short', 0) or 0 for l in eq) if eq else 0
            plan.equipment_html = ('<table class="table table-sm align-middle o_ecs_ws_table"><thead><tr><th>Item</th>'
                                   '<th class="text-end">Qty</th><th>Source</th><th>From</th><th></th></tr></thead>'
                                   '<tbody>%s</tbody></table>' % eq_rows) if eq_rows else \
                '<div class="text-muted">%s</div>' % e(_('No equipment on the contract plan (site kitchens use '
                                                          'their own). Add it on the contract plan if needed.'))
            # team
            conflicts = sheet._ecs_team_conflicts(plan.week_start, plan.week_end)
            need, have = sheet.team_needed, sheet.team_assigned
            if 'team_line_ids' in plan._fields and plan.team_line_ids:
                need = sum(plan.team_line_ids.mapped('qty'))
                have = len(plan.team_line_ids.employee_ids)
            if 'equipment_line_ids' in plan._fields and plan.equipment_line_ids:
                eq = plan.equipment_line_ids
            # days
            days = plan.day_ids
            fleet_days = len(days.filtered('trip_count'))
            confirmed_days = len(days.filtered(lambda d: d.numbers_state == 'confirmed'))
            produced_days = len(days.filtered('production_ready'))
            steps = [
                ('fa-shopping-cart', _('Procurement'),
                 _('%(o)s to buy · %(p)s in purchase · %(r)s received', o=len(open_items), p=len(in_purchase),
                   r=len(received)) if items else _('nothing in the forecast yet'),
                 'ok' if items and not open_items else ('warn' if open_items else 'idle'),
                 _('done') if items and not open_items else (_('to buy') if open_items else _('waiting'))),
                ('fa-users', _('Team'),
                 _('%(h)s of %(n)s people assigned', h=have, n=need) + (
                     ' · ' + _('%s clash(es)', len(conflicts)) if conflicts else ''),
                 'bad' if conflicts else ('ok' if need and have >= need else 'warn'),
                 _('clash') if conflicts else (_('ready') if need and have >= need else _('assign'))),
                ('fa-cubes', _('Equipment'),
                 _('%s item(s) short', short) if short else (_('%s line(s) planned', len(eq)) if eq else
                                                              _('none needed')),
                 'bad' if short else 'ok', _('short') if short else _('ready')),
                ('fa-map-marker', _('Delivery points'),
                 _('%(p)s point(s) · %(m)s meals this week', p=len(set(plan.mandate_ids.mapped('site_name'))),
                   m='{:,}'.format(plan.meals)),
                 'ok' if plan.meals else 'warn', _('ready') if plan.meals else _('no lines')),
                ('fa-calendar-check-o', _('Day by day'),
                 _('numbers %(c)s/%(d)s · production %(p)s/%(d)s · fleet %(f)s/%(d)s', c=confirmed_days,
                   p=produced_days, f=fleet_days, d=len(days)),
                 'ok' if days and fleet_days == len(days) and produced_days == len(days) else 'info',
                 _('runs daily')),
            ]
            plan.checklist_html = '<div class="o_ecs_ws_steps">%s</div>' % ''.join(
                '<div class="o_ecs_ws_step"><div class="o_ecs_ws_num">%s</div><i class="fa %s o_ecs_ws_icon"/>'
                '<div class="o_ecs_ws_body"><div class="o_ecs_ws_title">%s</div><div class="o_ecs_ws_text">%s</div>'
                '</div><div>%s</div></div>' % (i, icon, e(title), e(text), _chip(badge, tone))
                for i, (icon, title, text, tone, badge) in enumerate(steps, 1))

    # ------------------------------------------------------------------ actions
    def action_raise_purchase_request(self):
        self.ensure_one()
        lines = self._ecs_forecast_lines().filtered(lambda l: (l.stage or 'plan') == 'plan' and l.to_buy > 0)
        if not lines:
            raise UserError(_('Nothing left to buy for this week.'))
        not_ready = lines.filtered(lambda l: not l.ready)
        if not_ready:
            raise UserError(_('The menu weeks of this contract are not all planned yet: plan them first.'))
        return lines.action_create_purchase_request()

    def action_open_procurement(self):
        return self.env['ir.actions.actions']._for_xml_id('esglobal_ecs_delivery.action_ecs_procurement_board')

    def action_open_contract_plan(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'ecs.order.planning', 'res_id': self.planning_id.id,
                'view_mode': 'form', 'name': self.planning_id.name}

    def action_mark_prepared(self):
        for plan in self:
            plan.write({'prep_state': 'prepared', 'prepared_by': self.env.uid})
            plan.activity_ids.filtered(lambda a: (a.summary or '').startswith(_('Prepare'))).action_feedback(
                feedback=_('Week prepared'))
            plan.message_post(body=_('Week prepared: procurement, team, equipment and points checked.'))
        return True

    def action_reopen_preparation(self):
        self.write({'prep_state': 'to_prepare'})
        self._ecs_prepare_todo()
        return True


class EcsWeekPlanDay(models.Model):
    _name = 'ecs.week.plan.day'
    _description = 'Week Plan Day'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'date'

    week_plan_id = fields.Many2one('ecs.week.plan', required=True, ondelete='cascade', index=True)
    order_id = fields.Many2one(related='week_plan_id.order_id', store=True)
    planning_id = fields.Many2one(related='week_plan_id.planning_id', store=True)
    company_id = fields.Many2one(related='week_plan_id.company_id', store=True)
    date = fields.Date(required=True, index=True)
    name = fields.Char(compute='_compute_name')
    weekday = fields.Char(compute='_compute_name', string='Day')
    meals = fields.Integer(compute='_compute_status', string='Meals')
    numbers_state = fields.Selection([('forecast', 'To confirm'), ('confirmed', 'Confirmed'), ('none', 'No lines')],
                                     compute='_compute_status', string='Numbers')
    changed = fields.Integer(compute='_compute_status', string='Changed')
    production_plan_ids = fields.Many2many('ecs.production.plan', compute='_compute_status',
                                           string='Production Plans')
    production_state = fields.Char(compute='_compute_status', string='Kitchen')
    production_ready = fields.Boolean(compute='_compute_status')
    mo_count = fields.Integer(compute='_compute_status', string='MOs')
    trip_ids = fields.Many2many('ecs.trip', 'ecs_week_plan_day_trip_rel', 'day_id', 'trip_id', string='Trips')
    trip_count = fields.Integer(compute='_compute_trip_count', store=True, string='Trips')
    fleet_state = fields.Char(compute='_compute_status', string='Fleet')
    is_tomorrow = fields.Boolean(compute='_compute_name')

    _day_unique = models.Constraint('UNIQUE(week_plan_id, date)', 'One row per day.')

    @api.depends('date', 'order_id')
    def _compute_name(self):
        for day in self:
            today = local_today(day.company_id or self.env.company)
            day.weekday = day.date.strftime('%a %d %b') if day.date else ''
            day.name = '%s · %s' % (day.order_id.name or '', day.weekday)
            day.is_tomorrow = day.date == today + timedelta(days=1)

    @api.depends('trip_ids')
    def _compute_trip_count(self):
        for day in self:
            day.trip_count = len(day.trip_ids)

    def _ecs_mandates(self):
        self.ensure_one()
        return self.env['ecs.mandate'].sudo().search([('order_id', '=', self.order_id.id), ('date', '=', self.date),
                                                      ('state', '!=', 'cancelled')])

    def _compute_status(self):
        Plan = self.env['ecs.production.plan'].sudo()
        for day in self:
            mandates = day._ecs_mandates()
            day.meals = sum(mandates.mapped('qty'))
            day.changed = len(mandates.filtered('is_changed')) if 'is_changed' in mandates._fields else 0
            if not mandates:
                day.numbers_state = 'none'
            elif mandates.filtered(lambda m: m.state == 'forecast'):
                day.numbers_state = 'forecast'
            else:
                day.numbers_state = 'confirmed'
            kitchens = mandates.mapped('kitchen_id')
            plans = Plan.search([('company_id', '=', day.company_id.id), ('date', '=', day.date),
                                 ('kitchen_id', 'in', kitchens.ids), ('state', '!=', 'cancel')]) if kitchens else Plan
            day.production_plan_ids = plans
            day.mo_count = len(plans.mapped('production_ids'))
            if not plans:
                day.production_state = _('not planned')
                day.production_ready = False
            else:
                states = set(plans.mapped('state'))
                day.production_ready = len(plans) >= len(kitchens) and states <= {'released', 'done'}
                day.production_state = _('%(n)s/%(k)s kitchen(s) · %(s)s · %(m)s MO', n=len(plans), k=len(kitchens),
                                         s=', '.join(sorted(dict(Plan._fields['state']._description_selection(
                                             self.env)).get(s, s) for s in states)), m=day.mo_count)
            day.fleet_state = _('%s trip(s)', len(day.trip_ids)) if day.trip_ids else _('no trip yet')

    # ------------------------------------------------------------------ day actions
    def action_numbers(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Numbers · %s', self.weekday), 'res_model': 'ecs.mandate',
                'view_mode': 'list,form', 'domain': [('order_id', '=', self.order_id.id), ('date', '=', self.date)],
                'context': {'create': False}}

    def action_confirm_numbers(self):
        for day in self:
            day._ecs_mandates().action_confirm_mandate()
            day.activity_ids.filtered(lambda a: (a.summary or '').startswith(_('Confirm'))).action_feedback(
                feedback=_('Numbers confirmed'))
            day.message_post(body=_('Numbers confirmed: %s meals.', day.meals))
        return True

    def action_kitchen_plan(self):
        """The day's production plan per kitchen (created and computed if missing): MOs follow from it."""
        self.ensure_one()
        Plan = self.env['ecs.production.plan'].sudo()
        mandates = self._ecs_mandates()
        if not mandates:
            raise UserError(_('No daily lines on %s.', self.weekday))
        plans = Plan
        for kitchen in mandates.mapped('kitchen_id'):
            plan = Plan.search([('company_id', '=', self.company_id.id), ('kitchen_id', '=', kitchen.id),
                                ('date', '=', self.date), ('state', '!=', 'cancel')], limit=1)
            if not plan:
                plan = Plan.with_company(self.company_id).create({'company_id': self.company_id.id,
                                                                  'kitchen_id': kitchen.id, 'date': self.date})
                plan.action_compute()
            plans |= plan
        action = {'type': 'ir.actions.act_window', 'name': _('Production · %s', self.weekday),
                  'res_model': 'ecs.production.plan'}
        if len(plans) == 1:
            return dict(action, view_mode='form', res_id=plans.id)
        return dict(action, view_mode='list,form', domain=[('id', 'in', plans.ids)])

    def action_fleet(self):
        """Trips of the day: one delivery run per kitchen, a stop per delivery point (vehicle and driver to set)."""
        self.ensure_one()
        if not self.trip_ids:
            mandates = self._ecs_mandates().filtered(lambda m: m.qty > 0)
            if not mandates:
                raise UserError(_('No daily lines on %s.', self.weekday))
            Trip = self.env['ecs.trip'].sudo()
            meals = dict(mandates._fields['meal']._description_selection(self.env))
            trips = Trip
            by_kitchen = defaultdict(lambda: self.env['ecs.mandate'])
            for m in mandates:
                by_kitchen[m.kitchen_id] |= m
            for kitchen, lines in by_kitchen.items():
                for meal in sorted(set(lines.mapped('meal')),
                                   key=lambda x: lines.filtered(lambda l: l.meal == x)[:1].meal_sequence):
                    mlines = lines.filtered(lambda l: l.meal == meal)
                    stops = []
                    for site in sorted(set(mlines.mapped('site_name'))):
                        site_lines = mlines.filtered(lambda l: l.site_name == site)
                        heads = sum(site_lines.mapped('qty'))
                        stop = {'name': site, 'partner_id': self.order_id.partner_shipping_id.id,
                                'kind': 'drop', 'qty_note': _('%s heads', heads)}
                        notes = site_lines.mapped('delivery_note_id') if 'delivery_note_id' in site_lines._fields else False
                        if notes and 'delivery_note_ids' in self.env['ecs.trip.stop']._fields:
                            stop['delivery_note_ids'] = [(6, 0, notes.ids)]
                        stops.append((0, 0, stop))
                    trips |= Trip.create({
                        'company_id': self.company_id.id, 'date': self.date, 'trip_type': 'food_delivery',
                        'meal': '%s · %s' % (self.order_id.name, meals.get(meal, meal)),
                        'start_name': kitchen.display_name or '', 'stop_ids': stops})
            self.trip_ids = trips
            self.activity_ids.filtered(lambda a: (a.summary or '').startswith(_('Plan fleet'))).action_feedback(
                feedback=_('%s trip(s) created', len(trips)))
            self.message_post(body=_('%s trip(s) created: set vehicle, driver and departure.', len(trips)))
        if self.env.context.get('ecs_stay'):
            return True
        return {'type': 'ir.actions.act_window', 'name': _('Fleet · %s', self.weekday), 'res_model': 'ecs.trip',
                'view_mode': 'list,form', 'domain': [('id', 'in', self.trip_ids.ids)], 'target': 'new',
                'context': {'default_date': str(self.date), 'default_company_id': self.company_id.id}}

    def action_fleet_relink(self):
        """Put the day's delivery notes on the trips' stops (after the kitchen created them)."""
        for day in self:
            for trip in day.trip_ids:
                for stop in trip.stop_ids:
                    lines = day._ecs_mandates().filtered(lambda m: m.site_name == stop.name and m.qty > 0 and (
                        not trip.meal or dict(m._fields['meal']._description_selection(self.env)).get(m.meal, m.meal)
                        in (trip.meal or '')))
                    notes = lines.mapped('delivery_note_id')
                    if notes and 'delivery_note_ids' in stop._fields:
                        stop.delivery_note_ids = [(6, 0, notes.ids)]
        return True

    # ------------------------------------------------------------------ day-before to-dos
    @api.model
    def _cron_ecs_day_todos(self):
        """Tomorrow: confirm numbers and production (kitchen) and plan the fleet (transport)."""
        for company in self.env['res.company'].sudo().search([]):
            tomorrow = local_today(company) + timedelta(days=1)
            days = self.sudo().search([('company_id', '=', company.id), ('date', '=', tomorrow),
                                       ('week_plan_id.state', '=', 'confirmed')])
            for day in days:
                kitchen_user = day._ecs_mandates().mapped('kitchen_id.manager_id')[:1] or \
                    company.ecs_ops_manager_id or day.planning_id.planner_id or self.env.ref('base.user_admin')
                fleet_user = company.ecs_ops_manager_id or day.planning_id.planner_id or self.env.ref('base.user_admin')
                todos = [
                    (_('Confirm numbers and production for %s', day.weekday), kitchen_user,
                     _('Confirm tomorrow\'s heads per point and meal, then release the production plan so the '
                       'kitchen screen shows the MOs (the plan adds the wastage allowance).'),
                     day.numbers_state == 'confirmed' and day.production_ready),
                    (_('Plan fleet for %s', day.weekday), fleet_user,
                     _('Create the trips from the delivery points and set vehicle, driver and departure.'),
                     bool(day.trip_ids)),
                ]
                for summary, user, note, done in todos:
                    if done or day.activity_ids.filtered(lambda a, s=summary: a.summary == s):
                        continue
                    day.activity_schedule('mail.mail_activity_data_todo', date_deadline=local_today(company),
                                          user_id=user.id, summary=summary, note=note)
        return True


class EcsWeekPlanDayCron(models.Model):
    _inherit = 'ecs.order.planning'

    @api.model
    def _cron_ecs_week_plans(self):
        result = super()._cron_ecs_week_plans()
        self.env['ecs.week.plan']._ecs_ensure_all_days()
        return result
