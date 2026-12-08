"""Sub-recipes: gravies, sauces, pastes made in bulk and stored, used inside dishes.

A sub-recipe is a stock product with its own (normal) bill of materials, used as a component of a dish's
recipe. The dish's MO consumes it from stock; a separate MO makes it in bulk. Planning therefore:

* costs a dish through every level (the sub-recipe's ingredients, not its product cost);
* forecasts and buys raw materials through every level;
* on a production plan, makes the sub-recipes the day's MOs need beyond what is in stock (one bulk MO per
  sub-recipe, started before the dishes), and buys their ingredients.
A kitchen may also make a sub-recipe on its own (a normal MO); what it puts in stock is used first.
"""
from collections import defaultdict

from odoo import _, api, fields, models

from .common import local_to_utc


class MrpBomSubRecipe(models.Model):
    _inherit = 'mrp.bom'

    def _ecs_sub_bom(self, product, company):
        if not product or product.type != 'consu':
            return False
        return self.env['mrp.bom']._bom_find(product, company_id=company.id, bom_type='normal').get(product)

    def _ecs_explode_deep(self, product, quantity, _depth=0):
        """Like explode(), but goes through sub-recipes down to raw materials.

        Returns (boms, [(bom_line, data)]) with data['qty'] in the bom line's unit, as explode() does. A
        sub-recipe line is replaced by its own ingredients, scaled to the quantity needed and to the sub-recipe's
        usable yield."""
        self.ensure_one()
        boms, lines = self.explode(product, quantity)
        if _depth >= 4:
            return boms, lines
        company = self.company_id or self.env.company
        result = []
        for bom_line, data in lines:
            component = bom_line.product_id
            sub = self._ecs_sub_bom(component, company) if component != product else False
            if not sub or sub == self:
                result.append((bom_line, data))
                continue
            qty = bom_line.product_uom_id._compute_quantity(data['qty'], sub.product_uom_id)
            qty = qty * 100.0 / (component.product_tmpl_id.ecs_yield_pct or 100.0)
            _sub_boms, sub_lines = sub._ecs_explode_deep(component, qty / sub.product_qty, _depth + 1)
            for sub_line, sub_data in sub_lines:
                result.append((sub_line, dict(sub_data, ecs_via=component.id)))
        return boms, result


class ProductTemplateSubRecipe(models.Model):
    _inherit = 'product.template'

    ecs_is_sub_recipe = fields.Boolean(compute='_compute_ecs_is_sub_recipe', string='Sub-recipe',
                                       help='Has its own recipe and is used inside other recipes (made in bulk '
                                            'and stored).')

    def _compute_ecs_is_sub_recipe(self):
        Line = self.env['mrp.bom.line'].sudo()
        for tmpl in self:
            tmpl.ecs_is_sub_recipe = bool(tmpl.id and tmpl.bom_ids.filtered(lambda b: b.type == 'normal') and
                                          Line.search_count([('product_tmpl_id', '=', tmpl.id)], limit=1))


class ProductProductSubRecipe(models.Model):
    _inherit = 'product.product'

    def _ecs_unit_cost(self, company=None, _depth=0):
        """Cost of one unit: a sub-recipe from its own recipe (ingredients / yield), else the product cost."""
        self.ensure_one()
        company = company or self.env.company
        bom = self.env['mrp.bom']._ecs_sub_bom(self, company) if _depth < 4 else False
        if not bom:
            return self.standard_price
        batches = self.uom_id._compute_quantity(1.0, bom.product_uom_id) / bom.product_qty
        _boms, lines = bom.explode(self, batches)
        cost = 0.0
        for bom_line, data in lines:
            raw = bom_line.product_id
            if raw.type != 'consu' or raw == self:
                continue
            net = bom_line.product_uom_id._compute_quantity(data['qty'], raw.uom_id)
            gross = net * 100.0 / (raw.product_tmpl_id.ecs_yield_pct or 100.0)
            cost += gross * raw._ecs_unit_cost(company, _depth + 1)
        return cost * 100.0 / (self.product_tmpl_id.ecs_yield_pct or 100.0)


class MrpProductionPrep(models.Model):
    _inherit = 'mrp.production'

    ecs_prep_plan_id = fields.Many2one('ecs.production.plan', string='Sub-recipe For Plan', readonly=True,
                                       copy=False, index=True,
                                       help='Bulk preparation of a sub-recipe that this production plan needs.')


