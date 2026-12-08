"""Combos, menu replacements and ingredient alternatives.

* A combo is a dish made of other dishes (e.g. Labour lunch combo = biryani + dal +
  salad + raita). On a menu it plans and buys as its component dishes.
* A menu replacement swaps one dish for another on an order's menu for a period
  (dish unavailable, client request) after operations approval.
* An ingredient alternative lets the kitchen use another raw material (e.g. frozen
  instead of fresh chicken) for a period after GM approval; purchasing and
  manufacturing orders switch to it at the agreed conversion factor.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .common import ecs_meal_selection

APPROVAL_STATES = [('draft', 'Draft'), ('to_approve', 'Waiting Approval'), ('approved', 'Approved'),
                   ('refused', 'Refused'), ('cancelled', 'Cancelled')]


class EsgCateringDishCombo(models.Model):
    _inherit = 'esg.catering.dish'

    ecs_is_combo = fields.Boolean(string='Combo',
                                  help='A set of dishes sold and served together; planned as its components.')
    ecs_combo_line_ids = fields.One2many('ecs.combo.line', 'combo_id', string='Combo Contents')

    def _ecs_components(self):
        """[(dish, portions per serving)] - a combo explodes into its dishes, a dish is itself."""
        self.ensure_one()
        if self.ecs_is_combo and self.ecs_combo_line_ids:
            return [(line.dish_id, line.portions or 1.0) for line in self.ecs_combo_line_ids if line.dish_id]
        return [(self, 1.0)]


class EcsComboLine(models.Model):
    _name = 'ecs.combo.line'
    _description = 'Combo Content'
    _order = 'combo_id, sequence, id'

    combo_id = fields.Many2one('esg.catering.dish', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    dish_id = fields.Many2one('esg.catering.dish', string='Dish', required=True,
                              domain="[('ecs_is_combo', '=', False)]")
    portions = fields.Float(default=1.0, help='Portions of this dish in one combo serving.')


class EcsMenuReplacement(models.Model):
    _name = 'ecs.menu.replacement'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Menu Replacement'
    _order = 'date_from desc, id desc'

    order_id = fields.Many2one('sale.order', string='Order', required=True, index=True,
                               domain="[('state', '=', 'sale'), ('company_id.ecs_delivery_enabled', '=', True)]")
    company_id = fields.Many2one(related='order_id.company_id', store=True)
    partner_id = fields.Many2one(related='order_id.partner_id', string='Client')
    date_from = fields.Date(required=True, default=fields.Date.context_today)
    date_to = fields.Date(required=True, default=fields.Date.context_today)
    meal = fields.Selection(selection=ecs_meal_selection, help='Empty = every meal.')
    dish_from_id = fields.Many2one('esg.catering.dish', string='Replace Dish', required=True)
    dish_to_id = fields.Many2one('esg.catering.dish', string='With Dish', required=True)
    reason = fields.Char(required=True)
    client_informed = fields.Boolean()
    state = fields.Selection(APPROVAL_STATES, default='draft', tracking=True)
    approved_by = fields.Many2one('res.users', readonly=True, copy=False)

    @api.constrains('date_from', 'date_to', 'dish_from_id', 'dish_to_id')
    def _check(self):
        for rec in self:
            if rec.date_to < rec.date_from:
                raise UserError(_('The end date is before the start date.'))
            if rec.dish_from_id == rec.dish_to_id:
                raise UserError(_('Pick a different dish to replace with.'))

    def action_submit(self):
        self.write({'state': 'to_approve'})
        group = self.env.ref('esglobal_ecs_delivery.group_ecs_manager')
        for rec in self:
            for user in group.user_ids[:5]:
                rec.activity_schedule('mail.mail_activity_data_todo', user_id=user.id,
                                      summary=_('Approve menu replacement on %s', rec.order_id.name))
        return True

    def action_approve(self):
        if not self.env.user.has_group('esglobal_ecs_delivery.group_ecs_manager'):
            raise UserError(_('Only the operations manager can approve a menu replacement.'))
        self.write({'state': 'approved', 'approved_by': self.env.user.id})
        for rec in self:
            rec.order_id.message_post(body=_('Menu replacement %(a)s -> %(b)s from %(f)s to %(t)s approved.',
                                             a=rec.dish_from_id.name, b=rec.dish_to_id.name, f=rec.date_from,
                                             t=rec.date_to))
        return True

    def action_refuse(self):
        self.write({'state': 'refused'})
        return True

    def action_cancel(self):
        self.write({'state': 'cancelled'})
        return True

    @api.model
    def _ecs_map(self, order, day, meal):
        reps = self.search([('order_id', '=', order.id), ('state', '=', 'approved'), ('date_from', '<=', day),
                            ('date_to', '>=', day), '|', ('meal', '=', False), ('meal', '=', meal)])
        return {rep.dish_from_id: rep.dish_to_id for rep in reps}


class EcsProductAlternative(models.Model):
    _name = 'ecs.product.alternative'
    _description = 'Ingredient Alternative'
    _order = 'product_tmpl_id, sequence, id'

    product_tmpl_id = fields.Many2one('product.template', string='Ingredient', required=True, ondelete='cascade',
                                      index=True)
    sequence = fields.Integer(default=10)
    alternative_id = fields.Many2one('product.product', string='Alternative', required=True)
    factor = fields.Float(string='Qty Factor', default=1.0,
                          help='Quantity of the alternative per unit of the original (in each product\'s unit).')
    note = fields.Char()


class ProductTemplateAlternatives(models.Model):
    _inherit = 'product.template'

    ecs_alternative_ids = fields.One2many('ecs.product.alternative', 'product_tmpl_id',
                                          string='Allowed Alternatives')


class EcsIngredientSubstitution(models.Model):
    _name = 'ecs.ingredient.substitution'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Ingredient Substitution'
    _order = 'date_from desc, id desc'

    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    kitchen_id = fields.Many2one('ecs.kitchen', help='Empty = every kitchen.')
    product_id = fields.Many2one('product.product', string='Ingredient', required=True)
    alternative_id = fields.Many2one('product.product', string='Use Instead', required=True)
    factor = fields.Float(string='Qty Factor', default=1.0)
    listed = fields.Boolean(compute='_compute_listed', string='Pre-approved Alternative')
    date_from = fields.Date(required=True, default=fields.Date.context_today)
    date_to = fields.Date(required=True, default=fields.Date.context_today)
    reason = fields.Char(required=True)
    state = fields.Selection(APPROVAL_STATES, default='draft', tracking=True)
    approved_by = fields.Many2one('res.users', readonly=True, copy=False)

    @api.depends('product_id', 'alternative_id')
    def _compute_listed(self):
        for sub in self:
            sub.listed = bool(sub.product_id.product_tmpl_id.ecs_alternative_ids.filtered(
                lambda a: a.alternative_id == sub.alternative_id))

    @api.onchange('product_id', 'alternative_id')
    def _onchange_factor(self):
        alt = self.product_id.product_tmpl_id.ecs_alternative_ids.filtered(
            lambda a: a.alternative_id == self.alternative_id)[:1]
        if alt:
            self.factor = alt.factor

    def action_submit(self):
        self.write({'state': 'to_approve'})
        group = self.env.ref('esglobal_ecs_delivery.group_ecs_manager')
        for sub in self:
            for user in group.user_ids[:5]:
                sub.activity_schedule('mail.mail_activity_data_todo', user_id=user.id,
                                      summary=_('Approve %(a)s instead of %(b)s', a=sub.alternative_id.display_name,
                                                b=sub.product_id.display_name))
        return True

    def action_approve(self):
        if not self.env.user.has_group('esglobal_ecs_delivery.group_ecs_manager'):
            raise UserError(_('Only the GM / operations manager can approve an ingredient substitution.'))
        self.write({'state': 'approved', 'approved_by': self.env.user.id})
        self.activity_feedback(['mail.mail_activity_data_todo'], feedback=_('Approved'))
        return True

    def action_refuse(self):
        self.write({'state': 'refused'})
        return True

    def action_cancel(self):
        self.write({'state': 'cancelled'})
        return True

    @api.model
    def _ecs_active(self, company, day, kitchen=None):
        subs = self.search([('company_id', '=', company.id), ('state', '=', 'approved'), ('date_from', '<=', day),
                            ('date_to', '>=', day)])
        if kitchen:
            subs = subs.filtered(lambda s: not s.kitchen_id or s.kitchen_id == kitchen)
        return {sub.product_id: sub for sub in subs}


class EcsProductionPlanMenuOps(models.Model):
    _inherit = 'ecs.production.plan'

    @api.model
    def _ecs_dishes_for(self, order, mandate):
        """[(dish, portions factor)] for a mandate: menu of the day, approved replacements, combos exploded."""
        result = []
        replace = self.env['ecs.menu.replacement']._ecs_map(order, mandate.date, mandate.meal)
        for line in self._ecs_menu_lines(order, mandate):
            dish = replace.get(line.dish_id, line.dish_id)
            if dish:
                # A client recipe served to part of the guests (event menus): only that share is cooked.
                share = line.serving_share if 'serving_share' in line._fields and line.serving_share else 1.0
                version = line.recipe_dish_id if 'recipe_dish_id' in line._fields else False
                if version and dish == line.dish_id:
                    # Industrial: the client's version for its share of the headcount, the standard dish for the rest.
                    tailored = line.recipe_share or 0.0
                    result += [(c, p * share * tailored) for c, p in version._ecs_components()]
                    share *= (1.0 - tailored)
                if share > 0:
                    result += [(component, portions * share) for component, portions in dish._ecs_components()]
        return result

    def action_create_manufacturing_orders(self):
        res = super().action_create_manufacturing_orders()
        Sub = self.env['ecs.ingredient.substitution']
        for plan in self:
            subs = Sub._ecs_active(plan.company_id, plan.date, plan.kitchen_id)
            if not subs:
                continue
            for production in plan.production_ids.filtered(lambda p: p.state == 'draft'):
                for move in production.move_raw_ids.filtered(lambda m: m.product_id in subs):
                    sub = subs[move.product_id]
                    qty = move.product_uom._compute_quantity(move.product_uom_qty, move.product_id.uom_id)
                    move.write({'product_id': sub.alternative_id.id, 'product_uom': sub.alternative_id.uom_id.id,
                                'product_uom_qty': qty * (sub.factor or 1.0)})
                production.message_post(body=_('Approved ingredient substitutions applied.'))
        return res
