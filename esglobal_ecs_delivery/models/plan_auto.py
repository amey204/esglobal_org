"""Production plans that prepare themselves, and the advance as a warning instead of a block.

* Each kitchen has a production lead time set by the production manager: how many days before
  service the plan must exist so procurement can buy. Every run of the hourly ECS job creates the
  missing plans inside that window, computes them, raises draft purchase requests for shortages and
  tells procurement and the kitchen manager. A plan still in draft and not yet purchased against is
  recomputed when the client's numbers change, until the cut-off.
* An order whose advance is unpaid is no longer held out of production. It is planned and bought for
  like any other; the plan shows it as "Advance pending", and releasing such a plan asks the
  Operations Manager for a reason, logged on the order. Collecting the advance stays with Finance.
"""
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .common import local_today


class EcsKitchenLeadTime(models.Model):
    _inherit = 'ecs.kitchen'

    plan_lead_days = fields.Integer(
        string='Production Lead Time (days)', default=3, tracking=True,
        groups='esglobal_ecs_delivery.group_ecs_manager,base.group_system',
        help='Set by the production manager: how many days before service this kitchen needs its '
             'production plan, so raw materials can be bought and received. The system prepares the '
             'plan (dishes, raw materials, draft purchase requests) that many days ahead.')

    @api.constrains('plan_lead_days')
    def _check_plan_lead_days(self):
        for kitchen in self:
            if kitchen.sudo().plan_lead_days < 1 or kitchen.sudo().plan_lead_days > 30:
                raise UserError(_('Production lead time must be between 1 and 30 days.'))


class SaleOrderLeadTime(models.Model):
    """Lead time as production sees it: from the order's planning sheet, once planning has handed it over."""
    _inherit = 'sale.order'

    ecs_prep_lead_days = fields.Integer(compute='_compute_ecs_lead', string='Total Lead Time (days)')
    ecs_lead_missing = fields.Boolean(compute='_compute_ecs_lead', string='Planning Not Handed Over')

    def _compute_ecs_lead(self):
        for order in self:
            sheet = order.ecs_planning_id
            ready = sheet and sheet.state in ('handed_over', 'done')
            order.ecs_prep_lead_days = (sheet.prep_lead_days + sheet.procurement_lead_days) if ready else 0
            order.ecs_lead_missing = bool(order.ecs_delivery_active and order.state == 'sale' and not ready)


