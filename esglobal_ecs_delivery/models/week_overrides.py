"""Week plans for the whole contract, each adjustable on its own.

* Approving the contract plan creates one week plan per week up to the contract end (with its daily lines),
  so the planner sees every sub-plan of the main plan. Each week asks to be prepared only when it comes close
  (lead times + a week): it shows up in the planner's "Weeks to Prepare" then.
* A week plan can be changed for that week only, without touching the contract plan:
  - Meals & times: per delivery point and meal - heads, delivery time, kitchen and service days of this week;
    saving applies them to the week's daily lines.
  - Team: who works this week (copied from the contract plan, editable).
  - Equipment: what goes out this week (copied from the contract plan, editable).
  - Fleet stays day by day (Days tab).
"""
from collections import Counter, defaultdict
from datetime import date, timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .common import local_today

WEEKDAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']
OPEN_STATES = ('forecast', 'confirmed')


class EcsWeekPlanPoint(models.Model):
    _name = 'ecs.week.plan.point'
    _description = 'Week Plan · Meal and Time per Point'
    _order = 'site_name, meal_sequence, id'

    week_plan_id = fields.Many2one('ecs.week.plan', required=True, ondelete='cascade', index=True)
    site_name = fields.Char(string='Point', required=True)
    meal = fields.Char(required=True)
    meal_label = fields.Char(string='Meal', readonly=True)
    meal_sequence = fields.Integer()
    heads = fields.Integer(string='Heads')
    contract_heads = fields.Integer(string='Contract', readonly=True)
    window = fields.Char(string='Time')
    kitchen_id = fields.Many2one('ecs.kitchen', string='Kitchen')
    mon = fields.Boolean(default=True)
    tue = fields.Boolean(default=True)
    wed = fields.Boolean(default=True)
    thu = fields.Boolean(default=True)
    fri = fields.Boolean(default=True)
    sat = fields.Boolean(default=True)
    sun = fields.Boolean(default=True)
    note = fields.Char()
    changed = fields.Boolean(compute='_compute_changed')

    @api.depends('heads', 'contract_heads', *WEEKDAYS)
    def _compute_changed(self):
        for point in self:
            point.changed = point.heads != point.contract_heads or not all(point[d] for d in WEEKDAYS)

    def write(self, vals):
        result = super().write(vals)
        if not self.env.context.get('ecs_point_load') and \
                set(vals) & ({'heads', 'window', 'kitchen_id'} | set(WEEKDAYS)):
            self._ecs_apply()
        return result

    def _ecs_mandates(self):
        self.ensure_one()
        plan = self.week_plan_id
        return self.env['ecs.mandate'].sudo().search([
            ('order_id', '=', plan.order_id.id), ('date', '>=', plan.week_start), ('date', '<=', plan.week_end),
            ('site_name', '=', self.site_name), ('meal', '=', self.meal), ('state', '!=', 'cancelled')])

    def _ecs_apply(self):
        """This week's daily lines follow the point: heads on the days served, 0 on the days off."""
        for point in self:
            changed = 0
            for m in point._ecs_mandates():
                if m.state not in OPEN_STATES:
                    continue
                served = point[WEEKDAYS[m.date.weekday()]]
                vals = {'qty': point.heads if served else 0}
                if point.window:
                    vals['window'] = point.window
                if point.kitchen_id:
                    vals['kitchen_id'] = point.kitchen_id.id
                vals = {k: v for k, v in vals.items() if (m[k].id if k == 'kitchen_id' else m[k]) != v}
                if vals:
                    m.write(vals)
                    changed += 1
            if changed:
                point.week_plan_id.message_post(body=_('%(p)s · %(m)s: %(h)s heads%(t)s for this week (%(n)s day(s) '
                                                       'updated).', p=point.site_name, m=point.meal_label,
                                                       h=point.heads, n=changed,
                                                       t=(' at %s' % point.window) if point.window else ''))


