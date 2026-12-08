import math
from collections import defaultdict
from datetime import timedelta

from odoo.addons.custom_crm_sales.models.esg_menu_rotation import menu_week_for
from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .common import ECS_MEALS, ECS_MEAL_ORDER, HOLD_TYPES, local_to_utc, ecs_meals, ecs_meal_order, ecs_meal_selection

PLAN_STATES = [('draft', 'Draft'), ('released', 'Released to Kitchen'), ('done', 'Done'), ('cancel', 'Cancelled')]


class EcsProductionPlan(models.Model):
    """One day of bulk production for every site of the company."""
    _name = 'ecs.production.plan'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Daily Production Plan'
    _order = 'date desc, id desc'

    name = fields.Char(default=lambda self: _('New'), readonly=True, copy=False)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    date = fields.Date(required=True, default=lambda self: fields.Date.context_today(self) + timedelta(days=1))
    state = fields.Selection(PLAN_STATES, default='draft', required=True, tracking=True)
    mandate_ids = fields.One2many('ecs.mandate', 'plan_id', string='Mandates', readonly=True)
    line_ids = fields.One2many('ecs.production.plan.line', 'plan_id', string='Production Lines')
    material_ids = fields.One2many('ecs.production.material', 'plan_id', string='Raw Materials')
    temperature_ids = fields.One2many('ecs.temperature.log', 'plan_id', string='Production QC')
    hygiene_ids = fields.One2many('ecs.hygiene.check', 'plan_id', string='Hygiene Checklist')
    variance_pct = fields.Float(string='Allowance %', default=lambda self: self.env.company.ecs_variance_pct)
    total_meals = fields.Integer(compute='_compute_totals', store=True)
    forecast_count = fields.Integer(compute='_compute_forecast_count', string='Unconfirmed Mandates')
    held_orders = fields.Char(readonly=True, string='Advance Pending',
                              help='Orders on this plan whose advance is not paid yet. They are planned and '
                                   'bought for; releasing the plan asks the Operations Manager for a reason.')
    production_ids = fields.Many2many('mrp.production', string='Manufacturing Orders', copy=False)
    purchase_ids = fields.Many2many('purchase.order', string='Purchase Requests', copy=False)
    mo_count = fields.Integer(compute='_compute_doc_counts')
    po_count = fields.Integer(compute='_compute_doc_counts')
    shortfall_count = fields.Integer(compute='_compute_doc_counts')


    @api.depends('mandate_ids.qty', 'mandate_ids.state')
    def _compute_totals(self):
        for plan in self:
            plan.total_meals = sum(plan.mandate_ids.filtered(lambda m: m.state != 'cancelled').mapped('qty'))

    def _compute_forecast_count(self):
        for plan in self:
            plan.forecast_count = self.env['ecs.mandate'].search_count([
                ('company_id', '=', plan.company_id.id), ('date', '=', plan.date), ('state', '=', 'forecast')])

    def _compute_doc_counts(self):
        for plan in self:
            plan.mo_count = len(plan.production_ids)
            plan.po_count = len(plan.purchase_ids)
            plan.shortfall_count = len(plan.material_ids.filtered(lambda m: m.to_buy > 0))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('ecs.production.plan') or _('New')
        plans = super().create(vals_list)
        for plan in plans:
            plan._ecs_seed_hygiene()
        return plans

    def _ecs_seed_hygiene(self):
        self.ensure_one()
        templates = self.env['ecs.hygiene.template'].search([
            '|', ('company_id', '=', False), ('company_id', '=', self.company_id.id)])
        self.env['ecs.hygiene.check'].create([{'plan_id': self.id, 'name': t.name, 'sequence': t.sequence}
                                              for t in templates])

    # ------------------------------------------------------------------ build
    def _ecs_mandates(self):
        self.ensure_one()
        return self.env['ecs.mandate'].search([
            ('company_id', '=', self.company_id.id), ('date', '=', self.date),
            ('state', 'in', ('forecast', 'confirmed', 'planned'))])

    @staticmethod
    def _ecs_menu_lines(order, mandate):
        """The order's offered dishes for that meal on that day of the menu cycle."""
        day_of = mandate.date
        lines = order.esg_cat_offered_line_ids.filtered(
            lambda l: (not l.valid_from or l.valid_from <= day_of) and (not l.valid_to or l.valid_to >= day_of))
        if mandate.meal == 'event':
            return lines.filtered('dish_id')
        lines = lines.filtered(lambda l: l.meal == mandate.meal and l.dish_id)
        if not lines:
            return lines
        start = order.esg_expected_start_date or order.date_order.date()
        if order.esg_cat_cycle_pattern == 'weeks':
            # Menu weeks follow the month: weeks 1, 3 serve menu week 1 and 2, 4 week 2 (2-week rotation);
            # a fifth week of the month serves menu week 5. Days 1-7 of a menu week are Monday-Sunday.
            length = order.esg_cat_cycle_id.length or ((max(lines.mapped('day') or [1]) - 1) // 7 + 1)
            week = menu_week_for(length, mandate.date)
            day = (week - 1) * 7 + mandate.date.weekday() + 1
        else:
            cycle = max(lines.mapped('day') or [1]) or 1
            day = ((mandate.date - start).days % cycle) + 1
        todays = lines.filtered(lambda l: l.day == day)
        if not todays and order.esg_cat_cycle_pattern == 'weeks':
            # A week not planned yet falls back to the same weekday of week 1.
            todays = lines.filtered(lambda l: l.day == (day - 1) % 7 + 1)
        return todays or lines.filtered(lambda l: l.day == 1)

    def action_compute(self):
        for plan in self:
            if plan.state != 'draft':
                raise UserError(_('Only a draft plan can be recomputed.'))
            mandates = plan._ecs_mandates()
            # Orders awaiting their advance are planned too (procurement must not wait for Finance);
            # they are listed as advance pending and releasing the plan asks for a reason.
            held = mandates.filtered(lambda m: m.order_id.esg_advance_blocked)
            plan.mandate_ids.filtered(lambda m: m.state in ('forecast', 'confirmed')).write({'plan_id': False})
            mandates.write({'plan_id': plan.id})
            plan.held_orders = ', '.join(sorted(set(held.mapped('order_id.name')))) or False
            factor = 1 + (plan.variance_pct or 0.0) / 100.0
            buckets = defaultdict(lambda: {'qty': 0, 'sites': defaultdict(int)})
            for mandate in mandates.filtered(lambda m: m.qty > 0):
                dishes = self._ecs_dishes_for(mandate.order_id, mandate) \
                    if hasattr(self, '_ecs_dishes_for') else \
                    [(line.dish_id, 1.0) for line in self._ecs_menu_lines(mandate.order_id, mandate)]
                keys = [((mandate.meal, dish.id), portions) for dish, portions in dishes] or [((mandate.meal, False), 1.0)]
                for key, portions in keys:
                    qty = int(round(mandate.qty * portions))
                    buckets[key]['qty'] += qty
                    buckets[key]['sites'][mandate.site_name] += qty
            plan.line_ids.unlink()
            vals = []
            Dish = self.env['esg.catering.dish']
            for (meal, dish_id), data in sorted(buckets.items(), key=lambda kv: (ecs_meal_order(self.env).get(kv[0][0], 99),
                                                                                    kv[0][1] or 0)):
                dish = Dish.browse(dish_id)
                planned = int(math.ceil(data['qty'] * factor))
                vals.append({
                    'plan_id': plan.id,
                    'meal': meal,
                    'dish_id': dish_id,
                    'name': dish.name or _('%s (no menu on order)', dict(ecs_meals(self.env))[meal]),
                    'mandate_qty': data['qty'],
                    'plan_qty': planned,
                    'sites': ' · '.join('%s %s' % (site, qty) for site, qty in sorted(data['sites'].items())),
                })
            self.env['ecs.production.plan.line'].create(vals)
            plan._ecs_compute_materials()
            plan._ecs_seed_temperatures()
        return True

    def _ecs_seed_temperatures(self):
        self.ensure_one()
        existing = set(self.temperature_ids.mapped('item'))
        vals = []
        for line in self.line_ids.filtered(lambda l: l.dish_id and l.name not in existing):
            vals.append({'plan_id': self.id, 'item': line.name, 'check_type': 'cook'
                         if line.hold_type != 'cold' else 'cold'})
        if vals:
            self.env['ecs.temperature.log'].create(vals)

    def _ecs_compute_materials(self):
        self.ensure_one()
        self.material_ids.filtered(lambda m: not m.purchase_line_id).unlink()
        need = defaultdict(float)
        lines = self.line_ids.filtered('product_id')
        boms = self.env['mrp.bom']._bom_find(lines.mapped('product_id'), company_id=self.company_id.id,
                                            bom_type='normal')
        for line in lines:
            bom = boms.get(line.product_id)
            if not bom:
                continue
            factor = line.product_id.uom_id._compute_quantity(line.plan_qty, bom.product_uom_id) / bom.product_qty
            _boms, exploded = bom.explode(line.product_id, factor)
            for bom_line, data in exploded:
                product = bom_line.product_id
                if product.type != 'consu':
                    continue
                need[product] += bom_line.product_uom_id._compute_quantity(data['qty'], product.uom_id)
        vals = []
        for product, qty in need.items():
            product = product.with_company(self.company_id)
            seller = product.seller_ids.filtered(
                lambda s: not s.company_id or s.company_id == self.company_id)[:1]
            vals.append({
                'plan_id': self.id,
                'product_id': product.id,
                'required_qty': qty,
                'on_hand_qty': product.qty_available,
                'incoming_qty': product.incoming_qty,
                'vendor_id': seller.partner_id.id,
                'last_price': seller.price or product.standard_price,
            })
        self.env['ecs.production.material'].create(vals)

    # ------------------------------------------------------------------ actions
    def action_release(self):
        for plan in self:
            if not plan.line_ids:
                raise UserError(_('Compute the plan before releasing it to the kitchen.'))
            plan.mandate_ids.filtered(lambda m: m.state in ('forecast', 'confirmed')).with_context(
                ecs_mandate_system=True).write({'state': 'planned'})
            plan.state = 'released'
        return True

    def action_done(self):
        self.write({'state': 'done'})
        return True

    def action_reset_draft(self):
        for plan in self:
            plan.mandate_ids.filtered(lambda m: m.state == 'planned').with_context(
                ecs_mandate_system=True).write({'state': 'confirmed'})
            plan.state = 'draft'
        return True

    @api.model
    def _ecs_check_warehouse_company(self, companies, code='incoming'):
        for company in companies:
            if not self.env['stock.picking.type'].search_count([
                    ('code', '=', code), ('company_id', '=', company.id)]):
                raise UserError(_(
                    '%s has no warehouse (central kitchen) yet. Create one in Inventory > '
                    'Configuration > Warehouses, then try again.', company.name))

    def _ecs_check_warehouse(self, code):
        """MOs and purchases need the company's central-kitchen warehouse."""
        for plan in self:
            if not self.env['stock.picking.type'].search_count([
                    ('code', '=', code), ('company_id', '=', plan.company_id.id)]):
                raise UserError(_(
                    '%s has no warehouse (central kitchen) yet. Create one in Inventory > '
                    'Configuration > Warehouses, then try again.', plan.company_id.name))

    def action_create_manufacturing_orders(self):
        Production = self.env['mrp.production']
        self._ecs_check_warehouse('mrp_operation')
        for plan in self:
            lines = plan.line_ids.filtered(lambda l: l.product_id and not l.production_id)
            boms = self.env['mrp.bom']._bom_find(lines.mapped('product_id'), company_id=plan.company_id.id,
                                                bom_type='normal')
            start = local_to_utc(plan.company_id, plan.date, 4.0)
            for line in lines:
                bom = boms.get(line.product_id)
                if not bom:
                    continue
                vals = {
                    'product_id': line.product_id.id,
                    'product_qty': line.plan_qty,
                    'product_uom_id': line.product_id.uom_id.id,
                    'bom_id': bom.id,
                    'company_id': plan.company_id.id,
                    'date_start': start,
                    'origin': plan.name,
                }
                manu_type = plan.kitchen_id.warehouse_id.manu_type_id if 'kitchen_id' in plan._fields else False
                if manu_type:
                    vals['picking_type_id'] = manu_type.id
                production = Production.create(vals)
                production._ecs_apply_yield()
                line.production_id = production
                plan.production_ids = [(4, production.id)]
            if not plan.line_ids.filtered('production_id'):
                raise UserError(_('No dish on this plan has a production product with a bill of materials. '
                                  'Set them on Catering Dishes (Production Product).'))
        return self.action_view_productions()

    def action_create_purchase_requests(self):
        self._ecs_check_warehouse('incoming')
        for plan in self:
            short = plan.material_ids.filtered(lambda m: m.to_buy > 0 and not m.purchase_line_id)
            if not short:
                raise UserError(_('Nothing to buy: stock and open orders cover this plan.'))
            no_vendor = short.filtered(lambda m: not m.vendor_id)
            if no_vendor and not self.env.context.get('ecs_partial_purchase'):
                raise UserError(_('Set a vendor on these products first: %s',
                                  ', '.join(no_vendor.mapped('product_id.display_name'))))
            # Automatic preparation buys what it can; products without a vendor are reported separately.
            short -= no_vendor
            if not short:
                raise UserError(_('Set a vendor on these products first: %s',
                                  ', '.join(no_vendor.mapped('product_id.display_name'))))
            when = local_to_utc(plan.company_id, plan.date - timedelta(days=1), 10.0)
            for vendor, materials in short.grouped('vendor_id').items():
                order = self.env['purchase.order'].create({
                    'partner_id': vendor.id,
                    'company_id': plan.company_id.id,
                    'origin': plan.name,
                    'date_planned': when,
                    'order_line': [(0, 0, {
                        'product_id': material.product_id.id,
                        'product_qty': material.to_buy,
                        'product_uom_id': material.product_id.uom_id.id,
                        'date_planned': when,
                    }) for material in materials],
                })
                lines_by_product = {line.product_id: line for line in order.order_line}
                for material in materials:
                    material.purchase_line_id = lines_by_product.get(material.product_id)
                plan.purchase_ids = [(4, order.id)]
        return self.action_view_purchases()

    def action_view_productions(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Manufacturing Orders'), 'res_model': 'mrp.production',
                'view_mode': 'list,form', 'domain': [('id', 'in', self.production_ids.ids)]}

    def action_view_purchases(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Purchase Requests'), 'res_model': 'purchase.order',
                'view_mode': 'list,form', 'domain': [('id', 'in', self.purchase_ids.ids)]}

    def action_view_mandates(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Mandates'), 'res_model': 'ecs.mandate',
                'view_mode': 'list,form', 'domain': [('plan_id', '=', self.id)]}

    def action_create_delivery_notes(self):
        self.ensure_one()
        return self.mandate_ids.filtered(lambda m: not m.delivery_note_id).action_create_delivery_notes()


class EcsProductionPlanLine(models.Model):
    _name = 'ecs.production.plan.line'
    _description = 'Production Plan Line'
    _order = 'meal_sequence, id'

    plan_id = fields.Many2one('ecs.production.plan', required=True, ondelete='cascade', index=True)
    meal = fields.Selection(selection=ecs_meal_selection, required=True)
    meal_sequence = fields.Integer(compute='_compute_meal_sequence', store=True)
    dish_id = fields.Many2one('esg.catering.dish', string='Dish')
    name = fields.Char(string='Item', required=True)
    product_id = fields.Many2one(related='dish_id.ecs_product_id', string='Production Product')
    mandate_qty = fields.Integer(string='Mandate', readonly=True)
    plan_qty = fields.Integer(string='To Cook', help='Mandate plus the allowance. The production '
                                                    'manager can change it while the plan is a draft.')
    portions_per_pan = fields.Integer(compute='_compute_portions_per_pan', string='Portions / Pan')
    pan_size = fields.Char(related='dish_id.ecs_pan_size')
    pans = fields.Integer(compute='_compute_pans')
    hold_type = fields.Selection(HOLD_TYPES, related='dish_id.ecs_hold_type')
    sites = fields.Char(string='Split to Sites', readonly=True)
    production_id = fields.Many2one('mrp.production', string='MO', readonly=True, copy=False)

    @api.depends('meal')
    def _compute_meal_sequence(self):
        for line in self:
            line.meal_sequence = ecs_meal_order(self.env).get(line.meal, 99)

    @api.depends('dish_id.ecs_portions_per_pan', 'dish_id.ecs_product_id')
    def _compute_portions_per_pan(self):
        for line in self:
            dish = line.dish_id
            line.portions_per_pan = dish.ecs_portions_per_pan or int(dish.ecs_recipe_yield or 0)

    @api.depends('plan_qty', 'portions_per_pan')
    def _compute_pans(self):
        for line in self:
            line.pans = int(math.ceil(line.plan_qty / line.portions_per_pan)) if line.portions_per_pan else 0


class EcsProductionMaterial(models.Model):
    _name = 'ecs.production.material'
    _description = 'Raw Material Requirement'
    _order = 'plan_id, product_id'

    plan_id = fields.Many2one('ecs.production.plan', required=True, ondelete='cascade', index=True)
    date = fields.Date(related='plan_id.date', store=True)
    company_id = fields.Many2one(related='plan_id.company_id', store=True)
    product_id = fields.Many2one('product.product', required=True)
    uom_id = fields.Many2one(related='product_id.uom_id')
    required_qty = fields.Float(string='Needed', digits='Product Unit')
    on_hand_qty = fields.Float(string='On Hand', digits='Product Unit')
    incoming_qty = fields.Float(string='Open PO', digits='Product Unit')
    to_buy = fields.Float(compute='_compute_to_buy', store=True, digits='Product Unit')
    vendor_id = fields.Many2one('res.partner', string='Vendor')
    last_price = fields.Float(string='Last Price', digits='Product Price')
    purchase_line_id = fields.Many2one('purchase.order.line', readonly=True, copy=False)
    purchase_id = fields.Many2one(related='purchase_line_id.order_id', string='Purchase')

    @api.depends('required_qty', 'on_hand_qty', 'incoming_qty')
    def _compute_to_buy(self):
        for material in self:
            material.to_buy = max(0.0, material.required_qty - material.on_hand_qty - material.incoming_qty)


class EcsHygieneCheck(models.Model):
    _name = 'ecs.hygiene.check'
    _description = 'Hygiene Check'
    _order = 'sequence, id'

    plan_id = fields.Many2one('ecs.production.plan', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(required=True)
    done = fields.Boolean()
    done_by_id = fields.Many2one('res.users', readonly=True)
    done_at = fields.Datetime(readonly=True)

    def write(self, vals):
        if vals.get('done'):
            vals.update(done_by_id=self.env.uid, done_at=fields.Datetime.now())
        return super().write(vals)
