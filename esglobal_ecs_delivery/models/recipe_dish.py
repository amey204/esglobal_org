"""Recipe sheet by dish: one row per dish (its recipe / BOM) with the ingredients as tags.

Open a dish to adjust its planned quantities (one by one, or scale the whole dish by a percentage),
remove or add an ingredient; the arrow opens the dish's bill of materials.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class EcsOrderPlanningDish(models.Model):
    _name = 'ecs.order.planning.dish'
    _description = 'Order Planning Recipe by Dish'
    _order = 'dish_product_id'

    planning_id = fields.Many2one('ecs.order.planning', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='planning_id.company_id', store=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    state = fields.Selection(related='planning_id.state')
    dish_product_id = fields.Many2one('product.product', string='Dish', required=True)
    line_ids = fields.One2many('ecs.order.planning.recipe', 'dish_row_id', string='Ingredients')
    ingredient_ids = fields.Many2many('product.product', compute='_compute_summary', string='Ingredients ')
    ingredient_count = fields.Integer(compute='_compute_summary', string='Items')
    changes = fields.Integer(compute='_compute_summary', string='Changes')
    cost = fields.Monetary(compute='_compute_summary', string='Cost',
                           help='Ingredient cost of the planned quantities (per head for contracts).')
    basis = fields.Char(compute='_compute_summary', string='Per')
    bom_id = fields.Many2one('mrp.bom', compute='_compute_summary', string='Recipe (BOM)')
    scale_pct = fields.Float(string='Scale all by %', default=100.0,
                             help='Planned quantity of every ingredient = recipe quantity x this percentage.')

    _dish_unique = models.Constraint('UNIQUE(planning_id, dish_product_id)', 'One row per dish.')

    @api.depends('line_ids.qty', 'line_ids.removed', 'line_ids.change', 'line_ids.product_id', 'dish_product_id')
    def _compute_summary(self):
        Bom = self.env['mrp.bom']
        for row in self:
            live = row.line_ids.filtered(lambda l: not l.removed)
            row.ingredient_ids = live.product_id
            row.ingredient_count = len(live)
            row.changes = len(row.line_ids.filtered(lambda l: l.change != 'std'))
            row.cost = sum(l.qty * l.product_id._ecs_unit_cost(row.company_id) for l in live)
            row.basis = _('head') if row.planning_id.kind != 'event' else _('event')
            row.bom_id = Bom._bom_find(row.dish_product_id, company_id=row.company_id.id,
                                       bom_type='normal').get(row.dish_product_id) if row.dish_product_id else False

    def _check_open(self):
        if self.filtered(lambda r: r.planning_id.state not in ('new', 'planning')):
            raise UserError(_('Reopen planning to change the recipes.'))

    def action_open_bom(self):
        self.ensure_one()
        if not self.bom_id:
            raise UserError(_('%s has no recipe (bill of materials) yet.', self.dish_product_id.display_name))
        return {'type': 'ir.actions.act_window', 'res_model': 'mrp.bom', 'res_id': self.bom_id.id,
                'view_mode': 'form', 'target': 'new', 'name': self.bom_id.display_name}

    def action_open_dish(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form',
                'target': 'new', 'name': self.dish_product_id.display_name}

    def action_apply_scale(self):
        self._check_open()
        for row in self:
            factor = (row.scale_pct or 0.0) / 100.0
            for line in row.line_ids.filtered(lambda l: l.std_qty and not l.removed):
                line.qty = line.std_qty * factor
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form',
                'target': 'new', 'name': self.dish_product_id.display_name}

    def action_reset_recipe(self):
        self._check_open()
        for row in self:
            row.line_ids.filtered(lambda l: not l.std_qty).unlink()
            for line in row.line_ids:
                line.write({'qty': line.std_qty, 'removed': False})
            row.scale_pct = 100.0
        return True


class EcsOrderPlanningRecipeRow(models.Model):
    _inherit = 'ecs.order.planning.recipe'

    dish_row_id = fields.Many2one('ecs.order.planning.dish', string='Dish Row', ondelete='cascade', index=True)

    @api.model_create_multi
    def create(self, vals_list):
        Row = self.env['ecs.order.planning.dish'].sudo()
        for vals in vals_list:
            if vals.get('dish_row_id') and not vals.get('dish_product_id'):
                row = Row.browse(vals['dish_row_id'])
                vals['dish_product_id'] = row.dish_product_id.id
                vals.setdefault('planning_id', row.planning_id.id)
            if vals.get('dish_row_id') and not vals.get('planning_id'):
                vals['planning_id'] = Row.browse(vals['dish_row_id']).planning_id.id
        lines = super().create(vals_list)
        lines.filtered(lambda l: not l.dish_row_id)._ecs_link_rows()
        return lines

    def _ecs_link_rows(self):
        Row = self.env['ecs.order.planning.dish'].sudo()
        for line in self:
            row = Row.search([('planning_id', '=', line.planning_id.id),
                              ('dish_product_id', '=', line.dish_product_id.id)], limit=1) or \
                Row.create({'planning_id': line.planning_id.id, 'dish_product_id': line.dish_product_id.id})
            line.with_context(ecs_recipe_system=True).dish_row_id = row


class EcsOrderPlanningDishRows(models.Model):
    _inherit = 'ecs.order.planning'

    dish_row_ids = fields.One2many('ecs.order.planning.dish', 'planning_id', string='Recipes by Dish')

    def action_load_recipes(self):
        result = super().action_load_recipes()
        self._ecs_sync_dish_rows()
        return result

    def _ecs_sync_dish_rows(self):
        for sheet in self:
            sheet.recipe_line_ids.filtered(lambda l: not l.dish_row_id)._ecs_link_rows()
            sheet.dish_row_ids.filtered(lambda r: not r.line_ids).unlink()

    @api.model
    def _ecs_sync_all_dish_rows(self):
        self.sudo().search([('recipe_line_ids', '!=', False)])._ecs_sync_dish_rows()
        return True
