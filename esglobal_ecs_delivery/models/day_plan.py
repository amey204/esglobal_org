"""Day plans: the child of a week plan (contract plan > week plans > day plans), industrial contracts.

A day plan holds everything that can change for one day without touching the week or the contract:
the menu of the day, heads per point and meal (and times), the occasion (Ramadan, Eid, a holiday ...),
the team and cooks of the day, hired third-party resources, and the fleet (trips).
"""
from collections import defaultdict

from markupsafe import escape as e

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .common import local_today

OCCASIONS = [('ramadan', 'Ramadan'), ('eid', 'Eid'), ('national', 'National holiday'),
             ('client_event', 'Client event'), ('other', 'Other')]


class EcsMandateDay(models.Model):
    _inherit = 'ecs.mandate'

    day_plan_id = fields.Many2one('ecs.week.plan.day', string='Day Plan', index=True, ondelete='set null')


class EcsTripDay(models.Model):
    _inherit = 'ecs.trip'

    day_plan_ids = fields.Many2many('ecs.week.plan.day', 'ecs_week_plan_day_trip_rel', 'trip_id', 'day_id',
                                    string='Day Plan', readonly=True)


class EcsHireDay(models.Model):
    _inherit = 'ecs.hire'

    day_plan_id = fields.Many2one('ecs.week.plan.day', string='Day Plan', index=True, ondelete='set null')


