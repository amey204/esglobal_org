"""Yield / wastage: recipes hold net (cleaned, cooked) quantities; purchasing and
consumption use gross = net / yield. Yield is measured at receipt, not fixed in the recipe."""
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class ProductTemplateYield(models.Model):
    _inherit = 'product.template'

    ecs_yield_pct = fields.Float(
        string='Usable Yield %', default=100.0,
        help='Share of the bought quantity that is usable after cleaning/trimming/cooking '
             '(e.g. chicken 70%, rice 250% cooked). Recipes hold net quantities; the gross '
             'quantity bought and consumed is net / yield. Updated from receipt yield tests.')
    ecs_shelf_life_days = fields.Integer(
        string='Shelf Life (days)',
        help='How long the item keeps after receipt in its storage. Procurement buys it no earlier than '
             'the day it is needed minus its shelf life. 0 = not set.')
    ecs_storage = fields.Selection([('fresh', 'Fresh (ambient, short)'), ('chilled', 'Chilled'),
                                    ('frozen', 'Frozen'), ('dry', 'Dry store')], string='Storage')


class MrpProductionYield(models.Model):
    _inherit = 'mrp.production'

    def _ecs_apply_yield(self):
        """Scale raw-material moves from net (recipe) to gross (consumed) quantities."""
        for production in self.filtered(lambda p: p.state == 'draft'):
            for move in production.move_raw_ids:
                pct = move.product_id.product_tmpl_id.ecs_yield_pct or 100.0
                if pct != 100.0:
                    move.product_uom_qty = move.product_uom_qty * 100.0 / pct
        return True


class EcsReceiptCheck(models.Model):
    """Goods-receipt quality check with an optional yield test (GRN -> QC -> stock)."""
    _name = 'ecs.receipt.check'
    _description = 'Receipt QC & Yield Test'
    _order = 'id desc'

    picking_id = fields.Many2one('stock.picking', string='Receipt (GRN)', required=True, ondelete='cascade', index=True)
    move_id = fields.Many2one('stock.move', ondelete='set null')
    purchase_line_id = fields.Many2one('purchase.order.line', index=True)
    company_id = fields.Many2one(related='picking_id.company_id', store=True)
    product_id = fields.Many2one('product.product', required=True)
    uom_id = fields.Many2one(related='product_id.uom_id')
    received_qty = fields.Float(digits='Product Unit')
    accepted_qty = fields.Float(digits='Product Unit')
    rejected_qty = fields.Float(compute='_compute_rejected', store=True, digits='Product Unit')
    reject_reason = fields.Char()
    temperature = fields.Float(string='Temp °C')
    appearance_ok = fields.Boolean(string='Appearance / Smell OK', default=True)
    packaging_ok = fields.Boolean(string='Packaging & Expiry OK', default=True)
    test_gross = fields.Float(string='Yield Test: Gross', digits='Product Unit',
                              help='Sample weight as bought (e.g. 10 kg whole chicken).')
    test_net = fields.Float(string='Yield Test: Usable', digits='Product Unit',
                            help='Usable weight after cleaning / trimming / cooking.')
    test_yield = fields.Float(compute='_compute_yield', store=True, string='Measured Yield %')
    current_yield = fields.Float(related='product_id.product_tmpl_id.ecs_yield_pct', string='Yield in Use %')
    update_yield = fields.Boolean(string='Use for Planning', default=True,
                                  help='Update the product yield used to convert recipe (net) to purchase (gross).')
    state = fields.Selection([('todo', 'To Check'), ('done', 'Checked')], default='todo')
    checked_by = fields.Many2one('res.users', readonly=True)

    @api.depends('received_qty', 'accepted_qty')
    def _compute_rejected(self):
        for check in self:
            check.rejected_qty = max(0.0, check.received_qty - check.accepted_qty)

    @api.depends('test_gross', 'test_net')
    def _compute_yield(self):
        for check in self:
            check.test_yield = (check.test_net / check.test_gross * 100.0) if check.test_gross else 0.0

    def action_done(self):
        for check in self:
            if check.test_yield and check.update_yield:
                check.product_id.product_tmpl_id.ecs_yield_pct = round(check.test_yield, 1)
            check.write({'state': 'done', 'checked_by': self.env.user.id})
            if check.rejected_qty:
                check.picking_id.message_post(body=_(
                    'QC rejected %(qty)s %(uom)s of %(product)s: %(reason)s',
                    qty=check.rejected_qty, uom=check.uom_id.name, product=check.product_id.display_name,
                    reason=check.reject_reason or '-'))
        return True


class StockPickingReceiptQc(models.Model):
    _inherit = 'stock.picking'

    ecs_check_ids = fields.One2many('ecs.receipt.check', 'picking_id', string='Receipt QC')
    ecs_qc_needed = fields.Boolean(compute='_compute_ecs_qc_needed')

    def _compute_ecs_qc_needed(self):
        for picking in self:
            picking.ecs_qc_needed = bool(picking.picking_type_code == 'incoming'
                                         and picking.company_id.ecs_delivery_enabled)

    def action_ecs_receipt_qc(self):
        self.ensure_one()
        existing = self.ecs_check_ids.mapped('move_id')
        self.env['ecs.receipt.check'].create([{
            'picking_id': self.id, 'move_id': move.id, 'purchase_line_id': move.purchase_line_id.id,
            'product_id': move.product_id.id,
            'received_qty': move.quantity or move.product_uom_qty,
            'accepted_qty': move.quantity or move.product_uom_qty,
        } for move in self.move_ids - existing])
        return {'type': 'ir.actions.act_window', 'name': _('Receipt QC & Yield Test'),
                'res_model': 'ecs.receipt.check', 'view_mode': 'list',
                'domain': [('picking_id', '=', self.id)], 'context': {'create': False}}


class MrpProductionRecord(models.Model):
    _inherit = 'mrp.production'

    def action_ecs_record_production(self):
        """Kitchen finished cooking: confirm, consume ingredients from stock, and close the MO."""
        for production in self:
            if production.state == 'draft':
                production.action_confirm()
            if production.state in ('confirmed', 'progress', 'to_close'):
                production.qty_producing = production.product_qty
                for move in production.move_raw_ids:
                    move.quantity = move.product_uom_qty
                    move.picked = True
                production.move_finished_ids.filtered(lambda m: m.product_id == production.product_id).picked = True
                production.with_context(skip_backorder=True, skip_consumption=True,
                                        skip_immediate=True).button_mark_done()
        return True


class EcsProductionPlanRecord(models.Model):
    _inherit = 'ecs.production.plan'

    def action_ecs_record_production(self):
        """Mark the day's cooking done: every MO consumes its (yield-adjusted) ingredients from stock."""
        for plan in self:
            todo = plan.production_ids.filtered(lambda p: p.state not in ('done', 'cancel'))
            if not todo:
                raise UserError(_('No open manufacturing orders on this plan. Create them first.'))
            todo.action_ecs_record_production()
            plan.message_post(body=_('Production recorded: %s manufacturing order(s) done, ingredients consumed '
                                     'from stock.', len(todo)))
        return True
