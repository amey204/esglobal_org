"""Time off on the planning sheet.

People on the team are checked against time off (requested, waiting for approval or approved) on the
service dates. When someone on a sheet asks for leave on those dates later, the sheet goes back to In
Planning with the reason, and the planner gets an activity and a notification.
"""
from datetime import datetime, time

from odoo import _, api, models

LEAVE_STATES = ('confirm', 'validate1', 'validate')
STATE_LABEL = {'confirm': 'to approve', 'validate1': 'second approval', 'validate': 'approved'}


class EcsOrderPlanningLeave(models.Model):
    _inherit = 'ecs.order.planning'

    def _ecs_team_conflicts(self, date_from=None, date_to=None):
        result = super()._ecs_team_conflicts(date_from, date_to)
        employees = self.team_line_ids.employee_ids
        first = date_from or self.service_date
        if not employees or not first:
            return result
        start = datetime.combine(first, time.min)
        last = date_to or self._ecs_end()
        end = datetime.combine(last, time.max) if last.year < 9999 else datetime.max
        leaves = self.env['hr.leave'].sudo().search([
            ('employee_id', 'in', employees.ids), ('state', 'in', LEAVE_STATES),
            ('date_from', '<=', end), ('date_to', '>=', start)])
        for leave in leaves:
            result[leave.employee_id].append(_('on leave %(f)s–%(t)s (%(s)s)',
                                               f=leave.date_from.strftime('%d %b'), t=leave.date_to.strftime('%d %b'),
                                               s=STATE_LABEL.get(leave.state, leave.state)))
        return result


class HrLeavePlanning(models.Model):
    _inherit = 'hr.leave'

    @api.model_create_multi
    def create(self, vals_list):
        leaves = super().create(vals_list)
        leaves._ecs_check_planning()
        return leaves

    def write(self, vals):
        result = super().write(vals)
        if {'state', 'date_from', 'date_to', 'employee_id', 'request_date_from', 'request_date_to'} & set(vals):
            self._ecs_check_planning()
        return result

    def _ecs_check_planning(self):
        Sheet = self.env['ecs.order.planning'].sudo()
        for leave in self.filtered(lambda l: l.state in LEAVE_STATES and l.employee_id and l.date_from):
            sheets = Sheet.search([('state', 'in', ('new', 'planning', 'handed_over')),
                                   ('team_line_ids.employee_ids', 'in', leave.employee_id.ids),
                                   ('service_date', '<=', leave.date_to.date())])
            sheets = sheets.filtered(lambda s: s._ecs_end() >= leave.date_from.date())
            if not sheets:
                continue
            reason = _('%(e)s applied for leave %(f)s–%(t)s, the service dates of this order. Replace them in the team.',
                       e=leave.employee_id.name, f=leave.date_from.strftime('%d %b'), t=leave.date_to.strftime('%d %b'))
            sheets._ecs_replan(reason)
            for sheet in sheets:
                planner = sheet.planner_id or self.env.user
                self.env['mail.thread'].sudo().message_notify(
                    partner_ids=planner.partner_id.ids, subject=_('Re-plan %s: team member on leave', sheet.order_id.name),
                    body=reason, model=sheet._name, res_id=sheet.id)
