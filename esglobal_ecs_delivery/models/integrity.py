"""Phase 0: production only works from orders that are confirmed and planned.

* An order that leaves "confirmed" (reset to quotation for a revision, cancelled) puts its future daily
  lines on hold and takes them out of draft plans; a released plan holding them is flagged. Confirming
  the order again brings the lines back. A confirmed revision replaces the original's held lines.
* Production plans take only orders whose planning sheet is Planned (handed over); the others are listed
  on the plan as "awaiting planning". Marking a sheet Planned recomputes the open plans it touches.
* The planning sheet shows the contract end the system calculates (start + duration).
* Confirming an industrial order copies the menu cycle from its enquiry when the order has none.
"""
from odoo import _, api, fields, models

from .common import local_today


class SaleOrderIntegrity(models.Model):
    _inherit = 'sale.order'

    def write(self, vals):
        was_sale = self.filtered(lambda o: o.state == 'sale') if 'state' in vals else self.browse()
        result = super().write(vals)
        if was_sale:
            left = was_sale.filtered(lambda o: o.state != 'sale')
            if left:
                left._ecs_hold_lines()
        return result

    def action_confirm(self):
        for order in self.filtered(lambda o: o.esg_cat_mode == 'industrial' and not o.esg_cat_cycle_id
                                   and o.opportunity_id and 'esg_cat_cycle_id' in o.opportunity_id._fields
                                   and o.opportunity_id.esg_cat_cycle_id):
            order.esg_cat_cycle_id = order.opportunity_id.esg_cat_cycle_id
        result = super().action_confirm()
        for order in self.filtered(lambda o: o.state == 'sale'):
            order._ecs_release_held_lines()
            order._ecs_retire_replaced_orders()
        return result

    def _ecs_hold_lines(self):
        Mandate = self.env['ecs.mandate'].sudo()
        for order in self:
            today = local_today(order.company_id)
            lines = Mandate.search([('order_id', '=', order.id), ('date', '>=', today),
                                    ('state', 'in', ('forecast', 'confirmed', 'planned'))])
            if not lines:
                continue
            in_production = lines.filtered(lambda m: m.state == 'planned')
            plans = lines.mapped('plan_id')
            lines.with_context(ecs_mandate_system=True).write({'state': 'hold', 'plan_id': False})
            for plan in plans:
                if plan.state == 'draft':
                    plan._ecs_recompute_quietly()
                else:
                    plan.message_post(body=_('%(order)s is no longer confirmed: its lines were taken off this '
                                             'released plan. Check the manufacturing orders.', order=order.name))
            order.message_post(body=_('No longer confirmed: %(n)s future daily line(s) put on hold%(p)s.',
                                      n=len(lines),
                                      p=_(' (%s were already in production)', len(in_production))
                                      if in_production else ''))

    def _ecs_release_held_lines(self):
        Mandate = self.env['ecs.mandate'].sudo()
        held = Mandate.search([('order_id', '=', self.id), ('state', '=', 'hold'),
                               ('date', '>=', local_today(self.company_id))])
        if held:
            held.with_context(ecs_mandate_system=True).write({'state': 'confirmed'})
            self.message_post(body=_('Confirmed again: %s held daily line(s) restored.', len(held)))

    def _ecs_retire_replaced_orders(self):
        """A confirmed revision (S00185 Rev-01) replaces the lines its original still holds."""
        if not self.opportunity_id:
            return
        base = (self.name or '').split(' Rev-')[0]
        if base == self.name:
            return
        originals = self.search([('opportunity_id', '=', self.opportunity_id.id), ('id', '!=', self.id),
                                 ('name', '=like', base + '%'), ('state', '!=', 'sale')])
        held = self.env['ecs.mandate'].sudo().search([('order_id', 'in', originals.ids), ('state', '=', 'hold')])
        if held:
            held.with_context(ecs_mandate_system=True).write({'state': 'cancelled', 'qty': 0,
                                                              'cancel_reason': _('Replaced by %s', self.name)})


class EcsMandateHold(models.Model):
    _inherit = 'ecs.mandate'

    state = fields.Selection(selection_add=[('hold', 'On Hold')], ondelete={'hold': 'set default'})

    @api.model
    def _cron_ecs_daily(self):
        # Safety net for orders changed before this rule existed, or outside the order form.
        orders = self.sudo().search([('state', 'in', ('forecast', 'confirmed', 'planned')),
                                     ('order_id.state', '!=', 'sale')]).order_id
        if orders:
            orders._ecs_hold_lines()
        return super()._cron_ecs_daily()


class EcsProductionPlanPlanned(models.Model):
    _inherit = 'ecs.production.plan'

    awaiting_planning = fields.Char(string='Awaiting Planning', readonly=True, copy=False,
                                    help='Orders with daily lines on this day whose planning sheet is not Planned yet. '
                                         'They are left out until planning hands them over.')

    def _ecs_mandates(self):
        mandates = super()._ecs_mandates()
        if self.env.context.get('ecs_include_unplanned'):
            return mandates
        ready = mandates.order_id.filtered(lambda o: not o.ecs_lead_missing)
        waiting = mandates.order_id - ready
        self.awaiting_planning = ', '.join(sorted(waiting.mapped('name'))) or False
        return mandates.filtered(lambda m: m.order_id in ready)

    def _ecs_recompute_quietly(self):
        for plan in self.filtered(lambda p: p.state == 'draft'):
            try:
                with self.env.cr.savepoint():
                    plan.action_compute()
            except Exception as error:  # noqa: BLE001 - a plan that cannot recompute says so, others carry on
                plan.message_post(body=_('Could not recompute: %s', error))


class EcsOrderPlanningIntegrity(models.Model):
    _inherit = 'ecs.order.planning'

    @api.depends('order_id.esg_evt_date', 'order_id.esg_expected_start_date', 'order_id.ecs_service_end',
                 'order_id.esg_cat_mode', 'order_id.esg_duration', 'order_id.esg_duration_unit')
    def _compute_service(self):
        super()._compute_service()
        for sheet in self.filtered(lambda s: s.kind != 'event' and s.order_id):
            sheet.service_end = sheet.order_id._ecs_contract_end()

    def action_hand_over(self):
        result = super().action_hand_over()
        Plan = self.env['ecs.production.plan'].sudo()
        for sheet in self:
            today = local_today(sheet.company_id)
            plans = Plan.search([('company_id', '=', sheet.company_id.id), ('state', '=', 'draft'),
                                 ('date', '>=', today)])
            touched = plans.filtered(lambda p: sheet.order_id.name in (p.awaiting_planning or ''))
            touched._ecs_recompute_quietly()
            sheet.order_id.ecs_kitchen_ids and self.env['ecs.mandate'].sudo().search([
                ('order_id', '=', sheet.order_id.id), ('date', '>=', today), ('kitchen_id', '=', False)
            ]).write({'kitchen_id': sheet.order_id.ecs_kitchen_ids[:1].id})
        return result
