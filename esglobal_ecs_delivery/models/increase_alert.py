"""Industrial: daily quantity above the contract by more than the threshold (default 20%) raises
an alarm and escalates before production; kitchen capacity is checked at the same time."""
from markupsafe import Markup

from odoo import _, api, fields, models


class ResCompanyIncrease(models.Model):
    _inherit = 'res.company'

    ecs_increase_alert_pct = fields.Float(
        string='Increase Alarm %', default=20.0,
        help='A daily quantity this much above the contract quantity raises an alarm to the operations '
             'manager before production.')


class EcsMandateIncrease(models.Model):
    _name = 'ecs.mandate'
    _inherit = ['ecs.mandate', 'mail.activity.mixin']

    # Plain stored values, set when the quantity changes (a stored compute depending on a company
    # field breaks the upgrade: the company column does not exist yet when mandates are recomputed).
    increase_pct = fields.Float(string='Increase %', readonly=True, copy=False)
    increase_alert = fields.Boolean(string='Increase Alarm', readonly=True, copy=False, index=True)
    increase_ack = fields.Boolean(string='Alarm Acknowledged', copy=False, tracking=True)

    def _ecs_increase_values(self):
        self.ensure_one()
        base = self.baseline_qty
        pct = ((self.qty - base) / base * 100.0) if base else 0.0
        threshold = self.company_id.ecs_increase_alert_pct or 20.0
        return {'increase_pct': pct, 'increase_alert': bool(base and pct > threshold)}

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for mandate in records.filtered('baseline_qty'):
            vals = mandate._ecs_increase_values()
            if vals['increase_pct']:
                super(EcsMandateIncrease, mandate).write(vals)
        return records

    def write(self, vals):
        res = super().write(vals)
        if 'qty' in vals or 'baseline_qty' in vals:
            for mandate in self:
                new = mandate._ecs_increase_values()
                was = mandate.increase_alert
                if new['increase_alert'] and not was:
                    new['increase_ack'] = False
                super(EcsMandateIncrease, mandate).write(new)
                if new['increase_alert'] and not was:
                    mandate._ecs_raise_increase_alarm()
        return res

    def _ecs_raise_increase_alarm(self):
        activity_type = self.env.ref('mail.mail_activity_data_todo', raise_if_not_found=False)
        for mandate in self:
            company = mandate.company_id
            manager = company.ecs_ops_manager_id or mandate.order_id.user_id
            kitchen = mandate.kitchen_id if 'kitchen_id' in mandate._fields else False
            capacity_note = ''
            if kitchen and kitchen.capacity_meals:
                load = kitchen.ecs_meals_on(mandate.date)
                if load > kitchen.capacity_meals:
                    capacity_note = _(' Kitchen %(k)s is over capacity that day: %(load)s of %(cap)s meals.',
                                      k=kitchen.display_name, load=load, cap=kitchen.capacity_meals)
            summary = _('+%(pct)s%% on %(site)s %(meal)s, %(day)s', pct=round(mandate.increase_pct),
                        site=mandate.site_name, meal=mandate.meal, day=mandate.date)
            body = _('Quantity increase alarm: %(qty)s against a contract of %(base)s (+%(pct)s%%).%(cap)s '
                     'Confirm with the kitchen before production.',
                     qty=mandate.qty, base=mandate.baseline_qty, pct=round(mandate.increase_pct), cap=capacity_note)
            mandate.message_post(body=Markup('<b>%s</b>') % body)
            if manager and activity_type:
                mandate.sudo().activity_schedule(
                    activity_type_id=activity_type.id, user_id=manager.id, summary=summary, note=body,
                    date_deadline=fields.Date.context_today(mandate))

    def action_ack_increase(self):
        self.write({'increase_ack': True})
        self.activity_feedback(['mail.mail_activity_data_todo'], feedback=_('Increase confirmed with the kitchen.'))
        return True
