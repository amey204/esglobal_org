# -*- coding: utf-8 -*-
"""Meal types master: the meals a catering contract can serve.

Breakfast, lunch, dinner, snack and midnight meal come as standard; the
catering team adds more (Iftar, Suhoor, packed lunch ...). Requirement
sheets, delivery points, menus, mandates, production and billing all read
their meal list from here, so a new meal type is planned and billed like the
standard ones.
"""
from .esg_menu_rotation import serves_text
from odoo import _, api, fields, models, tools
from odoo.exceptions import ValidationError

FALLBACK_MEALS = [('breakfast', 'Breakfast'), ('lunch', 'Lunch'), ('dinner', 'Dinner'),
                  ('snack', 'Snack / tea'), ('midnight', 'Midnight meal')]


class EsgCateringMealType(models.Model):
    _name = 'esg.catering.meal.type'
    _description = 'Catering Meal Type'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True, help='Technical key, lower case, no spaces (e.g. iftar). Not changed later.')
    short_code = fields.Char(string='Short', size=3, help='Shown on the planning board, e.g. B, L, D.')
    sequence = fields.Integer(default=10, help='Order meals are listed and served in the day.')
    default_window = fields.Char(string='Usual Delivery Window', help='e.g. 05:30-06:30')
    ramadan_only = fields.Boolean(string='Ramadan')
    active = fields.Boolean(default=True)

    _code_unique = models.Constraint('UNIQUE(code)', 'This meal code already exists.')

    @api.constrains('code')
    def _check_code(self):
        for meal in self:
            if not meal.code or meal.code != meal.code.strip().lower() or ' ' in meal.code or meal.code == 'event':
                raise ValidationError(_('Meal code must be lower case, without spaces, and not "event".'))

    def write(self, vals):
        if 'code' in vals and any(meal.code != vals['code'] for meal in self):
            used = self.env['esg.catering.menu.line'].search_count([('meal', 'in', self.mapped('code'))])
            if used:
                raise ValidationError(_('This meal is already used on menus; its code cannot change.'))
        res = super().write(vals)
        self.env.registry.clear_cache()
        return res

    @api.model_create_multi
    def create(self, vals_list):
        res = super().create(vals_list)
        self.env.registry.clear_cache()
        return res

    def unlink(self):
        res = super().unlink()
        self.env.registry.clear_cache()
        return res

    @api.model
    @tools.ormcache()
    def _esg_meal_rows(self):
        """((code, name, short, window), ...) for every meal type, active first, in serving order."""
        self = self.sudo().with_context(active_test=False)
        meals = self.search([], order='active desc, sequence, id')
        return tuple((m.code, m.name, m.short_code or (m.name or m.code)[:1].upper(), m.default_window or '')
                     for m in meals)


def _rows(env):
    fallback = tuple((c, n, n[:1], '') for c, n in FALLBACK_MEALS)
    registry = env.registry
    if 'esg.catering.meal.type' not in registry:
        return fallback
    if not getattr(registry, '_esg_meal_table_ok', False):
        # During install / upgrade the table may not exist yet.
        if not tools.sql.table_exists(env.cr, 'esg_catering_meal_type') or \
                not tools.sql.column_exists(env.cr, 'esg_catering_meal_type', 'short_code'):
            return fallback
        registry._esg_meal_table_ok = True
    rows = env['esg.catering.meal.type']._esg_meal_rows()
    known = {r[0] for r in rows}
    return rows + tuple((c, n, n[:1], '') for c, n in FALLBACK_MEALS if c not in known)


def meal_selection(env):
    return [(r[0], r[1]) for r in _rows(env)]


def meal_label(env, code):
    return dict(meal_selection(env)).get(code, code or '')


def meal_order(env):
    return {r[0]: index for index, r in enumerate(_rows(env))}


def meal_short(env, code):
    if code == 'event':
        return 'E'
    return {r[0]: r[2] for r in _rows(env)}.get(code, (code or '?')[:1].upper())


def meal_window(env, code):
    return {r[0]: r[3] for r in _rows(env)}.get(code, '')


def _selection(model):
    return meal_selection(model.env)


class EsgCateringMenuCycle(models.Model):
    """Menu cycle patterns: how the menu repeats (day-by-day, alternating weeks, 4-week ...)."""
    _name = 'esg.catering.menu.cycle'
    _description = 'Menu Cycle Pattern'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    mode = fields.Selection([('days', 'Day-by-day'), ('weeks', 'By week (Monday-Sunday)')], required=True,
                            default='weeks',
                            help='By week: menu days 1-7 are week 1 Monday-Sunday, 8-14 week 2, and so on.')
    length = fields.Integer(string='Cycle Length', default=2,
                            help='Weeks (by week) or days (day-by-day) before the menu starts again.')
    description = fields.Char(help='e.g. Week 1 = Week 3, Week 2 = Week 4')
    week_map = fields.Text(string='How the Weeks Repeat', compute='_compute_week_map')

    @api.depends('mode', 'length')
    def _compute_week_map(self):
        for cycle in self:
            if cycle.mode != 'weeks' or not cycle.length:
                cycle.week_map = _('Menu day 1 to %s, then it starts again.', cycle.length or '?')
                continue
            lines = []
            for week in range(1, cycle.length + 1):
                lines.append(_('Menu week %(w)s: %(s)s', w=week, s=serves_text(cycle.length, week)))
            if cycle.length < 5:
                lines.append(_('Menu week 5: %s (a copy of week 1 unless changed)', serves_text(cycle.length, 5)))
            cycle.week_map = '\n'.join(lines)
