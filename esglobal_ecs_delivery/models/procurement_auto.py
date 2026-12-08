"""Procurement Planning runs on its own, across all planned orders.

Procurement buys for every order at once (clubbed per vendor), not order by order. The system keeps a
rolling set of procurement plans, one per buying cycle (default 7 days) covering the procurement horizon,
recomputes the ones still in draft every night and whenever planning hands an order over, and tells the
procurement owner what must be ordered today. Production plans no longer raise purchases themselves.
"""
from datetime import timedelta

from odoo import _, api, fields, models

from .common import local_today


class ResCompanyProcurement(models.Model):
    _inherit = 'res.company'

    ecs_proc_cycle_days = fields.Integer(string='Buying Cycle (days)', default=7,
                                         help='Length of one procurement plan: everything needed in that period is '
                                              'clubbed per vendor into one purchase.')
    ecs_proc_horizon_days = fields.Integer(string='Procurement Horizon (days)', default=21,
                                           help='How far ahead procurement plans are kept ready.')
    ecs_proc_user_id = fields.Many2one('res.users', string='Procurement Owner',
                                       help='Receives the "order today" and "no vendor" alerts.')


class EcsProcurementPlanAuto(models.Model):
    _inherit = 'ecs.procurement.plan'

    @api.model
    def _ecs_cron_rolling(self):
        companies = self.env['res.company'].sudo().search([('ecs_delivery_enabled', '=', True)])
        for company in companies:
            Plan = self.sudo().with_company(company)
            cycle = max(company.ecs_proc_cycle_days or 7, 1)
            today = local_today(company)
            end = today + timedelta(days=max(company.ecs_proc_horizon_days or 21, cycle))
            start = today + timedelta(days=1)
            while start <= end:
                live = Plan.search([('company_id', '=', company.id), ('kitchen_id', '=', False),
                                    ('state', '!=', 'cancel'), ('date_to', '>=', start)], order='date_from')
                covering = live.filtered(lambda p: p.date_from <= start)[:1]
                if covering:
                    if covering.state == 'draft':
                        covering._ecs_recompute_and_alert()
                    start = covering.date_to + timedelta(days=1)
                    continue
                # A new period from the first uncovered day, stopping before the next existing plan.
                stop = start + timedelta(days=cycle - 1)
                following = live.filtered(lambda p: p.date_from > start)[:1]
                if following and following.date_from <= stop:
                    stop = following.date_from - timedelta(days=1)
                plan = Plan.create({'company_id': company.id, 'date_from': start, 'date_to': stop,
                                    'auto_created': True})
                plan._ecs_recompute_and_alert()
                start = stop + timedelta(days=1)

    def _ecs_recompute_and_alert(self):
        for plan in self:
            try:
                with self.env.cr.savepoint():
                    plan.action_compute()
            except Exception as error:  # noqa: BLE001 - one plan's problem must not stop the rest
                plan.message_post(body=_('Automatic recompute failed: %s', error))
                continue
            owner = plan.company_id.ecs_proc_user_id or plan.company_id.ecs_ops_manager_id or self.env.ref('base.user_admin')
            due = plan.line_ids.filtered(lambda l: l.status == 'late')
            novendor = plan.line_ids.filtered(lambda l: l.to_buy > 0 and not l.vendor_id)
            for summary, lines, note in (
                    (_('Order today: %s', plan.name), due,
                     _('%s item(s) must be ordered today to arrive in time.')),
                    (_('No vendor: %s', plan.name), novendor,
                     _('%s item(s) have no vendor. Set vendor, price and lead time.'))):
                if lines and not plan.activity_ids.filtered(lambda a, s=summary: a.summary == s):
                    plan.activity_schedule('mail.mail_activity_data_todo', user_id=owner.id, summary=summary,
                                           note=note % len(lines))


class EcsMandateProcurementCron(models.Model):
    _inherit = 'ecs.mandate'

    @api.model
    def _cron_ecs_daily(self):
        result = super()._cron_ecs_daily()
        self.env['ecs.procurement.plan']._ecs_cron_rolling()
        return result


class EcsOrderPlanningProcurement(models.Model):
    _inherit = 'ecs.order.planning'

    def action_hand_over(self):
        result = super().action_hand_over()
        Plan = self.env['ecs.procurement.plan'].sudo()
        for sheet in self:
            today = local_today(sheet.company_id)
            Plan.search([('company_id', '=', sheet.company_id.id), ('state', '=', 'draft'),
                         ('date_to', '>=', today)])._ecs_recompute_and_alert()
        return result
