"""Every catering dish has a production product; its bill of materials is the recipe."""
from odoo import _, api, fields, models


class EsgCateringDishProduct(models.Model):
    _inherit = 'esg.catering.dish'

    ecs_bom_id = fields.Many2one('mrp.bom', string='Recipe', compute='_compute_ecs_recipe')
    ecs_recipe_yield = fields.Float(string='Recipe Yields (portions)', compute='_compute_ecs_recipe',
                                    help='Portions one batch of the recipe makes, e.g. one pan.')
    ecs_cost_per_portion = fields.Float(
        string='Food Cost / Portion', compute='_compute_ecs_recipe', digits='Product Price',
        help='Ingredients of the recipe at their current cost, divided by the portions it yields.')
    ecs_currency_id = fields.Many2one(related='company_id.currency_id', string='Currency')
    ecs_category_id = fields.Many2one(related='ecs_product_id.categ_id', string='Product Category')

    @api.depends('ecs_product_id')
    def _compute_ecs_recipe(self):
        products = self.mapped('ecs_product_id')
        boms = self.env['mrp.bom']._bom_find(products, bom_type='normal') if products else {}
        for dish in self:
            bom = boms.get(dish.ecs_product_id) if dish.ecs_product_id else False
            dish.ecs_bom_id = bom or False
            if not bom:
                dish.ecs_recipe_yield = 0.0
                dish.ecs_cost_per_portion = 0.0
                continue
            portions = bom.product_uom_id._compute_quantity(bom.product_qty, dish.ecs_product_id.uom_id) or 1.0
            cost = 0.0
            for line in bom.bom_line_ids:
                qty = line.product_uom_id._compute_quantity(line.product_qty, line.product_id.uom_id)
                cost += qty * line.product_id.standard_price
            dish.ecs_recipe_yield = portions
            dish.ecs_cost_per_portion = cost / portions

    # ------------------------------------------------------------------ product sync
    def _ecs_category(self):
        """Dishes / <Course>, created on first use."""
        self.ensure_one()
        Category = self.env['product.category'].sudo()
        root = Category.search([('name', '=', 'Dishes'), ('parent_id', '=', False)], limit=1) \
            or Category.create({'name': 'Dishes'})
        if not self.course_id:
            return root
        return Category.search([('name', '=', self.course_id.name), ('parent_id', '=', root.id)], limit=1) \
            or Category.create({'name': self.course_id.name, 'parent_id': root.id})

    def _ecs_wants_product(self):
        self.ensure_one()
        company = self.company_id or self.env.company
        return company.ecs_delivery_enabled

    def _ecs_ensure_product(self):
        Product = self.env['product.product'].sudo()
        for dish in self:
            if not dish._ecs_wants_product():
                continue
            category = dish._ecs_category()
            if dish.ecs_product_id:
                updates = {}
                if dish.ecs_product_id.categ_id != category:
                    updates['categ_id'] = category.id
                if dish.ecs_product_id.name != dish.name and not dish.ecs_product_id.name.endswith('— portion'):
                    updates['name'] = dish.name
                if updates:
                    dish.ecs_product_id.write(updates)
                continue
            dish.ecs_product_id = Product.create({
                'name': dish.name,
                'type': 'consu',
                'categ_id': category.id,
                'sale_ok': False,
                'purchase_ok': False,
                'company_id': (dish.company_id or self.env.company).id,
                'description': _('Production product of catering dish %s.', dish.name),
            })

    @api.model_create_multi
    def create(self, vals_list):
        dishes = super().create(vals_list)
        dishes._ecs_ensure_product()
        return dishes

    def write(self, vals):
        res = super().write(vals)
        if {'name', 'course_id', 'company_id'} & set(vals):
            self._ecs_ensure_product()
        return res

    def action_ecs_create_products(self):
        self._ecs_ensure_product()
        return True

    def action_ecs_open_recipe(self):
        """Open the recipe (BoM); start one for the dish if it has none."""
        self.ensure_one()
        self._ecs_ensure_product()
        product = self.ecs_product_id
        if self.ecs_bom_id:
            return {'type': 'ir.actions.act_window', 'res_model': 'mrp.bom', 'res_id': self.ecs_bom_id.id,
                    'views': [(False, 'form')], 'name': _('Recipe: %s', self.name)}
        return {
            'type': 'ir.actions.act_window', 'res_model': 'mrp.bom', 'views': [(False, 'form')],
            'name': _('New recipe: %s', self.name),
            'context': {
                'default_product_tmpl_id': product.product_tmpl_id.id,
                'default_product_id': product.id,
                'default_product_qty': self.ecs_portions_per_pan or 1,
                'default_product_uom_id': product.uom_id.id,
                'default_type': 'normal',
                'default_company_id': (self.company_id or self.env.company).id,
            },
        }


class EsgCateringMenuLineCost(models.Model):
    _inherit = 'esg.catering.menu.line'

    ecs_cost_per_portion = fields.Float(related='dish_id.ecs_cost_per_portion', string='Food Cost / Portion')
    ecs_has_recipe = fields.Boolean(compute='_compute_ecs_has_recipe', string='Recipe')

    def _compute_ecs_has_recipe(self):
        for line in self:
            line.ecs_has_recipe = bool(line.dish_id.ecs_bom_id)


class MrpBomDishYield(models.Model):
    """A recipe's yield is the dish's portions per pan."""
    _inherit = 'mrp.bom'

    @api.model_create_multi
    def create(self, vals_list):
        boms = super().create(vals_list)
        boms._ecs_sync_dish_yield()
        return boms

    def write(self, vals):
        res = super().write(vals)
        if {'product_qty', 'product_tmpl_id', 'product_id'} & set(vals):
            self._ecs_sync_dish_yield()
        return res

    def _ecs_sync_dish_yield(self):
        Dish = self.env['esg.catering.dish'].sudo()
        for bom in self:
            products = bom.product_id or bom.product_tmpl_id.product_variant_ids
            dishes = Dish.search([('ecs_product_id', 'in', products.ids)])
            if dishes and bom.product_qty and bom.product_qty != 1:
                dishes.write({'ecs_portions_per_pan': int(round(bom.product_qty))})
