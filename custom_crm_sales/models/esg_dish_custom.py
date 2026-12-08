# -*- coding: utf-8 -*-
"""Client-side menu customisation.

* Customisation groups (Spice level, Protein, Leave out, Add-ons) with options.
  A group applies to the dishes listed on it or to every dish of its courses.
  An option may cost extra per guest; the kitchen module adds the recipe change
  (remove / replace / add / scale an ingredient).
* "Build your own combo" course slots: the client picks one dish (or N) from
  each part -- protein, rice, side, salad -- and names the combo.
* When the proposal is applied, a customised dish becomes a client variant of
  the dish (``_esg_customised_dish``: the kitchen module copies the recipe and
  applies the changes) and a built combo becomes a combo dish.
"""
import json

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class EsgCustomGroup(models.Model):
    _name = 'esg.catering.custom.group'
    _description = 'Dish Customisation Group'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True, help='As the client reads it: Spice level, Protein, Leave out.')
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company, index=True)
    kind = fields.Selection([('one', 'Choose one'), ('many', 'Choose any')], default='one', required=True)
    required = fields.Boolean(help='Choose one: the first option is pre-selected and one must stay chosen.')
    course_ids = fields.Many2many('esg.catering.course', 'esg_custom_group_course_rel', 'group_id', 'course_id',
                                  string='Applies to Courses')
    dish_ids = fields.Many2many('esg.catering.dish', 'esg_custom_group_dish_rel', 'group_id', 'dish_id',
                                string='Applies to Dishes', help='In addition to every dish of the courses above.')
    option_ids = fields.One2many('esg.catering.custom.option', 'group_id', string='Options', copy=True)