class EcsDayPlanTeam(models.Model):
    _name = 'ecs.week.plan.day.team'
    _description = 'Day Plan · Team and Cooks'
    _order = 'sequence, id'

    day_id = fields.Many2one('ecs.week.plan.day', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    role = fields.Char(required=True)
    employee_ids = fields.Many2many('hr.employee', 'ecs_day_plan_team_employee_rel', 'line_id', 'employee_id',
                                    string='Assigned')
    shift = fields.Char(string='Shift / Time')
    note = fields.Char(help='e.g. replaces Ravi (leave)')


class EcsWeekPlanDayPlan(models.Model):
    _inherit = 'ecs.week.plan.day'

    partner_id = fields.Many2one(related='order_id.partner_id', string='Client')
    week_start = fields.Date(related='week_plan_id.week_start', store=True, string='Week of')
    cycle_week = fields.Integer(compute='_compute_menu_day', string='Menu Week')
    menu_html = fields.Html(compute='_compute_menu_day', sanitize=False, string='Menu of the Day')
    occasion = fields.Selection(OCCASIONS, string='Occasion',
                                help='Ramadan, Eid, a holiday or a client event: times, menu or heads may differ.')
    occasion_note = fields.Char(string='What changes', help='e.g. Iftar at 18:15, Suhoor 03:30, no lunch')
    mandate_ids = fields.One2many('ecs.mandate', 'day_plan_id', string='Heads and Times')
    team_line_ids = fields.One2many('ecs.week.plan.day.team', 'day_id', string='Team and Cooks')
    hire_ids = fields.One2many('ecs.hire', 'day_plan_id', string='Hired Resources')
    note = fields.Text(string='Notes for the Day')
    delivery_note_ids = fields.Many2many('ecs.delivery.note', compute='_compute_delivery_notes',
                                         string='Delivery Notes')
    delivery_state = fields.Char(compute='_compute_delivery_notes', string='Delivery')

    def _compute_delivery_notes(self):
        for day in self:
            notes = day.mandate_ids.mapped('delivery_note_id')
            day.delivery_note_ids = notes
            if not notes:
                day.delivery_state = _('cooking not done yet')
                continue
            signed = len(notes.filtered(lambda n: n.state == 'signed'))
            ready = len(notes.filtered('ecs_food_ready'))
            day.delivery_state = _('%(n)s note(s) · %(r)s food ready · %(s)s signed', n=len(notes), r=ready, s=signed)

    def action_delivery_notes(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Delivery Notes · %s', self.weekday),
                'res_model': 'ecs.delivery.note', 'view_mode': 'list,form',
                'domain': [('id', 'in', self.delivery_note_ids.ids)]}

    day_state = fields.Selection([('open', 'To plan'), ('ready', 'Ready'), ('done', 'Done')], default='open',
                                 string='Day Status', tracking=True)

    def _compute_menu_day(self):
        Plan = self.env['ecs.production.plan']
        for day in self:
            day.cycle_week = day.order_id._ecs_cycle_week(day.date) if day.order_id and day.date else 0
            mandates = day._ecs_mandates() if day.order_id else self.env['ecs.mandate']
            if not mandates:
                day.menu_html = '<div class="text-muted">%s</div>' % e(_('No meals on this day.'))
                continue
            labels = dict(mandates._fields['meal']._description_selection(self.env))
            rows = []
            for meal in sorted(set(mandates.mapped('meal')),
                               key=lambda m: mandates.filtered(lambda x: x.meal == m)[:1].meal_sequence):
                sample = mandates.filtered(lambda x: x.meal == meal)[:1]
                lines = Plan._ecs_menu_lines(day.order_id, sample)
                names = []
                for l in lines:
                    product = l.dish_id.ecs_product_id
                    bom = self.env['mrp.bom']._bom_find(product, company_id=day.company_id.id,
                                                        bom_type='normal').get(product) if product else False
                    names.append('%s%s' % (e(l.dish_id.name or l.dish), (
                        ' <a href="/odoo/mrp.bom/%s" title="Open the recipe (BOM)" '
                        'class="text-muted text-decoration-none">&#8599;</a>' % bom.id) if bom else ''))
                dishes = ', '.join(names) or e(_('no menu'))
                heads = sum(mandates.filtered(lambda x: x.meal == meal).mapped('qty'))
                rows.append('<tr><th class="text-nowrap pe-3">%s</th><td>%s</td><td class="text-end text-nowrap">%s %s</td></tr>' % (
                    e(labels.get(meal, meal)), dishes, heads, e(_('heads'))))
            day.menu_html = '<table class="table table-sm mb-0"><tbody>%s</tbody></table>' % ''.join(rows)

    # ------------------------------------------------------------------ set-up
    def _ecs_load_day(self):
        Mandate = self.env['ecs.mandate'].sudo()
        for day in self:
            Mandate.search([('order_id', '=', day.order_id.id), ('date', '=', day.date),
                            ('day_plan_id', '=', False)]).write({'day_plan_id': day.id})
            plan = day.week_plan_id
            if not day.team_line_ids and 'team_line_ids' in plan._fields and plan.team_line_ids:
                self.env['ecs.week.plan.day.team'].create([{
                    'day_id': day.id, 'sequence': t.sequence, 'role': t.role, 'shift': t.shift,
                    'employee_ids': [fields.Command.set(t.employee_ids.ids)]} for t in plan.team_line_ids])

    @api.model_create_multi
    def create(self, vals_list):
        days = super().create(vals_list)
        days._ecs_load_day()
        return days

    @api.model
    def _ecs_load_all_days(self):
        self.sudo().search([])._ecs_load_day()
        return True

    # ------------------------------------------------------------------ actions
    def action_open_day(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form',
                'target': 'new', 'name': self.name}

    def action_add_hire(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'ecs.hire', 'view_mode': 'form', 'target': 'new',
                'name': _('Hire for %s', self.weekday),
                'context': {'default_day_plan_id': self.id, 'default_order_id': self.order_id.id,
                            'default_company_id': self.company_id.id, 'default_date_from': str(self.date),
                            'default_date_to': str(self.date), 'default_unit': 'day'}}

    def action_mark_ready(self):
        self.write({'day_state': 'ready'})
        return True

    def action_reload_team(self):
        for day in self:
            day.team_line_ids.unlink()
        self._ecs_load_day()
        return True


class EcsOrderPlanningDays(models.Model):
    _inherit = 'ecs.order.planning'

    day_plan_count = fields.Integer(compute='_compute_day_plan_count')

    def _compute_day_plan_count(self):
        Day = self.env['ecs.week.plan.day']
        for sheet in self:
            sheet.day_plan_count = Day.search_count([('planning_id', '=', sheet.id)]) if sheet.id else 0

    def action_view_day_plans(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Day Plans · %s', self.order_id.name),
                'res_model': 'ecs.week.plan.day', 'view_mode': 'kanban,list,form',
                'domain': [('planning_id', '=', self.id)],
                'views': [(self.env.ref('esglobal_ecs_delivery.view_ecs_week_plan_day_kanban').id, 'kanban'),
                          (self.env.ref('esglobal_ecs_delivery.view_ecs_week_plan_day_list_all').id, 'list'),
                          (self.env.ref('esglobal_ecs_delivery.view_ecs_week_plan_day_form').id, 'form')],
                'context': {'search_default_upcoming': 1}}


class EcsWeekPlanDays(models.Model):
    _inherit = 'ecs.week.plan'

    def _ecs_link_mandates(self):
        result = super()._ecs_link_mandates()
        self.day_ids._ecs_load_day()
        return result
