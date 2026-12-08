"""Client customisation with real recipe effect: an option can remove, replace, add or scale an
ingredient; the customised dish becomes a client variant with its own copy of the recipe."""
from odoo import _, api, fields, models


class EcsCustomOption(models.Model):
    _inherit = 'esg.catering.custom.option'

    ecs_action = fields.Selection([('none', 'No recipe change'), ('remove', 'Remove ingredient'),
                                   ('replace', 'Replace ingredient'), ('add', 'Add ingredient'),
                                   ('scale', 'Change quantity')], default='none', required=True,
                                  string='Recipe Change')
    ecs_product_id = fields.Many2one('product.product', string='Ingredient',
                                     help='Remove / replace / scale: the ingredient in the recipe. Add: what to add.')
    ecs_new_product_id = fields.Many2one('product.product', string='Replace With')
    ecs_qty = fields.Float(string='Qty per Portion', digits='Product Unit',
                           help='Add: quantity per portion, in the ingredient\'s unit.')
    ecs_factor = fields.Float(string='Qty Factor', default=1.0,
                              help='Replace / change quantity: 1.2 = 20% more, 0.5 = half.')

    @api.depends('ecs_action')
    def _compute_changes_recipe(self):
        for option in self:
            option.changes_recipe = option.ecs_action != 'none'

    def _ecs_apply(self, bom):
        """Apply these options to a recipe (a client copy)."""
        portions = bom.product_qty or 1.0
        for option in self.filtered(lambda o: o.ecs_action != 'none'):
            lines = bom.bom_line_ids.filtered(lambda l, p=option.ecs_product_id: l.product_id == p)
            if option.ecs_action == 'remove':
                lines.unlink()
            elif option.ecs_action == 'replace' and option.ecs_new_product_id:
                for line in lines:
                    line.write({'product_id': option.ecs_new_product_id.id,
                                'product_uom_id': option.ecs_new_product_id.uom_id.id,
                                'product_qty': line.product_qty * (option.ecs_factor or 1.0)})
            elif option.ecs_action == 'scale':
                for line in lines:
                    line.product_qty = line.product_qty * (option.ecs_factor or 1.0)
            elif option.ecs_action == 'add' and option.ecs_product_id and option.ecs_qty:
                if lines:
                    lines[:1].product_qty += option.ecs_qty * portions
                else:
                    bom.write({'bom_line_ids': [fields.Command.create({
                        'product_id': option.ecs_product_id.id, 'product_uom_id': option.ecs_product_id.uom_id.id,
                        'product_qty': option.ecs_qty * portions})]})


class EcsDishVariant(models.Model):
    _inherit = 'esg.catering.dish'

    def _esg_customised_dish(self, options, client_label):
        self.ensure_one()
        base = self.ecs_bom_id
        used = base.bom_line_ids.mapped('product_id') if base else self.env['product.product']
        options = options.filtered(lambda o: o.ecs_action == 'add' or (
            o.ecs_action != 'none' and o.ecs_product_id in used))
        if not options or not base:
            return self
        note = '%s · %s' % (client_label, options._esg_label())
        Dish = self.sudo()
        variant = Dish.search([('esg_variant_of_id', '=', self.id), ('esg_variant_note', '=', note)], limit=1)
        if variant:
            return variant
        short = ', '.join(options.mapped('name'))
        variant = self.sudo().copy({
            'name': '%s (%s, %s)' % (self.name, short, client_label),
            'esg_variant_of_id': self.id, 'esg_variant_note': note, 'ecs_product_id': False,
            'ecs_is_combo': False,
        })
        if variant.ecs_product_id:
            bom = base.sudo().copy({'product_tmpl_id': variant.ecs_product_id.product_tmpl_id.id,
                                    'product_id': variant.ecs_product_id.id,
                                    'code': _('Client recipe: %s', client_label)})
            options.sudo()._ecs_apply(bom)
        return variant


class EcsDishCost(models.Model):
    _inherit = 'esg.catering.dish'

    def _esg_cost_product(self):
        """Product master + food cost per portion: the recipe's cost, or for a combo the sum of
        its dishes' costs (portions each)."""
        self.ensure_one()
        self._ecs_ensure_product()
        if self.ecs_is_combo and self.ecs_combo_line_ids:
            cost = sum((line.dish_id.ecs_cost_per_portion or 0.0) * (line.portions or 1.0)
                       for line in self.ecs_combo_line_ids)
        else:
            cost = self.ecs_cost_per_portion
        return self.ecs_product_id, cost

    def _esg_option_cost_delta(self, option):
        """Food cost change per portion if the option is applied to this dish's recipe."""
        self.ensure_one()
        bom = self.ecs_bom_id
        if option.ecs_action == 'none' or not bom:
            return 0.0
        portions = self.ecs_recipe_yield or bom.product_qty or 1.0

        def line_cost(product, qty, uom):
            return uom._compute_quantity(qty, product.uom_id) * product.standard_price if uom else qty * product.standard_price

        lines = bom.bom_line_ids.filtered(lambda l: l.product_id == option.ecs_product_id)
        delta = 0.0
        if option.ecs_action == 'remove':
            delta = -sum(line_cost(l.product_id, l.product_qty, l.product_uom_id) for l in lines)
        elif option.ecs_action == 'replace' and option.ecs_new_product_id:
            for l in lines:
                qty = l.product_uom_id._compute_quantity(l.product_qty, l.product_id.uom_id)
                delta += qty * (option.ecs_factor or 1.0) * option.ecs_new_product_id.standard_price \
                    - qty * l.product_id.standard_price
        elif option.ecs_action == 'scale':
            delta = sum(line_cost(l.product_id, l.product_qty, l.product_uom_id) for l in lines) * \
                ((option.ecs_factor or 1.0) - 1.0)
        elif option.ecs_action == 'add' and option.ecs_product_id:
            return option.ecs_qty * option.ecs_product_id.standard_price
        return delta / portions


