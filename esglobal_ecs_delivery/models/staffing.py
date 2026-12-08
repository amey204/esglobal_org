"""Kitchen team on the production plan: who is needed, who is rostered, who is actually available."""
import math
from datetime import datetime, time

import pytz

from odoo import _, api, fields, models

from .common import company_tz

KITCHEN_ROLES = [
    ('head_chef', 'Head chef'),
    ('chef', 'Chef / cook'),
    ('helper', 'Kitchen helper'),
    ('packer', 'Packing & dispatch'),
    ('driver', 'Driver'),
    ('supervisor', 'Site supervisor'),
]
SHIFTS = [('early', 'Early (breakfast)'), ('day', 'Day (lunch)'), ('evening', 'Evening (dinner)'), ('full', 'Full day')]


class HrEmployeeKitchen(models.Model):
    _inherit = 'hr.employee'

    ecs_kitchen_role = fields.Selection(KITCHEN_ROLES, string='Kitchen Role',
                                        help='Role on the daily production plan of the catering company.')


class ResCompanyStaffing(models.Model):
    _inherit = 'res.company'

    ecs_meals_per_cook = fields.Integer(string='Meals per Cook', default=150)
    ecs_meals_per_helper = fields.Integer(string='Meals per Helper', default=200)
    ecs_meals_per_packer = fields.Integer(string='Meals per Packer', default=400)
    ecs_head_chefs = fields.Integer(string='Head Chefs per Day', default=1)


class EcsProductionStaff(models.Model):
    _name = 'ecs.production.staff'
    _description = 'Production Plan Staff'
    _order = 'role_sequence, employee_id'

    plan_id = fields.Many2one('ecs.production.plan', required=True, ondelete='cascade', index=True)
    date = fields.Date(related='plan_id.date', store=True)
    employee_id = fields.Many2one('hr.employee', required=True,
                                  domain="[('company_id', 'in', (False, parent.company_id))]")
    role = fields.Selection(KITCHEN_ROLES, required=True, default='chef')
    role_sequence = fields.Integer(compute='_compute_role_sequence', store=True)
    shift = fields.Selection(SHIFTS, default='full', required=True)
    availability = fields.Selection(
        [('available', 'Available'), ('off', 'Not scheduled'), ('leave', 'On leave'), ('absent', 'Marked absent')],
        compute='_compute_availability', store=True, readonly=False, string='Status',
        help='From the employee\'s working schedule and time off. You can mark someone absent.')
    absence_note = fields.Char(string='Note')

    @api.depends('role')
    def _compute_role_sequence(self):
        order = {code: index for index, (code, _label) in enumerate(KITCHEN_ROLES)}
        for line in self:
            line.role_sequence = order.get(line.role, 99)

    @api.depends('employee_id', 'plan_id.date')
    def _compute_availability(self):
        Leave = self.env['resource.calendar.leaves'].sudo()
        for line in self:
            employee, day = line.employee_id, line.plan_id.date
            if not employee or not day:
                line.availability = 'available'
                continue
            tz = company_tz(line.plan_id.company_id)
            start = tz.localize(datetime.combine(day, time.min)).astimezone(pytz.utc).replace(tzinfo=None)
            end = tz.localize(datetime.combine(day, time.max)).astimezone(pytz.utc).replace(tzinfo=None)
            calendar = employee.resource_calendar_id
            on_leave = Leave.search_count([
                ('date_from', '<=', end), ('date_to', '>=', start),
                '|', ('resource_id', '=', employee.resource_id.id),
                '&', ('resource_id', '=', False), ('calendar_id', 'in', calendar.ids or [0])])
            if on_leave:
                line.availability = 'leave'
            elif calendar and not calendar.attendance_ids.filtered(
                    lambda a: int(a.dayofweek) == day.weekday()):
                line.availability = 'off'
            else:
                line.availability = 'available'


class EcsProductionPlanStaffing(models.Model):
    _inherit = 'ecs.production.plan'

    staff_ids = fields.One2many('ecs.production.staff', 'plan_id', string='Kitchen Team')
    staff_need = fields.Text(compute='_compute_staffing', string='Staffing')
    staff_gap = fields.Integer(compute='_compute_staffing', string='Staff Short')
    staff_available = fields.Integer(compute='_compute_staffing', string='Available Staff')

    def _ecs_required_staff(self):
        self.ensure_one()
        company = self.company_id
        meals = self.total_meals or sum(self.line_ids.mapped('mandate_qty'))
        deliveries = len(self.mandate_ids)
        return {
            'head_chef': company.ecs_head_chefs if meals else 0,
            'chef': math.ceil(meals / company.ecs_meals_per_cook) if company.ecs_meals_per_cook and meals else 0,
            'helper': math.ceil(meals / company.ecs_meals_per_helper) if company.ecs_meals_per_helper and meals else 0,
            'packer': math.ceil(meals / company.ecs_meals_per_packer) if company.ecs_meals_per_packer and meals else 0,
            'driver': min(deliveries, max(1, math.ceil(deliveries / 3))) if deliveries else 0,
        }

    @api.depends('staff_ids.availability', 'staff_ids.role', 'total_meals', 'line_ids', 'mandate_ids')
    def _compute_staffing(self):
        labels = dict(KITCHEN_ROLES)
        for plan in self:
            need = plan._ecs_required_staff()
            available = plan.staff_ids.filtered(lambda s: s.availability == 'available')
            rows, gap = [], 0
            for role, required in need.items():
                have = len(available.filtered(lambda s, r=role: s.role == r))
                short = max(0, required - have)
                gap += short
                rows.append('%s: need %s, available %s%s' % (labels[role], required, have,
                                                            ' — short %s' % short if short else ''))
            plan.staff_need = '\n'.join(rows)
            plan.staff_gap = gap
            plan.staff_available = len(available)

    def action_load_kitchen_team(self):
        Employee = self.env['hr.employee']
        for plan in self:
            existing = plan.staff_ids.mapped('employee_id')
            team = Employee.search([('ecs_kitchen_role', '!=', False),
                                    ('company_id', 'in', (False, plan.company_id.id))]) - existing
            self.env['ecs.production.staff'].create([
                {'plan_id': plan.id, 'employee_id': emp.id, 'role': emp.ecs_kitchen_role} for emp in team])
        return True