class EcsProductionPlanAuto(models.Model):
    _inherit = 'ecs.production.plan'

    auto_prepared = fields.Boolean(string='Prepared Automatically', readonly=True, copy=False)
    advance_pending = fields.Char(string='Advance Pending', compute='_compute_advance_pending',
                                  help='Orders on this plan whose advance is not paid yet.')
    release_note = fields.Char(string='Released Without Advance', readonly=True, copy=False)

    @api.depends('mandate_ids.order_id')
    def _compute_advance_pending(self):
        for plan in self:
            orders = plan.mandate_ids.order_id.filtered(lambda o: o.esg_advance_blocked)
            plan.advance_pending = ', '.join(sorted(orders.mapped('name'))) or False

    # ---------------------------------------------------------------- advance: warning, not a block
    def action_release(self):
        if not self.env.context.get('ecs_release_reason'):
            pending = self.filtered('advance_pending')
            if pending:
                return {
                    'type': 'ir.actions.act_window', 'name': _('Release Without Advance'),
                    'res_model': 'ecs.plan.release.advance', 'view_mode': 'form', 'target': 'new',
                    'context': {'default_plan_ids': [fields.Command.set(self.ids)],
                                'default_orders': ', '.join(pending.mapped('advance_pending'))},
                }
        return super().action_release()

    # ---------------------------------------------------------------- automatic preparation
    @api.model
    def _ecs_cron_prepare_plans(self):
        Mandate = self.env['ecs.mandate']
        kitchens = self.env['ecs.kitchen'].sudo().search([('company_id.ecs_delivery_enabled', '=', True)])
        for kitchen in kitchens:
            company = kitchen.company_id
            today = local_today(company)
            default = kitchen.plan_lead_days or 3
            open_orders = Mandate.sudo().search([
                ('kitchen_id', '=', kitchen.id), ('date', '>', today), ('state', 'in', ('forecast', 'confirmed'))
            ]).order_id
            horizon = max([default] + open_orders.mapped('ecs_prep_lead_days'))
            ready_orders = open_orders.filtered(lambda o: not o.ecs_lead_missing)
            for offset in range(1, horizon + 1):
                day = today + timedelta(days=offset)
                mandates = Mandate.sudo().search([
                    ('company_id', '=', company.id), ('date', '=', day), ('kitchen_id', '=', kitchen.id),
                    ('state', 'in', ('forecast', 'confirmed')), ('qty', '>', 0)])
                # Prepare the day once any of its orders is inside its own lead time (kitchen default if missing).
                # Prepare the day once planning has handed over one of its orders and that order is inside its
                # own lead time (preparation + procurement).
                if not mandates or not any(offset <= (o.ecs_prep_lead_days or default)
                                           for o in mandates.order_id & ready_orders):
                    continue
                plan = self.sudo().search([('company_id', '=', company.id), ('kitchen_id', '=', kitchen.id),
                                           ('date', '=', day)], limit=1)
                try:
                    with self.env.cr.savepoint():
                        if not plan:
                            plan = self.sudo().with_company(company).create({
                                'company_id': company.id, 'kitchen_id': kitchen.id, 'date': day,
                                'auto_prepared': True})
                            plan._ecs_auto_compute(first=True)
                        elif plan.state == 'draft' and not plan.purchase_ids and \
                                sum(mandates.mapped('qty')) != plan.total_meals:
                            plan._ecs_auto_compute(first=False)
                except Exception as error:  # noqa: BLE001 - one kitchen's problem must not stop the others
                    if plan:
                        plan.message_post(body=_('Automatic preparation failed: %s', error))
            self._ecs_remind_release(kitchen, today)

    def _ecs_auto_compute(self, first):
        self.ensure_one()
        self.action_compute()
        manager = self.kitchen_id.manager_id or self.company_id.ecs_ops_manager_id
        if first:
            self.message_post(body=_('Prepared automatically %(n)s day(s) ahead (kitchen lead time): '
                                     '%(meals)s meals.', n=(self.date - local_today(self.company_id)).days,
                                     meals=self.total_meals))
        else:
            self.message_post(body=_('Recomputed after the client changed numbers: %s meals.', self.total_meals))
        # Raw materials are bought in Procurement Planning, clubbed across all orders; a day's plan
        # only reports what is still short there.
        missing = self.material_ids.filtered(lambda m: m.to_buy > 0 and not m.vendor_id)
        if missing and first:
            self._ecs_activity(manager, _('No vendor for %s plan items', self.date.strftime('%d %b')),
                               _('Procurement must set a vendor for: %s')
                               % ', '.join(missing.mapped('product_id.display_name')))

    def _ecs_activity(self, user, summary, note):
        if not self.activity_ids.filtered(lambda a: a.summary == summary):
            self.activity_schedule('mail.mail_activity_data_todo', user_id=(user or self.env.ref('base.user_admin')).id,
                                   summary=summary, note=note)

    @api.model
    def _ecs_remind_release(self, kitchen, today):
        """Tomorrow's plan still in draft: ask the kitchen manager to release it."""
        plans = self.sudo().search([('kitchen_id', '=', kitchen.id), ('date', '=', today + timedelta(days=1)),
                                    ('state', '=', 'draft')])
        manager = kitchen.manager_id or kitchen.company_id.ecs_ops_manager_id
        for plan in plans:
            plan._ecs_activity(manager, _('Release tomorrow\'s production plan'),
                               _('%(plan)s for %(day)s is still in draft: release it so the kitchen screen '
                                 'shows the manufacturing orders.', plan=plan.name, day=plan.date.strftime('%d %b')))


class EcsMandateCron(models.Model):
    _inherit = 'ecs.mandate'

    @api.model
    def _cron_ecs_daily(self):
        result = super()._cron_ecs_daily()
        self.env['ecs.order.planning']._ecs_ensure_sheets()
        self.env['ecs.production.plan']._ecs_cron_prepare_plans()
        return result


class EcsPlanReleaseAdvance(models.TransientModel):
    _name = 'ecs.plan.release.advance'
    _description = 'Release a Plan Without the Advance'

    plan_ids = fields.Many2many('ecs.production.plan', required=True)
    orders = fields.Char(readonly=True)
    reason = fields.Char(required=True)

    def action_release(self):
        reason = (self.reason or '').strip()
        if not reason:
            raise UserError(_('Give the reason for releasing without the advance.'))
        if not self.env.user.has_group('esglobal_ecs_delivery.group_ecs_manager'):
            raise UserError(_('Only the Operations Manager can release production without the advance.'))
        for plan in self.plan_ids:
            orders = plan.mandate_ids.order_id.filtered(lambda o: o.esg_advance_blocked)
            for order in orders:
                order.message_post(body=_('Production released by %(user)s without the advance (%(plan)s): '
                                          '%(reason)s', user=self.env.user.name, plan=plan.name, reason=reason))
            plan.release_note = _('%(orders)s: %(reason)s', orders=', '.join(orders.mapped('name')), reason=reason)
        self.plan_ids.with_context(ecs_release_reason=reason).action_release()
        return {'type': 'ir.actions.act_window_close'}