class EcsWeekPlanTeam(models.Model):
    _name = 'ecs.week.plan.team'
    _description = 'Week Plan · Team'
    _order = 'sequence, id'

    week_plan_id = fields.Many2one('ecs.week.plan', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    role = fields.Char(required=True)
    qty = fields.Integer(string='Needed', default=1)
    employee_ids = fields.Many2many('hr.employee', 'ecs_week_plan_team_employee_rel', 'line_id', 'employee_id',
                                    string='Assigned')
    shift = fields.Char(string='Shift / Time')
    note = fields.Char()


class EcsWeekPlanEquipment(models.Model):
    _name = 'ecs.week.plan.equipment'
    _description = 'Week Plan · Equipment'
    _order = 'sequence, id'

    week_plan_id = fields.Many2one('ecs.week.plan', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(string='Item', required=True)
    qty = fields.Integer(default=1)
    source = fields.Selection([('own', 'Own stock'), ('hire', 'Hire')], default='own', required=True)
    kitchen_id = fields.Many2one('ecs.kitchen', string='From Kitchen')
    note = fields.Char()


class EcsWeekPlanOverrides(models.Model):
    _inherit = 'ecs.week.plan'

    point_ids = fields.One2many('ecs.week.plan.point', 'week_plan_id', string='Meals & Times')
    team_line_ids = fields.One2many('ecs.week.plan.team', 'week_plan_id', string='Team of the Week')
    equipment_line_ids = fields.One2many('ecs.week.plan.equipment', 'week_plan_id', string='Equipment of the Week')
    changes_count = fields.Integer(compute='_compute_changes_count', string='Week Changes')
    is_coming = fields.Boolean(compute='_compute_is_coming', search='_search_is_coming',
                               string='Coming (to prepare now)')

    @api.depends('point_ids.changed')
    def _compute_changes_count(self):
        for plan in self:
            plan.changes_count = len(plan.point_ids.filtered('changed'))

    def _ecs_prepare_from(self):
        self.ensure_one()
        return self.week_start - timedelta(days=self.planning_id._ecs_lead() + 7) if self.week_start else False

    def _compute_is_coming(self):
        for plan in self:
            today = local_today(plan.company_id or self.env.company)
            plan.is_coming = bool(plan.week_start and plan.week_end >= today and plan._ecs_prepare_from() <= today)

    def _search_is_coming(self, operator, value):
        today = fields.Date.context_today(self)
        plans = self.search([('week_end', '>=', today), ('state', '!=', 'cancel')]).filtered(
            lambda p: p._ecs_prepare_from() <= today)
        if operator in ('in', 'not in'):
            values = list(value) if hasattr(value, '__iter__') and not isinstance(value, str) else [value]
            positive = (True in values) == (operator == 'in')
        else:
            positive = (operator == '=' and bool(value)) or (operator == '!=' and not value)
        return [('id', 'in' if positive else 'not in', plans.ids)]

    @api.model_create_multi
    def create(self, vals_list):
        plans = super().create(vals_list)
        plans._ecs_load_week()
        return plans

    def _ecs_prepare_todo(self):
        """Ask to prepare a week only when it comes close (lead times + a week)."""
        return super(EcsWeekPlanOverrides, self.filtered('is_coming'))._ecs_prepare_todo()

    def _ecs_load_week(self):
        """Copy the contract plan's points, team and equipment into the week (once)."""
        labels = {}
        for plan in self.filtered('planning_id'):
            sheet = plan.planning_id
            if not labels:
                labels = dict(self.env['ecs.mandate']._fields['meal']._description_selection(self.env))
            if not plan.point_ids:
                mandates = self.env['ecs.mandate'].sudo().search([
                    ('order_id', '=', plan.order_id.id), ('date', '>=', plan.week_start),
                    ('date', '<=', plan.week_end), ('state', '!=', 'cancelled')])
                groups = defaultdict(lambda: self.env['ecs.mandate'])
                for m in mandates:
                    groups[(m.site_name, m.meal)] |= m
                vals = []
                for (site, meal), ms in groups.items():
                    heads = Counter(ms.mapped('qty')).most_common(1)[0][0] if ms else 0
                    days = {WEEKDAYS[m.date.weekday()] for m in ms if m.qty}
                    first = ms[:1]
                    v = {'week_plan_id': plan.id, 'site_name': site, 'meal': meal, 'meal_label': labels.get(meal, meal),
                         'meal_sequence': first.meal_sequence, 'heads': heads,
                         'contract_heads': first.baseline_id.qty if first.baseline_id else heads,
                         'window': first.window or (first.baseline_id.window if first.baseline_id else False),
                         'kitchen_id': first.kitchen_id.id or False}
                    present = {WEEKDAYS[m.date.weekday()] for m in ms}
                    v.update({d: (d in days) if d in present else True for d in WEEKDAYS})
                    vals.append(v)
                self.env['ecs.week.plan.point'].with_context(ecs_point_load=True).create(vals)
            if not plan.team_line_ids and sheet.team_line_ids:
                self.env['ecs.week.plan.team'].create([{
                    'week_plan_id': plan.id, 'sequence': t.sequence, 'role': t.role, 'qty': t.qty,
                    'employee_ids': [fields.Command.set(t.employee_ids.ids)], 'shift': t.shift}
                    for t in sheet.team_line_ids])
            eq = sheet.equipment_line_ids if 'equipment_line_ids' in sheet._fields else []
            if not plan.equipment_line_ids and eq:
                self.env['ecs.week.plan.equipment'].create([{
                    'week_plan_id': plan.id, 'sequence': l.sequence, 'name': l.name, 'qty': l.qty,
                    'source': l.source, 'kitchen_id': l.kitchen_id.id or False} for l in eq])

    def action_reload_from_contract(self):
        for plan in self:
            plan.point_ids.unlink()
            plan.team_line_ids.unlink()
            plan.equipment_line_ids.unlink()
        self._ecs_load_week()
        return True

    @api.model
    def _ecs_load_all_weeks(self):
        plans = self.sudo().search([('state', '!=', 'cancel')])
        plans._ecs_link_mandates()
        plans._ecs_load_week()
        return True


class EcsOrderPlanningAllWeeks(models.Model):
    _inherit = 'ecs.order.planning'

    week_to_prepare = fields.Integer(compute='_compute_week_to_prepare')
    coming_weeks = fields.Char(compute='_compute_coming_weeks', string='Weeks to Prepare')
    has_coming_week = fields.Boolean(compute='_compute_coming_weeks', search='_search_has_coming_week')

    def _compute_coming_weeks(self):
        for sheet in self:
            weeks = sheet.week_plan_ids.filtered(lambda w: w.prep_state == 'to_prepare' and w.is_coming) \
                .sorted('week_start')
            sheet.has_coming_week = bool(weeks)
            sheet.coming_weeks = ' · '.join('%s–%s (by %s)' % (
                w.week_start.strftime('%d %b'), w.week_end.strftime('%d %b'),
                w.due_date.strftime('%d %b') if w.due_date else '') for w in weeks[:3]) + \
                (' +%s' % (len(weeks) - 3) if len(weeks) > 3 else '') if weeks else False

    def _search_has_coming_week(self, operator, value):
        weeks = self.env['ecs.week.plan'].search([('prep_state', '=', 'to_prepare'), ('is_coming', '=', True)])
        if operator in ('in', 'not in'):
            values = list(value) if hasattr(value, '__iter__') and not isinstance(value, str) else [value]
            positive = (True in values) == (operator == 'in')
        else:
            positive = (operator == '=' and bool(value)) or (operator == '!=' and not value)
        return [('id', 'in' if positive else 'not in', weeks.planning_id.ids)]

    @api.depends('week_plan_ids.prep_state')
    def _compute_week_to_prepare(self):
        for sheet in self:
            sheet.week_to_prepare = len(sheet.week_plan_ids.filtered(lambda w: w.prep_state == 'to_prepare'))

    def _ecs_contract_horizon(self):
        self.ensure_one()
        end = self._ecs_end()
        today = local_today(self.company_id)
        return min(end, today + timedelta(days=400)) if end and end != date.max else today + timedelta(days=180)

    def action_hand_over(self):
        """Approving opens a week plan for every week of the contract (with its daily lines)."""
        result = super().action_hand_over()
        for sheet in self.filtered(lambda s: s.kind == 'industrial'):
            horizon = sheet._ecs_contract_horizon()
            sheet.order_id.with_context(ecs_window_end=horizon)._ecs_generate_mandates()
            sheet.with_context(ecs_week_horizon=horizon)._ecs_open_week_plans()
            sheet.week_plan_ids._ecs_link_mandates()
            sheet.message_post(body=_('%s week plan(s) for the contract, up to %s. Each week asks to be prepared '
                                      'when it comes close.', len(sheet.week_plan_ids), horizon.strftime('%d %b %Y')))
        return result

    def action_view_week_plans(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Week Plans · %s', self.order_id.name),
                'res_model': 'ecs.week.plan', 'view_mode': 'kanban,list,form', 'domain': [('planning_id', '=', self.id)],
                'views': [(self.env.ref('esglobal_ecs_delivery.view_ecs_week_plan_kanban').id, 'kanban'),
                          (False, 'list'), (False, 'form')],
                'context': {'default_planning_id': self.id}}
