"""Day menus: one row per menu week, day and meal with its dishes as tags.

Typing dishes into a day's meal creates (or removes) the menu lines behind it, so a menu is filled in a few
dozen rows instead of hundreds of lines. The detailed lines (feedback, scores, portions) stay available.
"""
from odoo import _, api, fields, models

from .esg_meal_type import meal_order

DAY_NAMES = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']


class EsgMenuSlot(models.Model):
    _name = 'esg.catering.menu.slot'
    _description = 'Day Menu (menu week, day and meal)'
    _order = 'day, meal_sequence, id'

    lead_id = fields.Many2one('crm.lead', ondelete='cascade', index=True)
    order_id = fields.Many2one('sale.order', ondelete='cascade', index=True)
    company_id = fields.Many2one('res.company', compute='_compute_company', store=True)
    day = fields.Integer(required=True)
    meal = fields.Char(required=True)
    meal_sequence = fields.Integer()
    cycle_week = fields.Integer(string='Menu Week', compute='_compute_labels', store=True)
    weekday = fields.Char(string='Day', compute='_compute_labels', store=True)
    meal_label = fields.Char(string='Meal', compute='_compute_labels', store=True)
    dish_ids = fields.Many2many('esg.catering.dish', string='Dishes', compute='_compute_dishes',
                                inverse='_inverse_dishes', domain="[('company_id', 'in', [company_id, False])]")
    dish_count = fields.Integer(compute='_compute_dishes', string='#')

    _slot_unique = models.Constraint('UNIQUE(lead_id, order_id, day, meal)', 'One row per day and meal.')

    @api.depends('lead_id.company_id', 'order_id.company_id')
    def _compute_company(self):
        for slot in self:
            slot.company_id = (slot.lead_id or slot.order_id).company_id

    @api.depends('day', 'meal')
    def _compute_labels(self):
        from .esg_meal_type import meal_label
        for slot in self:
            day = max(slot.day or 1, 1)
            slot.cycle_week = (day - 1) // 7 + 1
            slot.weekday = _(DAY_NAMES[(day - 1) % 7])
            slot.meal_label = meal_label(self.env, slot.meal)

    def _owner(self):
        return self.lead_id or self.order_id

    def _lines(self):
        self.ensure_one()
        return self._owner().esg_cat_menu_line_ids.filtered(
            lambda l: l.day == self.day and l.meal == self.meal and not l.valid_to and l.feedback != 'rejected')

    def _compute_dishes(self):
        for slot in self:
            lines = slot._lines() if slot._owner() else self.env['esg.catering.menu.line']
            slot.dish_ids = lines.sorted(lambda l: ((l.course_id.sequence if l.course_id else 999),
                                                    l.sequence, l.id)).dish_id
            slot.dish_count = len(lines)

    def _inverse_dishes(self):
        for slot in self:
            owner = slot._owner()
            lines = slot._lines()
            current = lines.dish_id
            wanted = slot.dish_ids
            commands = [fields.Command.unlink(l.id) for l in lines.filtered(lambda l: l.dish_id not in wanted)]
            for seq, dish in enumerate((wanted - current).sorted(lambda d: (d.course_id.sequence, d.name)),
                                       len(current) + 1):
                commands.append(fields.Command.create({
                    'day': slot.day, 'meal': slot.meal, 'dish_id': dish.id, 'dish': dish.name,
                    'course_id': dish.course_id.id, 'cuisine_id': dish.cuisine_id.id, 'is_veg': dish.is_veg,
                    'portion': dish.portion, 'calories': dish.calories, 'allergens': dish.allergens,
                    'diet': dish.diet, 'sequence': seq * 10}))
            if commands:
                owner.with_context(esg_no_slot_sync=True).write({'esg_cat_menu_line_ids': commands})