class EcsClientRecipe(models.Model):
    """Ingredient-level client recipes for the event digital menu."""
    _inherit = 'esg.catering.dish'

    def _esg_client_components(self):
        """[(dish, portions)]: a combo's dishes, or the dish itself."""
        self.ensure_one()
        if self.ecs_is_combo and self.ecs_combo_line_ids:
            return [(line.dish_id, line.portions or 1.0) for line in self.ecs_combo_line_ids if line.dish_id]
        return [(self, 1.0)]

    @api.model
    def _esg_ingredient_row(self, product, qty):
        """One ingredient as the client page shows it: qty per serving in the product's unit,
        displayed in g / ml for kg / L."""
        uom = product.uom_id
        name = (uom.name or '').lower()
        factor, unit = (1000.0, 'g') if name in ('kg', 'kgs') else (1000.0, 'ml') if name in ('l', 'liters', 'litre') \
            else (1.0, uom.name or '')
        return {'p': product.id, 'n': product.name, 'q': round(qty, 6), 'f': factor, 'u': unit,
                'c': product.standard_price}

    def _esg_client_recipe(self):
        """Ingredients per serving from the recipe (BoM)."""
        self.ensure_one()
        bom = self.ecs_bom_id
        if not bom:
            return []
        portions = self.ecs_recipe_yield or bom.product_qty or 1.0
        rows = {}
        for line in bom.bom_line_ids:
            qty = line.product_uom_id._compute_quantity(line.product_qty, line.product_id.uom_id) / portions
            if line.product_id.id in rows:
                rows[line.product_id.id]['q'] += qty
            else:
                rows[line.product_id.id] = self._esg_ingredient_row(line.product_id, qty)
        return list(rows.values())

    def _esg_client_recipe_dish(self, quantities, options, client_label, note):
        """A copy of this dish for one event, with the recipe the client asked for:
        quantities {product_id: qty per serving (product unit)}, 0 = removed; then the options."""
        self.ensure_one()
        base = self.ecs_bom_id
        Dish = self.sudo()
        variant = Dish.copy({
            'name': '%s (client recipe, %s)' % (self.name, client_label),
            'esg_variant_of_id': self.id, 'esg_variant_note': note, 'ecs_product_id': False, 'ecs_is_combo': False,
        })
        if not variant.ecs_product_id:
            return variant
        portions = (self.ecs_recipe_yield or (base.product_qty if base else 0.0)) or 20.0
        Product = self.env['product.product'].sudo()
        lines = [fields.Command.create({'product_id': pid, 'product_uom_id': Product.browse(pid).uom_id.id,
                                        'product_qty': qty * portions})
                 for pid, qty in quantities.items() if qty > 0]
        bom = self.env['mrp.bom'].sudo().create({
            'product_tmpl_id': variant.ecs_product_id.product_tmpl_id.id, 'product_id': variant.ecs_product_id.id,
            'product_qty': portions, 'product_uom_id': variant.ecs_product_id.uom_id.id, 'type': 'normal',
            'company_id': (self.company_id or self.env.company).id, 'code': _('Client recipe: %s', client_label),
            'bom_line_ids': lines})
        if options:
            options.sudo()._ecs_apply(bom)
        return variant

    @api.model
    def _esg_client_addable(self, company):
        """Approved ingredients a client may add (product master flag)."""
        products = self.env['product.product'].sudo().search([
            ('product_tmpl_id.esg_client_addable', '=', True), ('company_id', 'in', [company.id, False])],
            order='name')
        return [dict(self._esg_ingredient_row(p, p.product_tmpl_id.esg_client_add_qty or 0.0)) for p in products]


class EcsProductClientAddable(models.Model):
    _inherit = 'product.template'

    esg_client_addable = fields.Boolean(
        string='Client May Add to Dishes',
        help='Event digital menu: offered to clients as an extra ingredient when they tailor a dish.')
    esg_client_add_qty = fields.Float(
        string='Default Qty per Serving', digits='Product Unit',
        help='Quantity per serving, in the product\'s unit, when a client adds it (e.g. 0.005 kg = 5 g).')
