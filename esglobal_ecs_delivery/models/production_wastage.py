"""Kitchen production: where it is cooked, recipe vs yield vs actual consumption, and wastage.

* Recipe quantities stay net (cleaned / cooked) in the BoM. Each MO component keeps the recipe
  quantity, the usable yield applied and the gross quantity to consume (recipe / yield).
* Yield comes from receipt tests (procurement), averaged over the last tests of the item.
* The cook enters what was actually used; Record Production consumes that from the kitchen's
  stock and shows the variance against the yield-adjusted plan.
* Wastage during production (trimming beyond yield, burnt, spilled, spoiled, leftover) is
  logged on the MO with a reason and scrapped from the kitchen's stock, so inventory and food
  cost are right.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class ResCompanyYield(models.Model):
    _inherit = 'res.company'

    ecs_yield_test_count = fields.Integer(
        string='Yield from Last N Tests', default=3,
        help='Usable yield of an ingredient = average of its last N receipt yield tests.')


class ProductTemplateYieldHistory(models.Model):
    _inherit = 'product.template'

    ecs_yield_test_ids = fields.One2many('ecs.receipt.check', 'product_tmpl_id', string='Yield Tests',
                                         domain=[('test_yield', '>', 0), ('state', '=', 'done')])
    ecs_yield_test_count = fields.Integer(compute='_compute_ecs_yield_tests', string='Yield Tests')

    def _compute_ecs_yield_tests(self):
        for template in self:
            template.ecs_yield_test_count = len(template.ecs_yield_test_ids)

    def _ecs_refresh_yield(self):
        """Usable yield = average of the last N tests (N on the company)."""
        for template in self:
            n = max((template.company_id or self.env.company).ecs_yield_test_count or 1, 1)
            tests = self.env['ecs.receipt.check'].search([
                ('product_tmpl_id', '=', template.id), ('state', '=', 'done'), ('test_yield', '>', 0),
                ('update_yield', '=', True)], order='id desc', limit=n)
            if tests:
                template.ecs_yield_pct = round(sum(tests.mapped('test_yield')) / len(tests), 1)
        return True

    def action_ecs_view_yield_tests(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Yield Tests: %s', self.display_name),
                'res_model': 'ecs.receipt.check', 'view_mode': 'list,form',
                'domain': [('product_tmpl_id', '=', self.id), ('test_yield', '>', 0)],
                'context': {'create': False}}


class EcsReceiptCheckHistory(models.Model):
    _inherit = 'ecs.receipt.check'

    product_tmpl_id = fields.Many2one(related='product_id.product_tmpl_id', store=True, index=True)
    vendor_id = fields.Many2one(related='picking_id.partner_id', store=True, string='Vendor')
    test_date = fields.Datetime(related='picking_id.date_done', store=True, string='Received On')

    def action_done(self):
        result = super().action_done()
        self.filtered(lambda c: c.test_yield and c.update_yield).product_tmpl_id._ecs_refresh_yield()
        return result


class StockMoveYield(models.Model):
    _inherit = 'stock.move'

    ecs_recipe_qty = fields.Float(string='Recipe Qty', digits='Product Unit', copy=False,
                                  help='Net quantity from the recipe, before the usable yield.')
    ecs_yield_pct = fields.Float(string='Yield %', digits=(5, 1), copy=False,
                                 help='Usable yield applied: to consume = recipe / yield.')
    ecs_available_qty = fields.Float(compute='_compute_ecs_available', string='In Stock Here',
                                     digits='Product Unit', help='On hand at the location it is taken from.')
    ecs_variance_qty = fields.Float(compute='_compute_ecs_variance', string='Variance', digits='Product Unit')
    ecs_variance_pct = fields.Float(compute='_compute_ecs_variance', string='Variance %', digits=(5, 1))

    def _compute_ecs_available(self):
        for move in self:
            move.ecs_available_qty = move.product_id.with_context(location=move.location_id.id).qty_available \
                if move.product_id and move.location_id else 0.0

    @api.depends('quantity', 'product_uom_qty', 'picked', 'state')
    def _compute_ecs_variance(self):
        for move in self:
            used = move.quantity if (move.picked or move.state == 'done') else 0.0
            if used and move.product_uom_qty:
                move.ecs_variance_qty = used - move.product_uom_qty
                move.ecs_variance_pct = move.ecs_variance_qty / move.product_uom_qty * 100.0
            else:
                move.ecs_variance_qty = move.ecs_variance_pct = 0.0


def _unit_cost(product):
    """Product cost, else the first vendor price (many kitchen items have no cost set yet)."""
    return product.standard_price or (product.seller_ids[:1].price if product.seller_ids else 0.0)


class MrpProductionKitchen(models.Model):
    _inherit = 'mrp.production'

    ecs_kitchen_id = fields.Many2one('ecs.kitchen', compute='_compute_ecs_kitchen', store=True, string='Kitchen',
                                     help='Where this food is cooked: from the operation type\'s warehouse.')
    ecs_wastage_ids = fields.One2many('ecs.production.wastage', 'production_id', string='Wastage')
    ecs_wastage_cost = fields.Monetary(compute='_compute_ecs_wastage', string='Wastage Cost',
                                       currency_field='ecs_currency_id')
    ecs_wastage_pct = fields.Float(compute='_compute_ecs_wastage', string='Wastage % of Ingredients', digits=(5, 2))
    ecs_currency_id = fields.Many2one(related='company_id.currency_id')

    @api.depends('picking_type_id')
    def _compute_ecs_kitchen(self):
        Kitchen = self.env['ecs.kitchen'].sudo()
        for production in self:
            warehouse = production.picking_type_id.warehouse_id
            production.ecs_kitchen_id = Kitchen.search([('warehouse_id', '=', warehouse.id)], limit=1) \
                if warehouse else False

    @api.depends('ecs_wastage_ids.cost', 'ecs_wastage_ids.state', 'move_raw_ids.quantity', 'move_raw_ids.product_uom_qty')
    def _compute_ecs_wastage(self):
        for production in self:
            wasted = sum(production.ecs_wastage_ids.filtered(lambda w: w.state == 'done').mapped('cost'))
            used = production._ecs_ingredient_cost()
            production.ecs_wastage_cost = wasted
            production.ecs_wastage_pct = wasted / used * 100.0 if used else 0.0

    def _ecs_ingredient_cost(self):
        self.ensure_one()
        return sum((m.quantity or m.product_uom_qty) * _unit_cost(m.product_id)
                   for m in self.move_raw_ids.filtered(lambda m: m.state != 'cancel'))

    def _ecs_portion_cost(self):
        """Cost of one unit of the cooked dish from what this MO consumed."""
        self.ensure_one()
        qty = self.qty_produced or self.product_qty
        return self._ecs_ingredient_cost() / qty if qty else 0.0

    def _ecs_apply_yield(self):
        """Keep the recipe quantity and the yield on each component; to consume = recipe / yield."""
        for production in self.filtered(lambda p: p.state in ('draft', 'confirmed')):
            for move in production.move_raw_ids.filtered(lambda m: not m.picked and m.state not in ('done', 'cancel')):
                recipe = move.ecs_recipe_qty or move.product_uom_qty
                pct = move.product_id.product_tmpl_id.ecs_yield_pct or 100.0
                move.write({'ecs_recipe_qty': recipe, 'ecs_yield_pct': pct,
                            'product_uom_qty': recipe * 100.0 / pct})
        return True

    def action_ecs_apply_latest_yield(self):
        self._ecs_apply_yield()
        return True

    def action_ecs_record_production(self):
        """Consume what the cook entered (Consumed column); untouched lines consume the planned quantity."""
        for production in self:
            if production.state in ('done', 'cancel'):
                continue
            if production.state == 'draft':
                production.action_confirm()
            production.qty_producing = production.ecs_produced_qty or production.product_qty
            for move in production.move_raw_ids.filtered(lambda m: m.state not in ('done', 'cancel')):
                if not move.picked:
                    move.quantity = move.product_uom_qty
                    move.picked = True
            # The finished move is booked by mark-done from qty_producing; picking it here would count
            # it as already produced and Odoo would then cancel it.
            production.with_context(skip_backorder=True, skip_consumption=True,
                                    skip_immediate=True).button_mark_done()
            over = production.move_raw_ids.filtered(lambda m: abs(m.ecs_variance_pct) > 1.5)
            if over:
                production.message_post(body=_('Consumption differs from the yield-adjusted plan by more than 1.5%%: %s',
                                               ', '.join('%s %+.1f%%' % (m.product_id.display_name, m.ecs_variance_pct)
                                                         for m in over)))
        return True

    def action_ecs_add_wastage(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Log Wastage'), 'res_model': 'ecs.production.wastage',
                'view_mode': 'form', 'target': 'new',
                'context': {'default_production_id': self.id}}


class EcsWastageReason(models.Model):
    _name = 'ecs.wastage.reason'
    _description = 'Wastage Reason'
    _order = 'sequence, name'

    name = fields.Char(required=True, translate=True)
    stage = fields.Selection([('preparation', 'Preparation'), ('cooking', 'Cooking'), ('holding', 'Holding / Storage'),
                              ('serving', 'Serving / Leftover')], required=True, default='cooking')
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)


class EcsProductionWastage(models.Model):
    """Food lost while cooking: scrapped from the kitchen's stock at its cost."""
    _name = 'ecs.production.wastage'
    _description = 'Production Wastage'
    _order = 'id desc'

    production_id = fields.Many2one('mrp.production', required=True, ondelete='cascade', index=True,
                                    string='Manufacturing Order')
    company_id = fields.Many2one(related='production_id.company_id', store=True)
    kitchen_id = fields.Many2one(related='production_id.ecs_kitchen_id', store=True)
    date = fields.Datetime(default=fields.Datetime.now, required=True)
    kind = fields.Selection([('ingredient', 'Ingredient'), ('food', 'Cooked food')], required=True,
                            default='ingredient', string='What was wasted')
    product_id = fields.Many2one('product.product', required=True, string='Item')
    allowed_product_ids = fields.Many2many('product.product', compute='_compute_allowed_products')
    uom_id = fields.Many2one(related='product_id.uom_id', string='Unit')
    quantity = fields.Float(required=True, digits='Product Unit')
    reason_id = fields.Many2one('ecs.wastage.reason', required=True, string='Reason')
    stage = fields.Selection(related='reason_id.stage', store=True)
    location_id = fields.Many2one('stock.location', compute='_compute_location', store=True, readonly=False,
                                  string='Taken From')
    cost = fields.Monetary(compute='_compute_cost', store=True, currency_field='currency_id')
    currency_id = fields.Many2one(related='company_id.currency_id')
    note = fields.Char()
    photo = fields.Image(max_width=1024, max_height=1024)
    reported_by = fields.Many2one('res.users', default=lambda self: self.env.user, readonly=True)
    state = fields.Selection([('draft', 'Draft'), ('done', 'Recorded')], default='draft', readonly=True)
    scrap_id = fields.Many2one('stock.scrap', readonly=True, string='Stock Scrap')

    @api.depends('production_id', 'kind')
    def _compute_allowed_products(self):
        for waste in self:
            mo = waste.production_id
            waste.allowed_product_ids = mo.move_raw_ids.product_id if waste.kind == 'ingredient' else mo.product_id

    @api.depends('production_id', 'kind')
    def _compute_location(self):
        for waste in self:
            mo = waste.production_id
            waste.location_id = (mo.location_src_id if waste.kind == 'ingredient' else mo.location_dest_id) or False

    @api.depends('product_id', 'quantity', 'kind')
    def _compute_cost(self):
        for waste in self:
            unit = waste.production_id._ecs_portion_cost() if waste.kind == 'food' and waste.production_id \
                else _unit_cost(waste.product_id)
            waste.cost = waste.quantity * unit

    @api.onchange('kind')
    def _onchange_kind(self):
        if self.kind == 'food' and self.production_id:
            self.product_id = self.production_id.product_id

    def action_record(self):
        Scrap = self.env['stock.scrap']
        for waste in self.filtered(lambda w: w.state == 'draft'):
            if waste.quantity <= 0:
                raise UserError(_('Enter the quantity wasted.'))
            if waste.kind == 'food' and waste.production_id.state != 'done':
                raise UserError(_('Cooked food can be written off once production is recorded.'))
            scrap = Scrap.create({
                'product_id': waste.product_id.id,
                'product_uom_id': waste.product_id.uom_id.id,
                'scrap_qty': waste.quantity,
                'location_id': waste.location_id.id,
                'production_id': waste.production_id.id,
                'company_id': waste.company_id.id,
                'origin': '%s - %s' % (waste.production_id.name, waste.reason_id.name),
            })
            scrap.do_scrap()
            waste.write({'state': 'done', 'scrap_id': scrap.id})
            waste.production_id.message_post(body=_(
                'Wastage recorded: %(qty)s %(uom)s %(item)s (%(reason)s), cost %(cost).2f, taken from %(loc)s.',
                qty=waste.quantity, uom=waste.uom_id.name, item=waste.product_id.display_name,
                reason=waste.reason_id.name, cost=waste.cost, loc=waste.location_id.display_name))
        return {'type': 'ir.actions.act_window_close'}

    def unlink(self):
        if self.filtered(lambda w: w.state == 'done'):
            raise UserError(_('Recorded wastage has left the stock; it cannot be deleted.'))
        return super().unlink()