class EcsProductionPlanSubRecipe(models.Model):
    _inherit = 'ecs.production.plan'

    prep_count = fields.Integer(compute='_compute_prep_count', string='Sub-recipes to Prepare')

    def _compute_prep_count(self):
        Production = self.env['mrp.production']
        for plan in self:
            plan.prep_count = Production.search_count([('ecs_prep_plan_id', '=', plan.id)]) if plan.id else 0

    def action_view_preps(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Sub-recipes to prepare'), 'res_model': 'mrp.production',
                'view_mode': 'list,form', 'domain': [('ecs_prep_plan_id', '=', self.id)]}

    def _ecs_compute_materials(self):
        """Raw materials through sub-recipes, net of the sub-recipes already in stock."""
        self.ensure_one()
        self.material_ids.filtered(lambda m: not m.purchase_line_id).unlink()
        Bom = self.env['mrp.bom']
        need = defaultdict(float)
        sub_need = defaultdict(float)
        lines = self.line_ids.filtered('product_id')
        boms = Bom._bom_find(lines.mapped('product_id'), company_id=self.company_id.id, bom_type='normal')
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
                qty = bom_line.product_uom_id._compute_quantity(data['qty'], product.uom_id)
                if Bom._ecs_sub_bom(product, self.company_id):
                    sub_need[product] += qty
                else:
                    need[product] += qty
        stock = self._ecs_stock_location()
        for sub, qty in sub_need.items():
            have = sub.with_context(location=stock.id).qty_available if stock else sub.qty_available
            short = max(qty - max(have, 0.0), 0.0)
            if short <= 0:
                continue
            sub_bom = Bom._ecs_sub_bom(sub, self.company_id)
            qty_bom = sub.uom_id._compute_quantity(short, sub_bom.product_uom_id) * 100.0 / (
                sub.product_tmpl_id.ecs_yield_pct or 100.0)
            _b, exploded = sub_bom._ecs_explode_deep(sub, qty_bom / sub_bom.product_qty)
            for bom_line, data in exploded:
                product = bom_line.product_id
                if product.type == 'consu':
                    need[product] += bom_line.product_uom_id._compute_quantity(data['qty'], product.uom_id)
        vals = []
        for product, qty in need.items():
            product = product.with_company(self.company_id)
            seller = product.seller_ids.filtered(
                lambda s: not s.company_id or s.company_id == self.company_id)[:1]
            vals.append({
                'plan_id': self.id, 'product_id': product.id, 'required_qty': qty,
                'on_hand_qty': product.qty_available, 'incoming_qty': product.incoming_qty,
                'vendor_id': seller.partner_id.id, 'last_price': seller.price or product.standard_price,
            })
        self.env['ecs.production.material'].create(vals)

    def _ecs_stock_location(self):
        self.ensure_one()
        warehouse = self.kitchen_id.warehouse_id if 'kitchen_id' in self._fields else False
        return warehouse.lot_stock_id if warehouse else self.env['stock.location']

    def action_create_manufacturing_orders(self):
        result = super().action_create_manufacturing_orders()
        self._ecs_create_prep_orders()
        return result

    def _ecs_create_prep_orders(self):
        """One bulk MO per sub-recipe the plan's MOs need beyond stock (and beyond preps already planned)."""
        Bom = self.env['mrp.bom']
        Production = self.env['mrp.production']
        for plan in self:
            stock = plan._ecs_stock_location()
            manu_type = plan.kitchen_id.warehouse_id.manu_type_id if 'kitchen_id' in plan._fields else False
            start = local_to_utc(plan.company_id, plan.date, 2.0)
            for _level in range(3):
                demand = defaultdict(float)
                consumers = plan.production_ids | Production.search([('ecs_prep_plan_id', '=', plan.id)])
                for mo in consumers.filtered(lambda p: p.state != 'cancel'):
                    for move in mo.move_raw_ids.filtered(lambda m: m.state not in ('done', 'cancel')):
                        if Bom._ecs_sub_bom(move.product_id, plan.company_id):
                            demand[move.product_id] += move.product_uom._compute_quantity(
                                move.product_uom_qty, move.product_id.uom_id)
                created = False
                for sub, qty in demand.items():
                    planned = sum(Production.search([('ecs_prep_plan_id', '=', plan.id),
                                                     ('product_id', '=', sub.id),
                                                     ('state', '!=', 'cancel')]).mapped('product_qty'))
                    have = sub.with_context(location=stock.id).qty_available if stock else sub.qty_available
                    short = qty - max(have, 0.0) - planned
                    if short <= 0.0001:
                        continue
                    sub_bom = Bom._ecs_sub_bom(sub, plan.company_id)
                    vals = {'product_id': sub.id, 'product_qty': round(short, 3), 'product_uom_id': sub.uom_id.id,
                            'bom_id': sub_bom.id, 'company_id': plan.company_id.id, 'date_start': start,
                            'origin': _('%s · sub-recipe', plan.name), 'ecs_prep_plan_id': plan.id}
                    if manu_type:
                        vals['picking_type_id'] = manu_type.id
                    prep = Production.create(vals)
                    prep._ecs_apply_yield()
                    plan.message_post(body=_('Sub-recipe to prepare first: %(qty)s %(uom)s %(sub)s (%(mo)s).',
                                             qty=round(short, 3), uom=sub.uom_id.name, sub=sub.display_name,
                                             mo=prep.name))
                    created = True
                if not created:
                    break
        return True