class EsgMenuSlotOwner(models.AbstractModel):
    _name = 'esg.catering.menu.slot.owner'
    _description = 'Day menu rows on an enquiry or order'

    def _esg_slot_weeks(self):
        self.ensure_one()
        cycle = self.esg_cat_cycle_id
        lines = self.esg_cat_menu_line_ids
        weeks = cycle.length if cycle and cycle.mode == 'weeks' and cycle.length else \
            max([1] + [(l.day - 1) // 7 + 1 for l in lines])
        result = list(range(1, min(max(weeks, 1), 5) + 1))
        if 5 not in result and lines.filtered(lambda l: 29 <= l.day <= 35):
            result.append(5)
        return result

    def _esg_sync_slots(self):
        Slot = self.env['esg.catering.menu.slot'].sudo()
        field = 'lead_id' if self._name == 'crm.lead' else 'order_id'
        order = meal_order(self.env)
        for owner in self:
            days_per_week = int(owner.esg_cat_service_days or 7) if 'esg_cat_service_days' in owner._fields else 7
            meals = owner.esg_cat_meal_type_ids.mapped('code') or sorted(set(owner.esg_cat_menu_line_ids.mapped('meal')))
            if not meals:
                continue
            wanted = {((w - 1) * 7 + d + 1, m) for w in owner._esg_slot_weeks() for d in range(days_per_week)
                      for m in meals}
            wanted |= {(l.day, l.meal) for l in owner.esg_cat_menu_line_ids}
            slots = Slot.search([(field, '=', owner.id)])
            have = {(s.day, s.meal): s for s in slots}
            Slot.create([{field: owner.id, 'day': d, 'meal': m, 'meal_sequence': order.get(m, 99)}
                         for d, m in sorted(wanted) if (d, m) not in have])
            slots.filtered(lambda s: (s.day, s.meal) not in wanted).unlink()

    @api.model
    def _esg_sync_all_slots(self):
        for model in ('crm.lead', 'sale.order'):
            self.env[model].sudo().search([('esg_cat_menu_line_ids', '!=', False)])._esg_sync_slots()
        return True


class CrmLeadMenuSlot(models.Model):
    _name = 'crm.lead'
    _inherit = ['crm.lead', 'esg.catering.menu.slot.owner']

    esg_cat_slot_ids = fields.One2many('esg.catering.menu.slot', 'lead_id', string='Day Menus')
    esg_cat_menu_locked = fields.Boolean(compute='_compute_esg_cat_menu_locked',
                                         help='The contract is a confirmed sales order: the menu changes week by week '
                                              'from the planning, not on the enquiry.')

    def _compute_esg_cat_menu_locked(self):
        for lead in self:
            shares = self.env['esg.menu.cycle.share'].sudo().search([('lead_id', '=', lead.id)]) if lead.id else False
            if shares:
                lead.esg_cat_menu_locked = all(share.state == 'closed' for share in shares)
            else:
                lead.esg_cat_menu_locked = bool(lead.order_ids.filtered(lambda o: o.state == 'sale')) \
                    if 'order_ids' in lead._fields else False

    def write(self, vals):
        result = super().write(vals)
        if not self.env.context.get('esg_no_slot_sync') and \
                {'esg_cat_menu_line_ids', 'esg_cat_cycle_id', 'esg_cat_meal_type_ids', 'esg_cat_service_days'} & set(vals):
            self._esg_sync_slots()
        return result

    def action_esg_build_day_menus(self):
        self._esg_sync_slots()
        return True


class SaleOrderMenuSlot(models.Model):
    _name = 'sale.order'
    _inherit = ['sale.order', 'esg.catering.menu.slot.owner']

    esg_cat_slot_ids = fields.One2many('esg.catering.menu.slot', 'order_id', string='Day Menus')

    def write(self, vals):
        result = super().write(vals)
        if not self.env.context.get('esg_no_slot_sync') and \
                {'esg_cat_menu_line_ids', 'esg_cat_cycle_id', 'esg_cat_meal_type_ids'} & set(vals):
            self._esg_sync_slots()
        return result

    def action_esg_build_day_menus(self):
        self._esg_sync_slots()
        return True