class EsgCustomOption(models.Model):
    _name = 'esg.catering.custom.option'
    _description = 'Dish Customisation Option'
    _order = 'group_id, sequence, id'

    group_id = fields.Many2one('esg.catering.custom.group', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(required=True, translate=True)
    company_id = fields.Many2one(related='group_id.company_id', store=True)
    currency_id = fields.Many2one('res.currency', compute='_compute_currency')
    price_per_head = fields.Float(string='Extra per Guest', digits='Product Price',
                                  help='Added to the package price per guest when the client chooses it.')
    changes_recipe = fields.Boolean(compute='_compute_changes_recipe')

    @api.depends('company_id')
    def _compute_currency(self):
        for option in self:
            option.currency_id = (option.company_id or self.env.company).currency_id

    def _compute_changes_recipe(self):
        """The kitchen module says whether the option changes the recipe."""
        for option in self:
            option.changes_recipe = False

    def _esg_label(self):
        return ', '.join('%s: %s' % (o.group_id.name, o.name) for o in self)


class EsgDishCustom(models.Model):
    _inherit = 'esg.catering.dish'

    esg_variant_of_id = fields.Many2one('esg.catering.dish', string='Client Variant of', index=True,
                                        ondelete='set null', readonly=True,
                                        help='Made from a client\'s customisation of this dish.')
    esg_variant_note = fields.Char(string='Customisation', readonly=True)
    esg_custom_group_ids = fields.Many2many('esg.catering.custom.group', compute='_compute_esg_custom_groups',
                                            string='Client Can Customise')

    def _compute_esg_custom_groups(self):
        Group = self.env['esg.catering.custom.group']
        for dish in self:
            dish.esg_custom_group_ids = Group.search([
                ('company_id', 'in', [dish.company_id.id, False]),
                '|', ('dish_ids', 'in', dish.id), ('course_ids', 'in', dish.course_id.ids or [0])])

    def _esg_cost_product(self):
        """(product, food cost per portion) for costing the menu on the BOQ.
        Base: no product master link; the kitchen module answers from the recipe."""
        self.ensure_one()
        return self.env['product.product'], 0.0

    def _esg_client_components(self):
        """[(dish, portions)] the client can tailor: a combo's dishes, or the dish itself."""
        self.ensure_one()
        return [(self, 1.0)]

    def _esg_client_recipe(self):
        """Ingredients per serving [{p, n, q, f, u, c}] (kitchen module: from the recipe)."""
        return []

    @api.model
    def _esg_client_addable(self, company):
        return []

    def _esg_client_recipe_dish(self, quantities, options, client_label, note):
        """Event copy of the dish with the client's recipe (kitchen module)."""
        return self

    def _esg_option_cost_delta(self, option):
        """Change in food cost per portion if this option is applied (kitchen module: from the recipe)."""
        return 0.0

    def _esg_customised_dish(self, options, client_label):
        """The dish to serve for these options. Base: the dish itself (no recipe here).
        The kitchen module makes a client variant with the adjusted recipe."""
        self.ensure_one()
        return self

    @api.model
    def _esg_build_combo(self, name, dishes, course, company, portions=None):
        """A combo dish made of the client's picks (combo fields come from the kitchen module)."""
        vals = {'name': name, 'company_id': company.id, 'course_id': course.id or dishes[:1].course_id.id,
                'is_veg': all(dishes.mapped('is_veg')),
                'menu_description': ' + '.join(dishes.mapped('name'))}
        if 'ecs_is_combo' in self._fields:
            vals.update(ecs_is_combo=True, ecs_combo_line_ids=[
                fields.Command.create({'dish_id': d.id, 'sequence': i, 'portions': portions[i] if portions else 1})
                for i, d in enumerate(dishes)])
        return self.sudo().create(vals)


class EsgMenuPackageSlotBuilder(models.Model):
    _inherit = 'esg.menu.package.slot'

    kind = fields.Selection([('pick', 'Client picks dishes'), ('builder', 'Build your own combo')],
                            default='pick', required=True, string='Course Type')
    part_ids = fields.One2many('esg.menu.package.slot.part', 'slot_id', string='Combo Parts', copy=True)

    @api.constrains('kind', 'part_ids', 'fixed')
    def _check_builder(self):
        for slot in self.filtered(lambda s: s.kind == 'builder'):
            if slot.fixed:
                raise ValidationError(_('"%s": a combo builder cannot be a common item.', slot.name))


class EsgMenuPackageSlotPart(models.Model):
    _name = 'esg.menu.package.slot.part'
    _description = 'Combo Builder Part'
    _order = 'slot_id, sequence, id'

    slot_id = fields.Many2one('esg.menu.package.slot', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(required=True, translate=True, help='e.g. Choose your protein')
    choose_qty = fields.Integer(string='Client Picks', default=1)
    dish_ids = fields.Many2many('esg.catering.dish', 'esg_menu_part_dish_rel', 'part_id', 'dish_id',
                                string='Dishes Offered')

    @api.constrains('choose_qty', 'dish_ids')
    def _check_qty(self):
        for part in self:
            if part.choose_qty < 1 or (part.dish_ids and part.choose_qty > len(part.dish_ids)):
                raise ValidationError(_('"%s": picks must be between 1 and the dishes offered.', part.name))


class EsgMenuProposalChoiceCustom(models.Model):
    _inherit = 'esg.menu.proposal.choice'

    part_id = fields.Many2one('esg.menu.package.slot.part', string='Combo Part')
    combo_name = fields.Char(string='Client Combo')
    option_ids = fields.Many2many('esg.catering.custom.option', 'esg_menu_choice_option_rel', 'choice_id',
                                  'option_id', string='Customisation')
    extra_per_head = fields.Float(compute='_compute_extra', string='Extra / Guest')
    recipe_json = fields.Text(string='Client Recipe Requests', readonly=True,
                              help='Ingredient changes the client asked for: {component dish: servings, qty per '
                                   'serving by product, chef note}.')
    recipe_summary = fields.Text(compute='_compute_recipe_summary', string='Recipe Changes')

    def _compute_recipe_summary(self):
        for choice in self:
            choice.recipe_summary = choice.proposal_id._esg_recipe_lines(choice.dish_id, choice.recipe_json)

    @api.depends('option_ids.price_per_head')
    def _compute_extra(self):
        for choice in self:
            choice.extra_per_head = sum(choice.option_ids.mapped('price_per_head'))


class EsgMenuLineCustom(models.Model):
    _inherit = 'esg.catering.menu.line'

    custom_note = fields.Char(string='Client Customisation')
    serving_share = fields.Float(string='Share of Guests', default=1.0, digits=(16, 4),
                                 help='Part of the guests served this version: a client recipe for 40 of 250 guests '
                                      'is 0.16, the standard recipe for the rest 0.84.')

    client_recipe_json = fields.Text(string='Client Recipe Request', readonly=True)
    recipe_dish_id = fields.Many2one('esg.catering.dish', string='Client Recipe Version', readonly=True,
                                     ondelete='set null',
                                     help='Industrial menus: the client\'s tailored version of this dish, cooked for '
                                          'the Recipe Share of the headcount; the rest get the standard dish.')
    recipe_share = fields.Float(string='Recipe Share', digits=(16, 4), readonly=True)

    def _esg_copy_values(self):
        values = super()._esg_copy_values()
        for vals, line in zip(values, self):
            vals.update(custom_note=line.custom_note, serving_share=line.serving_share or 1.0,
                        client_recipe_json=line.client_recipe_json, recipe_dish_id=line.recipe_dish_id.id,
                        recipe_share=line.recipe_share)
        return values


class CrmLeadMenuPricing(models.Model):
    _inherit = 'crm.lead'

    esg_menu_margin_percent = fields.Float(
        string='Menu Margin %', default=30.0, digits=(16, 2),
        help='Event menu, cost-plus: the client price per guest is (food cost of what the client picks '
             '+ overhead per guest) / (1 - margin). Applied to the BOQ components as well.')
    esg_menu_overhead_per_guest = fields.Float(
        string='Overhead Cost / Guest', digits='Product Price',
        help='Staff, service, disposables, transport per guest (cost), priced at the same margin.')
    esg_menu_show_prices = fields.Boolean(
        string='Show Prices to Client', default=True,
        help='Off: the client picks and builds the menu without seeing any price; sales quotes afterwards.')


class EsgMenuProposalCustom(models.Model):
    _inherit = 'esg.menu.proposal'

    extras_per_head = fields.Monetary(compute='_compute_offer', string='Customisation / Guest')
    price_per_guest = fields.Monetary(string='Price per Guest', readonly=True,
                                      help='Cost-plus price of the client\'s menu, worked out on submission.')
    food_cost_per_guest = fields.Monetary(string='Food Cost per Guest', readonly=True)
    show_prices = fields.Boolean(related='lead_id.esg_menu_show_prices', readonly=False)
    margin_percent = fields.Float(related='lead_id.esg_menu_margin_percent', readonly=False)
    overhead_per_guest = fields.Float(related='lead_id.esg_menu_overhead_per_guest', readonly=False)

    @api.depends('selected_package_id.price_per_head', 'guests', 'choice_ids.option_ids.price_per_head',
                 'price_per_guest')
    def _compute_offer(self):
        for proposal in self:
            extras = sum(proposal.choice_ids.mapped('extra_per_head'))
            proposal.extras_per_head = extras
            per_guest = proposal.price_per_guest or (proposal.selected_package_id.price_per_head + extras)
            proposal.offer_amount = per_guest * proposal.guests

    def _esg_margin(self):
        return min(max(self.lead_id.esg_menu_margin_percent or 0.0, 0.0), 95.0) / 100.0

    def _esg_price_book(self):
        """Selling prices per guest shown to the client (never costs):
        dish -> price, (dish, option) -> price change, package -> included items, base overhead."""
        self.ensure_one()
        # Recipes (BoMs) and costs belong to the proposal's company, not the website's.
        self = self.with_company(self.company_id)
        margin = self._esg_margin()
        sell = lambda cost: round((cost or 0.0) / (1.0 - margin), 2)
        packages = self.package_ids
        dishes = packages.slot_ids.dish_ids | packages.slot_ids.part_ids.dish_ids
        dish_cost = {d.id: d._esg_cost_product()[1] for d in dishes}
        book = {'dish': {d: sell(c) for d, c in dish_cost.items()}, 'opt': {}, 'fixed': {},
                'base': sell(self.lead_id.esg_menu_overhead_per_guest), 'cost': dish_cost, 'margin': margin,
                'opt_cost': {}}
        for dish in dishes:
            for option in dish.esg_custom_group_ids.option_ids:
                delta = dish._esg_option_cost_delta(option)
                book['opt'][(dish.id, option.id)] = round(delta / (1.0 - margin) + option.price_per_head, 2)
                book.setdefault('opt_cost', {})[(dish.id, option.id)] = delta
        for package in packages:
            book['fixed'][package.id] = round(sum(
                book['dish'].get(d.id, 0.0) for d in self._esg_slots(package).filtered('fixed').dish_ids), 2)
        # Ingredient-level tailoring: each pickable dish's components and their recipe per serving.
        pickable = packages.slot_ids.filtered(lambda sl: not sl.fixed and sl.kind == 'pick').dish_ids
        book['rec'] = {}
        for dish in pickable:
            comps = []
            for comp, portions in dish._esg_client_components():
                lines = comp._esg_client_recipe()
                for line in lines:
                    line['s'] = round(line['c'] / (1.0 - margin), 4)
                if lines:
                    comps.append({'id': comp.id, 'n': comp.name, 'w': portions, 'lines': lines})
            if comps:
                book['rec'][dish.id] = comps
        addable = self.env['esg.catering.dish']._esg_client_addable(self.company_id)
        for line in addable:
            line['s'] = round(line['c'] / (1.0 - margin), 4)
        book['add'] = addable
        return book

    def _esg_client_book_json(self, book):
        """What the page may know: selling prices only, never costs or margin."""
        strip = lambda line: {k: v for k, v in line.items() if k != 'c'}
        return json.dumps({
            'rec': {str(d): [dict(c, lines=[strip(l) for l in c['lines']]) for c in comps]
                    for d, comps in book['rec'].items()},
            'add': [strip(l) for l in book['add']],
        })

    def _esg_parse_recipe(self, dish, raw, book):
        """Validate the page's request for one dish: {"c": {comp_id: {"s": servings, "q": {product_id: qty},
        "n": note}}} -> the same shape with only real changes, or {}."""
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except ValueError:
            return {}
        comps = {c['id']: c for c in book['rec'].get(dish.id, [])}
        addable = {l['p']: l for l in book['add']}
        result = {}
        for key, req in (data.get('c') or {}).items():
            try:
                comp = comps[int(key)]
            except (KeyError, ValueError, TypeError):
                continue
            base = {l['p']: l['q'] for l in comp['lines']}
            qty = {}
            for pid, value in (req.get('q') or {}).items():
                try:
                    pid, value = int(pid), max(float(value), 0.0)
                except (ValueError, TypeError):
                    continue
                if pid in base:
                    value = min(value, base[pid] * 5 if base[pid] else value)
                elif pid in addable:
                    value = min(value, (addable[pid]['q'] or value) * 10)
                else:
                    continue
                qty[pid] = round(value, 6)
            final = dict(base)
            final.update(qty)
            note = (req.get('n') or '').strip()[:400]
            changed = any(abs(final.get(pid, 0.0) - base.get(pid, 0.0)) > 1e-9 for pid in set(final) | set(base))
            if not changed and not note:
                continue
            try:
                servings = int(req.get('s') or self.guests)
            except (ValueError, TypeError):
                servings = self.guests
            servings = min(max(servings, 1), max(self.guests, 1))
            result[str(comp['id'])] = {'s': servings, 'q': {str(k): v for k, v in final.items()}, 'n': note}
        return result

    def _esg_recipe_delta(self, dish, rec, book):
        """(price, cost) change per guest of a client recipe."""
        price = cost = 0.0
        comps = {str(c['id']): c for c in book['rec'].get(dish.id, [])}
        addable = {str(l['p']): l for l in book['add']}
        guests = max(self.guests, 1)
        for key, req in (rec or {}).items():
            comp = comps.get(key)
            if not comp:
                continue
            base = {str(l['p']): l for l in comp['lines']}
            share = comp['w'] * (req['s'] / guests)
            for pid in set(base) | set(req['q']):
                line = base.get(pid) or addable.get(pid)
                if not line:
                    continue
                diff = req['q'].get(pid, 0.0) - (base[pid]['q'] if pid in base else 0.0)
                price += diff * line['s'] * share
                cost += diff * line['c'] * share
        return round(price, 4), round(cost, 4)

    def _esg_recipe_lines(self, dish, recipe_json):
        """Readable list of the client's ingredient requests."""
        if not recipe_json:
            return False
        try:
            rec = json.loads(recipe_json)
        except ValueError:
            return False
        Product = self.env['product.product'].sudo()
        Dish = self.env['esg.catering.dish'].sudo()
        out = []
        for key, req in rec.items():
            comp = Dish.browse(int(key))
            base = {str(l['p']): l for l in comp._esg_client_recipe()}
            changes = []
            for pid, qty in req['q'].items():
                line = base.get(pid)
                product = Product.browse(int(pid))
                uom = (product.uom_id.name or '').lower()
                factor = line['f'] if line else (1000.0 if uom in ('kg', 'kgs', 'l', 'liters', 'litre') else 1.0)
                unit = line['u'] if line else ('g' if uom in ('kg', 'kgs') else 'ml' if factor == 1000.0
                                               else product.uom_id.name or '')
                if line and qty <= 0:
                    changes.append(_('Remove %s', product.name))
                elif line and abs(qty - line['q']) > 1e-9:
                    changes.append('%s: %g → %g %s' % (product.name, round(line['q'] * factor, 2),
                                                      round(qty * factor, 2), unit))
                elif not line and qty > 0:
                    changes.append(_('Add %(p)s %(q)s %(u)s', p=product.name, q=round(qty * factor, 2), u=unit).strip())
            if req.get('n'):
                changes.append(_('Chef note: %s', req['n']))
            out.append('%s · %s/%s servings: %s' % (comp.name, req['s'], self.guests, '; '.join(changes)))
        return '\n'.join(out)

    def _esg_menu_price(self, package, choices, book=None):
        """(price per guest, food cost per guest) for the chosen menu set(s) and the choice values."""
        book = book or self._esg_price_book()
        fixed = self._esg_slots(package).filtered('fixed').dish_ids
        price = book['base'] + sum(book['dish'].get(d.id, 0.0) for d in fixed)
        cost = sum(book['cost'].get(d.id, 0.0) for d in fixed)
        for vals in choices:
            if vals.get('_fixed'):
                continue
            dish_id = vals['dish_id']
            price += book['dish'].get(dish_id, 0.0)
            cost += book['cost'].get(dish_id, 0.0)
            option_ids = vals.get('option_ids', [(6, 0, [])])[0][2] if vals.get('option_ids') else []
            for option_id in option_ids:
                price += book['opt'].get((dish_id, option_id), 0.0)
                cost += book.get('opt_cost', {}).get((dish_id, option_id), 0.0)
            if vals.get('recipe_json'):
                dprice, dcost = self._esg_recipe_delta(
                    self.env['esg.catering.dish'].browse(dish_id), json.loads(vals['recipe_json']), book)
                price += dprice
                cost += dcost
        return max(round(price, 2), max(package.mapped('price_per_head') or [0.0])), round(cost, 2)

    def action_copy_link(self):
        self.filtered(lambda p: p.state == 'draft').write({'state': 'sent'})
        return super().action_copy_link()

    def _esg_client_submit(self, package, picks, name, notes, options=None, builds=None, combo_names=None,
                           recipes=None):
        """options: {(slot_id, dish_id): [option ids]}; builds: {part_id: [dish ids]};
        combo_names: {slot_id: name}."""
        self.ensure_one()
        options = options or {}
        builds = builds or {}
        combo_names = combo_names or {}
        if self.state not in ('sent', 'submitted'):
            raise UserError(_('This proposal is closed.'))
        if not package or package - self.package_ids:
            raise UserError(_('Choose one of the menu sets offered.'))
        recipes = recipes or {}
        book = self._esg_price_book()
        choices = []
        slots = self._esg_slots(package)
        # Dishes per course, across every chosen set; a dish offered in two sets counts once.
        taken = {}
        for slot in slots.filtered(lambda s: not s.fixed and s.kind == 'pick'):
            group = taken.setdefault(slot.course_id.id or ('s', slot.id), [])
            for dish_id in [d for d in picks.get(slot.id, []) if d in slot.dish_ids.ids]:
                if dish_id in [d for _s, d in group]:
                    continue
                limit = self._esg_slot_limit(slot)
                if limit and len(group) >= limit:
                    raise UserError(_('%(course)s: choose up to %(n)s.', course=slot.course_id.name or slot.name, n=limit))
                group.append((slot, dish_id))
                dish = self.env['esg.catering.dish'].browse(dish_id)
                rec = self._esg_parse_recipe(dish, recipes.get((slot.id, dish_id)), book)
                choices.append({'slot_id': slot.id, 'dish_id': dish_id,
                                'option_ids': [(6, 0, self._esg_valid_options(dish, options.get((slot.id, dish_id), [])))],
                                'recipe_json': json.dumps(rec) if rec else False})
        for slot in slots.filtered(lambda s: s.kind == 'builder'):
            label = (combo_names.get(slot.id) or '').strip()[:60] or _('My %s', slot.name)
            built = {part.id: [d for d in builds.get(part.id, []) if d in part.dish_ids.ids] for part in slot.part_ids}
            if not any(built.values()):
                continue  # building a combo is optional
            for part in slot.part_ids:
                chosen = built[part.id]
                if len(chosen) != part.choose_qty:
                    raise UserError(_('%(slot)s – %(part)s: choose exactly %(n)s.', slot=slot.name, part=part.name,
                                      n=part.choose_qty))
                choices += [{'slot_id': slot.id, 'part_id': part.id, 'dish_id': d, 'combo_name': label} for d in chosen]
        if not choices:
            raise UserError(_('Choose at least one dish.'))
        price, cost = self._esg_menu_price(package, choices, book)
        fixed_seen = set()
        for slot in self._esg_slots(package).filtered('fixed'):
            for dish in slot.dish_ids:
                if dish.id not in fixed_seen:
                    fixed_seen.add(dish.id)
                    choices.append({'slot_id': slot.id, 'dish_id': dish.id})
        self.choice_ids.unlink()
        self.write({'selected_package_id': package[:1].id, 'selected_package_ids': [(6, 0, package.ids)],
                    'state': 'submitted',
                    'price_per_guest': price, 'food_cost_per_guest': cost,
                    'submitted_at': fields.Datetime.now(), 'submitted_by': name, 'client_notes': notes,
                    'choice_ids': [(0, 0, c) for c in choices]})
        self.lead_id.message_post(body=_('%(who)s chose %(pkg)s for %(n)s guests: proposed offer %(amt)s.',
                                         who=name or self.partner_id.name, pkg=' + '.join(package.mapped('name')),
                                         n=self.guests, amt='%.2f %s' % (self.offer_amount, self.currency_id.name)))
        summary = _('Client submitted the menu: prepare the offer')
        if not self.lead_id.activity_ids.filtered(lambda a: a.summary == summary):
            self.lead_id.activity_schedule('mail.mail_activity_data_todo', user_id=self.lead_id.user_id.id or
                                           self.env.uid, summary=summary)
        return True

    def _esg_valid_options(self, dish, option_ids):
        groups = dish.esg_custom_group_ids
        options = self.env['esg.catering.custom.option'].browse(option_ids).exists().filtered(
            lambda o: o.group_id in groups)
        result = self.env['esg.catering.custom.option']
        for group in groups:
            mine = options.filtered(lambda o, g=group: o.group_id == g)
            if group.kind == 'one':
                mine = mine[:1]
                if not mine and group.required:
                    mine = group.option_ids[:1]
            result |= mine
        return result.ids

    def _esg_apply_recipe(self, choice, rec, client, meal, course, sequence):
        """Menu lines for a dish the client tailored at ingredient level."""
        self.ensure_one()
        Dish = self.env['esg.catering.dish']
        dish = choice.dish_id
        guests = max(self.guests, 1)
        comps = dish._esg_client_components()
        base_line = {'day': 1, 'meal': meal, 'course_id': course, 'sequence': sequence}
        if len(comps) == 1 and comps[0][0] == dish:
            req = rec.get(str(dish.id))
            text = self._esg_recipe_lines(dish, json.dumps({str(dish.id): req}))
            variant = dish._esg_client_recipe_dish({int(k): v for k, v in req['q'].items()}, choice.option_ids,
                                                   client, text)
            share = min(req['s'] / guests, 1.0)
            out = [dict(base_line, dish_id=variant.id, dish=variant.name, is_veg=variant.is_veg,
                        serving_share=share, custom_note=_('%(n)s of %(g)s guests: %(t)s', n=req['s'], g=guests,
                                                            t=text))]
            if share < 1.0:
                standard = dish._esg_customised_dish(choice.option_ids, client) if choice.option_ids else dish
                out.append(dict(base_line, dish_id=standard.id, dish=standard.name, is_veg=standard.is_veg,
                                serving_share=1.0 - share,
                                custom_note=_('Standard recipe for the other %s guests', guests - req['s'])))
            return out
        parts = []
        for comp, portions in comps:
            req = rec.get(str(comp.id))
            if not req:
                parts.append((comp, portions))
                continue
            text = self._esg_recipe_lines(comp, json.dumps({str(comp.id): req}))
            variant = comp._esg_client_recipe_dish({int(k): v for k, v in req['q'].items()},
                                                   self.env['esg.catering.custom.option'], client, text)
            share = min(req['s'] / guests, 1.0)
            parts.append((variant, portions * share))
            if share < 1.0:
                parts.append((comp, portions * (1.0 - share)))
        combo = Dish._esg_build_combo('%s (client recipe, %s)' % (dish.name, client),
                                      Dish.browse([p[0].id for p in parts]), dish.course_id,
                                      self.lead_id.company_id, portions=[p[1] for p in parts])
        text = self._esg_recipe_lines(dish, choice.recipe_json) or ''
        combo.esg_variant_of_id = dish
        combo.esg_variant_note = text
        return [dict(base_line, dish_id=combo.id, dish=combo.name, is_veg=combo.is_veg, custom_note=text)]

    def action_apply_to_lead(self):
        """Customised dishes become client variants (with their recipe changes), built combos become combo dishes."""
        from .esg_meal_type import meal_selection
        for proposal in self:
            if proposal.state != 'submitted':
                raise UserError(_('The client has not submitted a menu yet.'))
            lead = proposal.lead_id
            client = lead.partner_id.commercial_partner_id.name or lead.partner_id.name or lead.name
            meal = proposal.selected_package_id.meal if proposal.selected_package_id.meal in dict(
                meal_selection(self.env)) else 'dinner'
            lines = []
            built = {}
            for choice in proposal.choice_ids:
                slot = choice.slot_id
                if choice.part_id:
                    built.setdefault(slot, []).append(choice)
                    continue
                dish = choice.dish_id
                note = choice.option_ids._esg_label()
                course = slot.course_id.id or dish.course_id.id
                rec = json.loads(choice.recipe_json) if choice.recipe_json else {}
                if rec:
                    lines += proposal._esg_apply_recipe(choice, rec, client, meal, course, slot.sequence)
                    continue
                if choice.option_ids:
                    dish = dish._esg_customised_dish(choice.option_ids, client)
                lines.append({'day': 1, 'meal': meal, 'dish_id': dish.id, 'dish': dish.name,
                              'course_id': course, 'sequence': slot.sequence,
                              'is_veg': dish.is_veg, 'custom_note': note or False})
            for slot, parts in built.items():
                dishes = self.env['esg.catering.dish'].browse([c.dish_id.id for c in parts])
                name = '%s (%s)' % (parts[0].combo_name or slot.name, client)
                combo = self.env['esg.catering.dish']._esg_build_combo(name, dishes, slot.course_id, lead.company_id)
                combo.esg_variant_note = _('Built by the client: %s', ' + '.join(dishes.mapped('name')))
                lines.append({'day': 1, 'meal': meal, 'dish_id': combo.id, 'dish': combo.name,
                              'course_id': combo.course_id.id, 'sequence': slot.sequence, 'is_veg': combo.is_veg,
                              'custom_note': _('Client combo: %s', ' + '.join(dishes.mapped('name')))})
            lead.esg_cat_menu_line_ids.filtered(lambda l: l.day == 1).unlink()
            lead.write({'esg_cat_menu_line_ids': [(0, 0, vals) for vals in lines]})
            vals = {}
            if 'esg_evt_guests' in lead._fields and lead.esg_evt_guests < 2 and proposal.guests > 1:
                vals['esg_evt_guests'] = proposal.guests
            if 'esg_evt_pricing' in lead._fields:
                vals['esg_evt_pricing'] = 'per_head'
            if vals:
                lead.write(vals)
            proposal.state = 'applied'
            proposal._esg_menu_to_boq()
            lead.message_post(body=_('Event menu updated from %(p)s (%(pkg)s, %(pph).2f per head incl. %(ext).2f '
                                     'customisation).', p=proposal.name, pkg=proposal.selected_package_id.display_name,
                                     pph=proposal.price_per_guest or (proposal.price_per_head + proposal.extras_per_head),
                                     ext=proposal.extras_per_head))
        return True

    # ------------------------------------------------------------------ event menu -> BOQ
    def _esg_menu_service_product(self):
        """The 'Event catering menu (per guest)' service of the lead's company: a bundle, so its
        cost and price roll up from the menu's dish / combo components."""
        self.ensure_one()
        lead = self.lead_id
        company = lead.company_id or self.env.company
        Template = self.env['product.template'].sudo()
        template = Template.search([('esg_event_menu', '=', True), ('company_id', '=', company.id)], limit=1)
        if not template:
            template = Template.create({
                'name': _('Event catering menu (per guest)'), 'type': 'service', 'sale_ok': True,
                'purchase_ok': False, 'company_id': company.id, 'esg_event_menu': True,
                'esg_product_kind': 'bundle', 'uom_id': self.env.ref('uom.product_uom_unit').id,
                'description_sale': _('Event catering per guest: the menu agreed with the client.'),
            })
        if lead.esg_service_type_id and lead.esg_service_type_id not in template.esg_service_type_ids:
            template.esg_service_type_ids = [fields.Command.link(lead.esg_service_type_id.id)]
        return template.product_variant_id

    def _esg_menu_to_boq(self):
        """The applied menu on the Event Catering service line: one BOQ component per dish / combo /
        client recipe, at its food cost per portion, priced at the service type's target margin."""
        for proposal in self:
            lead = proposal.lead_id
            if not lead.esg_service_type_id:
                continue
            product = proposal._esg_menu_service_product()
            Requirement = self.env['esg.crm.service.requirement']
            requirement = lead.esg_service_requirement_ids.filtered(lambda r: r.product_id == product)[:1]
            label = _('Event menu - %(pkg)s (%(n)s guests)', n=proposal.guests,
                      pkg=' + '.join((proposal.selected_package_ids or proposal.selected_package_id).mapped('name')))
            if requirement:
                requirement.with_context(esg_requirement_quantity_edited=True).write(
                    {'quantity': proposal.guests, 'name': label})
            else:
                requirement = Requirement.create({
                    'lead_id': lead.id, 'service_type_id': lead.esg_service_type_id.id, 'product_id': product.id,
                    'name': label, 'quantity': proposal.guests, 'product_uom_id': product.uom_id.id,
                    'description': _('Menu %s agreed with the client on the digital menu.', proposal.name)})
            boq = requirement.esg_boq_line_id or self.env['esg.boq.line'].search(
                [('lead_id', '=', lead.id), ('product_id', '=', product.id)], limit=1)
            if not boq:
                continue
            boq.component_line_ids.filtered(lambda c: (c.cost_basis or '').startswith('Menu ')).unlink()
            margin = proposal._esg_margin()
            rows = []
            seq = 10
            for line in lead.esg_cat_menu_line_ids.filtered(lambda l: l.day == 1 and l.dish_id):
                dish_product, cost = line.dish_id._esg_cost_product()
                seq += 1
                rows.append({
                    'boq_line_id': boq.id, 'lead_id': lead.id, 'sequence': seq,
                    'component_id': dish_product.id or False,
                    'product_uom_id': (dish_product.uom_id or self.env.ref('uom.product_uom_unit')).id,
                    'description': '%s%s' % (line.dish_id.name, (' - %s' % line.custom_note) if line.custom_note else ''),
                    'source_type': 'internal', 'cost_basis': 'Menu %s: recipe cost per portion' % proposal.name,
                    'quantity': line.serving_share or 1.0, 'unit_cost': cost,
                    'unit_price': cost / (1.0 - margin) if cost else 0.0,
                })
            unit = self.env.ref('uom.product_uom_unit').id
            overhead = lead.esg_menu_overhead_per_guest
            if overhead:
                seq += 1
                rows.append({
                    'boq_line_id': boq.id, 'lead_id': lead.id, 'sequence': seq, 'component_id': False,
                    'product_uom_id': unit, 'description': _('Service & overheads per guest'),
                    'source_type': 'internal', 'cost_basis': 'Menu %s: overhead per guest' % proposal.name,
                    'quantity': 1.0, 'unit_cost': overhead, 'unit_price': overhead / (1.0 - margin)})
            built = sum(r['unit_price'] * r['quantity'] for r in rows) + proposal.extras_per_head
            if proposal.price_per_guest and proposal.price_per_guest > built + 0.01:
                seq += 1
                rows.append({
                    'boq_line_id': boq.id, 'lead_id': lead.id, 'sequence': seq, 'component_id': False,
                    'product_uom_id': unit, 'description': _('Minimum price per guest of the menu set'),
                    'source_type': 'internal', 'cost_basis': 'Menu %s: minimum price top-up' % proposal.name,
                    'quantity': 1.0, 'unit_cost': 0.0, 'unit_price': proposal.price_per_guest - built})
            if proposal.extras_per_head:
                rows.append({
                    'boq_line_id': boq.id, 'lead_id': lead.id, 'sequence': seq + 1, 'component_id': False,
                    'product_uom_id': self.env.ref('uom.product_uom_unit').id,
                    'description': _('Client customisation (agreed extras per guest)'), 'source_type': 'internal',
                    'cost_basis': 'Menu %s: customisation extras' % proposal.name, 'quantity': 1.0,
                    'unit_cost': 0.0, 'unit_price': proposal.extras_per_head})
            self.env['esg.boq.component.line'].create(rows)
            boq.invalidate_recordset(['unit_cost', 'unit_price'])
            lead.message_post(body=_(
                'Menu %(p)s costed on the BOQ (%(svc)s): cost %(cost).2f per guest, BOQ price %(price).2f '
                'per guest at the enquiry margin; client price %(offer).2f per guest.',
                p=proposal.name, svc=product.display_name, cost=boq.unit_cost, price=boq.unit_price,
                offer=proposal.price_per_guest or (proposal.price_per_head + proposal.extras_per_head)))
        return True


class ProductTemplateEventMenu(models.Model):
    _inherit = 'product.template'

    esg_event_menu = fields.Boolean(string='Event Catering Menu Service', copy=False,
                                    help='The per-guest service that carries a client\'s event menu on the BOQ.')
