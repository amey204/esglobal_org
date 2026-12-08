"""Actual output, shortfall and cover from another kitchen.

The cook books what was really produced. The MO closes at that quantity, so stock and the cost per portion
follow the real output. Fewer portions than planned is a shortfall (not wastage): it keeps its reason, and the
operations manager can have another kitchen cook the missing portions. The cover is a line on that kitchen's
production plan for the same day (it shows on that kitchen's screen); its ingredient cost is charged back to the
MO that fell short.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class MrpProductionOutput(models.Model):
    _inherit = 'mrp.production'

    ecs_planned_qty = fields.Float(string='Planned Portions', readonly=True, copy=False,
                                   help='Portions planned when production was booked.')
    ecs_produced_qty = fields.Float(string='Actual Portions', copy=False,
                                    help='Portions really produced, as booked by the cook. The MO closes at this '
                                         'quantity. Empty: the planned quantity.')
    ecs_shortfall_qty = fields.Float(compute='_compute_ecs_shortfall', store=True, string='Shortfall')
    ecs_shortfall_reason = fields.Char(string='Shortfall Reason', copy=False)
    ecs_cover_of_id = fields.Many2one('mrp.production', string='Covers Shortfall Of', readonly=True, copy=False,
                                      index=True)
    ecs_cover_ids = fields.One2many('mrp.production', 'ecs_cover_of_id', string='Cover Productions')
    ecs_cover_qty = fields.Float(compute='_compute_ecs_cover', string='Covered')
    ecs_cover_cost = fields.Monetary(compute='_compute_ecs_cover', string='Cover Cost',
                                     currency_field='ecs_currency_id',
                                     help='Ingredient cost of the portions another kitchen cooked for this MO.')

    @api.depends('ecs_planned_qty', 'qty_produced', 'state')
    def _compute_ecs_shortfall(self):
        for production in self:
            production.ecs_shortfall_qty = max(production.ecs_planned_qty - production.qty_produced, 0.0) \
                if production.state == 'done' and production.ecs_planned_qty else 0.0

    def _compute_ecs_cover(self):
        for production in self:
            covers = production.ecs_cover_ids.filtered(lambda p: p.state != 'cancel')
            production.ecs_cover_qty = sum(c.qty_produced if c.state == 'done' else c.product_qty for c in covers)
            production.ecs_cover_cost = sum(c._ecs_ingredient_cost() for c in covers)

    def action_ecs_record_production(self):
        """Close each MO at the cook's actual quantity (planned when none is given)."""
        for production in self.filtered(lambda p: p.state not in ('done', 'cancel')):
            vals = {'ecs_planned_qty': production.product_qty}
            if not production.ecs_produced_qty:
                vals['ecs_produced_qty'] = production.product_qty
            production.write(vals)
        return super().action_ecs_record_production()

    def _ecs_cover_plan_line(self):
        self.ensure_one()
        return self.env['ecs.production.plan.line'].sudo().search([('production_id', '=', self.id)], limit=1)

    def action_ecs_cover(self):
        self.ensure_one()
        if not self._ecs_cover_plan_line():
            raise UserError(_('%s is not on a production plan, so no kitchen can cover it.', self.name))
        open_qty = max((self.ecs_shortfall_qty or 0.0) - self.ecs_cover_qty, 0.0)
        return {'type': 'ir.actions.act_window', 'name': _('Cover from another kitchen'),
                'res_model': 'ecs.production.cover', 'view_mode': 'form', 'target': 'new',
                'context': {'default_production_id': self.id, 'default_qty': open_qty or self.product_qty}}


class EcsProductionCover(models.TransientModel):
    _name = 'ecs.production.cover'
    _description = 'Cover a Shortfall from Another Kitchen'

    production_id = fields.Many2one('mrp.production', required=True)
    company_id = fields.Many2one(related='production_id.company_id')
    from_kitchen_id = fields.Many2one(related='production_id.ecs_kitchen_id', string='Short In')
    kitchen_id = fields.Many2one('ecs.kitchen', string='Cooked By', required=True,
                                 domain="[('company_id', '=', company_id), ('id', '!=', from_kitchen_id)]")
    qty = fields.Integer(string='Portions', required=True)
    note = fields.Char()

    def action_confirm(self):
        self.ensure_one()
        if self.qty <= 0:
            raise UserError(_('Enter the portions to cook.'))
        if self.kitchen_id == self.from_kitchen_id:
            raise UserError(_('Pick another kitchen.'))
        source = self.production_id
        line = source._ecs_cover_plan_line()
        Plan = self.env['ecs.production.plan'].sudo()
        plan = Plan.search([('company_id', '=', source.company_id.id), ('kitchen_id', '=', self.kitchen_id.id),
                            ('date', '=', line.plan_id.date)], limit=1)
        created = not plan
        if created:
            plan = Plan.create({'company_id': source.company_id.id, 'kitchen_id': self.kitchen_id.id,
                                'date': line.plan_id.date})
        cover_line = self.env['ecs.production.plan.line'].sudo().create({
            'plan_id': plan.id, 'meal': line.meal, 'dish_id': line.dish_id.id,
            'name': _('%(dish)s (cover for %(kitchen)s)', dish=line.name, kitchen=source.ecs_kitchen_id.name or ''),
            'mandate_qty': 0, 'plan_qty': self.qty,
            'sites': _('Cover for %(mo)s · %(plan)s', mo=source.name, plan=line.plan_id.name)})
        plan.with_context(ecs_cover=True).action_create_manufacturing_orders()
        cover = cover_line.production_id
        if not cover:
            raise UserError(_('%s has no recipe (bill of materials) in this company.', line.name))
        cover.write({'ecs_cover_of_id': source.id, 'origin': '%s / cover %s' % (plan.name, source.name)})
        if created or plan.state == 'draft':
            plan.state = 'released'
        body = _('%(qty)s portions to be cooked by %(kitchen)s (%(mo)s)%(note)s.', qty=self.qty,
                 kitchen=self.kitchen_id.name, mo=cover.name, note=(' · ' + self.note) if self.note else '')
        source.message_post(body=body)
        cover.message_post(body=_('Cover for %(mo)s (%(kitchen)s): its ingredient cost is charged to %(mo)s.',
                                  mo=source.name, kitchen=source.ecs_kitchen_id.name or ''))
        source.activity_ids.filtered(lambda a: (a.summary or '').startswith(_('Cover the shortfall'))) \
            .action_feedback(feedback=body)
        return {'type': 'ir.actions.act_window', 'res_model': 'mrp.production', 'res_id': cover.id,
                'view_mode': 'form', 'target': 'new', 'name': cover.name}
