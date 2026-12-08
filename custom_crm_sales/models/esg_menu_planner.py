# -*- coding: utf-8 -*-
"""Industrial menu cycle: a compact week-by-day grid and quick planning.

A 4-week Monday-to-Friday cycle is 20 days x meals x courses -- hundreds of
lines. The grid shows each menu week as one table (meal / course down, days
across); the planner fills a day (or several days of staples) in one go, and
copies a whole week onto another week.
"""
from collections import OrderedDict
from datetime import date, timedelta

from dateutil.relativedelta import relativedelta

from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .esg_menu_rotation import menu_week_for, serves_text
from .esg_meal_type import _selection as _meal_selection_fn, meal_label, meal_order

DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
DAY_FIELDS = ['plan_mon', 'plan_tue', 'plan_wed', 'plan_thu', 'plan_fri', 'plan_sat', 'plan_sun']

GRID_CSS = Markup("""<style>
.esg-mg{font-size:13px;font-family:var(--o-font-family-sans-serif,system-ui,-apple-system,'Segoe UI',Roboto,Arial,sans-serif)}
.esg-mg *{font-family:inherit}
.esg-mg-week{margin:0 0 18px}
.esg-mg-head{display:flex;gap:10px;align-items:baseline;flex-wrap:wrap;margin:0 0 6px}
.esg-mg-head b{font-size:15px;color:#3E5741}
.esg-mg-head span{color:#6b746a;font-size:12px}
.esg-mg-scroll{overflow-x:auto}
.esg-mg table{border-collapse:separate;border-spacing:0;width:100%;min-width:640px;table-layout:fixed}
.esg-mg th,.esg-mg td{border-bottom:1px solid #e2e6df;border-right:1px solid #eef1ec;padding:5px 7px;vertical-align:top}
.esg-mg thead th{background:#4E6B51;color:#fff;font-weight:600;text-align:left;position:sticky;top:0}
.esg-mg thead th:first-child{width:130px;border-top-left-radius:8px}
.esg-mg thead th:last-child{border-top-right-radius:8px}
.esg-mg tr.esg-mg-meal td{background:#e9efe8;color:#2f4232;font-weight:700;text-transform:uppercase;letter-spacing:.06em;font-size:11px}
.esg-mg td.esg-mg-course{color:#6b746a;font-weight:600;background:#fafbf9}
.esg-mg .esg-mg-d{display:block;line-height:1.35}.esg-mg a.esg-mg-bom{color:#8a958d;text-decoration:none;font-size:.85em;margin-left:2px}.esg-mg a.esg-mg-bom:hover{color:#4e6b51}
.esg-mg .esg-mg-v{display:inline-block;width:7px;height:7px;border-radius:50%;background:#2f7a35;margin-right:4px;vertical-align:middle}
.esg-mg .esg-mg-x{text-decoration:line-through;color:#A9473F}
.esg-mg .esg-mg-c{color:#b26b00}
.esg-mg td.esg-mg-empty{background:repeating-linear-gradient(45deg,#fff,#fff 6px,#f6f6f3 6px,#f6f6f3 12px)}
.esg-mg-sum{color:#6b746a;font-size:12px;margin:0 0 10px}
</style>""")


def _dish_bom(env, dish, cache):
    """Id of the dish's recipe (bill of materials), when manufacturing is installed."""
    if not dish or 'ecs_product_id' not in dish._fields or 'mrp.bom' not in env:
        return False
    if dish.id not in cache:
        product = dish.ecs_product_id
        bom = env['mrp.bom'].sudo()._bom_find(product, company_id=env.company.id).get(product) if product else False
        cache[dish.id] = bom.id if bom else False
    return cache[dish.id]


def _week_table(env, wlines, days_used, title, sub):
    order = meal_order(env)
    bom_cache = {}
    out = [Markup('<div class="esg-mg-week"><div class="esg-mg-head"><b>%s</b><span>%s</span></div>'
                  '<div class="esg-mg-scroll"><table><thead><tr><th></th>') % (title, sub)]
    for d in days_used:
        out.append(Markup('<th>%s</th>') % DAYS[d])
    out.append(Markup('</tr></thead><tbody>'))
    meals = sorted(set(wlines.mapped('meal')), key=lambda m: order.get(m, 99))
    for meal in meals:
        out.append(Markup('<tr class="esg-mg-meal"><td colspan="%s">%s</td></tr>') % (
            len(days_used) + 1, meal_label(env, meal)))
        mlines = wlines.filtered(lambda l, m=meal: l.meal == m)
        courses = OrderedDict()
        for line in mlines.sorted(lambda l: ((l.course_id.sequence if l.course_id else 999), l.sequence, l.id)):
            courses.setdefault(line.course_id.name or _('Other'), []).append(line)
        for course, clines in courses.items():
            out.append(Markup('<tr><td class="esg-mg-course">%s</td>') % course)
            for d in days_used:
                cell = [l for l in clines if (max(l.day or 1, 1) - 1) % 7 == d]
                if not cell:
                    out.append(Markup('<td class="esg-mg-empty"></td>'))
                    continue
                parts = []
                for l in cell:
                    cls = 'esg-mg-d'
                    if l.feedback == 'rejected':
                        cls += ' esg-mg-x'
                    elif l.feedback == 'change':
                        cls += ' esg-mg-c'
                    dot = Markup('<i class="esg-mg-v" title="Veg"></i>') if l.is_veg else ''
                    bom = _dish_bom(env, l.dish_id, bom_cache)
                    link = Markup(' <a class="esg-mg-bom" href="/odoo/mrp.bom/%s" '
                                  'title="Open the recipe (BOM)">&#8599;</a>') % bom if bom else ''
                    parts.append(Markup('<span class="%s">%s%s%s</span>') % (cls, dot, l.dish_id.name or l.dish, link))
                out.append(Markup('<td>%s</td>') % Markup('').join(parts))
            out.append(Markup('</tr>'))
    out.append(Markup('</tbody></table></div></div>'))
    return out


def _contract_start(owner):
    for name in ('expected_start_date', 'esg_expected_start_date'):
        if name in owner._fields and owner[name]:
            return owner[name]
    return False


def month_mondays(view):
    """The calendar weeks (Monday to Sunday) that touch a month 'YYYY-MM', as their Mondays."""
    year, month = (int(x) for x in view.split('-'))
    first = date(year, month, 1)
    last = (first + relativedelta(months=1)) - timedelta(days=1)
    monday = first - timedelta(days=first.weekday())
    out = []
    while monday <= last:
        out.append(monday)
        monday += timedelta(days=7)
    return out


def rotation_length(owner):
    cycle = owner.esg_cat_cycle_id if 'esg_cat_cycle_id' in owner._fields else False
    if cycle and cycle.mode == 'weeks' and cycle.length:
        return cycle.length
    return max(1, max(owner.esg_cat_menu_line_ids.mapped('cycle_week') or [1]))


def resolve_menu_week(owner, view, week, source=False):
    """(menu week, Monday or False) for a choice of month + week, or menu cycle + menu week.
    A week of a month serves the menu week of its rotation; as a source, an empty week 5 means week 1."""
    week = int(week or 1)
    if not view or not view[:1].isdigit():
        return week, False
    mondays = month_mondays(view)
    if week > len(mondays):
        raise UserError(_('%(m)s has %(n)s weeks.', m=mondays[-1].strftime('%B %Y'), n=len(mondays)))
    monday = mondays[week - 1]
    menu_week = menu_week_for(rotation_length(owner), monday)
    if source and menu_week == 5 and not owner.esg_cat_menu_line_ids.filtered(lambda l: l.cycle_week == 5):
        menu_week = 1
    return menu_week, monday


def menu_grid_html(owner, view=None, week=None):
    """One table per menu week: rows = meal, then course; columns = weekdays used.
    view 'YYYY-MM': the contract weeks of that month instead, each with the menu week it serves."""
    lines = owner.esg_cat_menu_line_ids
    if not lines:
        return Markup('<p class="text-muted">%s</p>') % _(
            'No menu yet. Load a standard menu or use Plan a Day to fill it.')
    env = owner.env
    cycle = owner.esg_cat_cycle_id if 'esg_cat_cycle_id' in owner._fields else False
    length = cycle.length if cycle and cycle.mode == 'weeks' and cycle.length else \
        max(1, max(lines.mapped('cycle_week') or [1]))
    days_used = sorted({(max(l.day or 1, 1) - 1) % 7 for l in lines})
    if all(d < 5 for d in days_used):
        days_used = list(range(5))
    out = [GRID_CSS, Markup('<div class="esg-mg">')]
    start = _contract_start(owner)
    only = int(week) if week and str(week).isdigit() else 0
    if view and view[:1].isdigit() and start:
        first = date(*(int(x) for x in view.split('-')), 1)
        anchor = start - timedelta(days=start.weekday())
        out.append(Markup('<div class="esg-mg-sum">%s</div>') % _(
            '%(m)s · %(l)s-week rotation from %(s)s', m=first.strftime('%B %Y'), l=length, s=start.strftime('%d %b %Y')))
        shown = 0
        mondays = month_mondays(view)
        if only and only > len(mondays):
            out.append(Markup('<p class="text-muted">%s</p>') % _(
                '%(m)s has %(n)s weeks.', m=first.strftime('%B %Y'), n=len(mondays)))
            mondays = []
        for row, monday in enumerate(mondays, 1):
            if only and row != only:
                continue
            week_no = (monday - anchor).days // 7 + 1
            if week_no >= 1:
                menu_week = menu_week_for(length, monday)
                if menu_week == 5 and not lines.filtered(lambda l: 29 <= (l.day or 1) <= 35):
                    menu_week = 1
                lo, hi = (menu_week - 1) * 7 + 1, menu_week * 7
                wlines = lines.filtered(lambda l: lo <= (l.day or 1) <= hi and (
                    not l.valid_from or l.valid_from <= monday + timedelta(days=6)) and (
                    not l.valid_to or l.valid_to >= monday))
                title = _('Week %(r)s · %(a)s – %(b)s', r=row, a=monday.strftime('%d %b'),
                          b=(monday + timedelta(days=6)).strftime('%d %b'))
                out += _week_table(env, wlines, days_used, title,
                                   _('serves menu week %(w)s · contract week %(n)s', w=menu_week, n=week_no))
                shown += 1
        if not shown and mondays:
            out.append(Markup('<p class="text-muted">%s</p>') % _('The contract has not started in this month.'))
        out.append(Markup('</div>'))
        return Markup('').join(out)
    weeks = OrderedDict()
    for line in lines.filtered(lambda l: not l.valid_to).sorted(lambda l: (l.cycle_week, l.day)):
        weeks.setdefault(line.cycle_week or 1, env['esg.catering.menu.line'])
        weeks[line.cycle_week or 1] |= line
    if view and view[:1] == 'w' and view[1:].isdigit():
        only = int(view[1:])
    if only:
        wlines = weeks.get(only, env['esg.catering.menu.line'])
        out.append(Markup('<div class="esg-mg-sum">%s</div>') % _(
            'Menu week %(w)s of %(l)s · %(d)s dishes · serves %(s)s', w=only, l=length, d=len(wlines),
            s=serves_text(length, only)))
        if wlines:
            out += _week_table(env, wlines, days_used, _('Week %s', only), _('serves %s', serves_text(length, only)))
        elif only == 5:
            out.append(Markup('<p class="text-muted">%s</p>') % _(
                'Menu week 5 has no dishes here: the weeks with a fifth Monday serve a copy of menu week 1, '
                'adjusted on the planning sheet.'))
        else:
            out.append(Markup('<p class="text-muted">%s</p>') % _(
                'Menu week %s has no dishes yet. Use Plan a Day or Copy a Week to fill it.', only))
        out.append(Markup('</div>'))
        return Markup('').join(out)
    out.append(Markup('<div class="esg-mg-sum">%s</div>') % _(
        '%(weeks)s menu week(s) · %(dishes)s dishes · %(veg)s veg · %(rej)s rejected',
        weeks=len(weeks), dishes=len(lines), veg=len(lines.filtered('is_veg')),
        rej=len(lines.filtered(lambda l: l.feedback == 'rejected'))))
    for week, wlines in weeks.items():
        served = ''
        if cycle and cycle.mode == 'weeks' and cycle.length:
            served = _('serves %s', serves_text(length, week))
        out += _week_table(env, wlines, days_used, _('Week %s', week), served)
    out.append(Markup('</div>'))
    return Markup('').join(out)


def _grid_view_selection(model):
    """Menu cycle, or a month (three months back to three years ahead) to see its contract weeks."""
    today = fields.Date.context_today(model)
    first = date(today.year, today.month, 1) - relativedelta(months=3)
    options = [('cycle', _('Menu cycle'))]
    for i in range(40):
        month = first + relativedelta(months=i)
        options.append((month.strftime('%Y-%m'), month.strftime('%B %Y')))
    return options


GRID_WEEKS = [('all', 'All weeks')] + [(str(n), 'Week %s' % n) for n in range(1, 7)]


COPY_WEEKS = [(str(n), 'Week %s' % n) for n in range(1, 6)]


def grid_target_week(owner):
    """The menu week the Week Grid shows on its own (a menu week, or the one a month's week serves)."""
    week = owner.esg_cat_grid_week
    if not week or week == 'all':
        return 0
    return resolve_menu_week(owner, owner.esg_cat_grid_view, week)[0]


def copy_menu_week(owner, src, dst):
    """Copy every dish of menu week src into menu week dst, replacing what dst had. Feedback is not copied."""
    length = rotation_length(owner)
    if src == dst:
        raise UserError(_('Pick another week to copy from.'))
    if dst > length and not (dst == 5 and length > 1):
        raise UserError(_('The menu rotation has %(l)s week(s), so menu week %(w)s is never served.', l=length, w=dst))
    lines = owner.esg_cat_menu_line_ids.filtered(lambda l: not l.valid_to)
    source = lines.filtered(lambda l: l.cycle_week == src and l.feedback != 'rejected')
    if not source:
        raise UserError(_('Week %s has no dishes to copy.', src))
    commands = [fields.Command.unlink(l.id) for l in lines.filtered(lambda l: l.cycle_week == dst)]
    offset = (dst - src) * 7
    for vals in source._esg_copy_values():
        vals.update(day=vals['day'] + offset, sampled=False, feedback_id=False, feedback=False,
                    feedback_note=False, score_taste=False, score_portion=False,
                    score_presentation=False, score_temperature=False)
        commands.append(fields.Command.create(vals))
    owner.write({'esg_cat_menu_line_ids': commands})
    owner.message_post(body=_('Menu week %(s)s copied into menu week %(d)s (%(n)s dishes).', s=src, d=dst,
                              n=len(source)))
    return True


class EsgMenuGridLead(models.Model):
    _inherit = 'crm.lead'

    esg_cat_menu_grid = fields.Html(compute='_compute_esg_cat_menu_grid', sanitize=False, string='Menu Grid')
    esg_cat_grid_view = fields.Selection(selection=lambda self: _grid_view_selection(self), string='Show',
                                         default='cycle', copy=False,
                                         help='The menu cycle, or a month: its contract weeks and the menu week each one serves.')
    esg_cat_grid_week = fields.Selection(GRID_WEEKS, string='Week', default='all', copy=False,
                                         help='With the menu cycle: a menu week. With a month: the n-th week '
                                              '(Monday to Sunday) of that month.')
    esg_cat_copy_from = fields.Selection(COPY_WEEKS, string='Copy from', default='1', copy=False)
    esg_cat_copy_target = fields.Char(compute='_compute_esg_cat_copy_target')

    @api.depends('esg_cat_grid_view', 'esg_cat_grid_week', 'esg_cat_cycle_id')
    def _compute_esg_cat_copy_target(self):
        for record in self:
            try:
                week = grid_target_week(record)
            except UserError:
                week = 0
            record.esg_cat_copy_target = _('menu week %s', week) if week else False

    def action_esg_copy_into_week(self):
        self.ensure_one()
        if 'state' in self._fields and self._name == 'sale.order' and self.state == 'sale':
            raise UserError(_('This order is confirmed: change a planned menu week from its planning sheet.'))
        target = grid_target_week(self)
        if not target:
            raise UserError(_('Pick the week to fill first.'))
        copy_menu_week(self, int(self.esg_cat_copy_from or 1), target)
        return True

    @api.depends('esg_cat_menu_line_ids', 'esg_cat_menu_line_ids.dish', 'esg_cat_menu_line_ids.day',
                 'esg_cat_menu_line_ids.meal', 'esg_cat_menu_line_ids.feedback', 'esg_cat_grid_view',
                 'esg_cat_grid_week', 'esg_cat_cycle_id')
    def _compute_esg_cat_menu_grid(self):
        for record in self:
            record.esg_cat_menu_grid = menu_grid_html(record, record.esg_cat_grid_view, record.esg_cat_grid_week)

    def action_esg_menu_planner(self):
        self.ensure_one()
        return self.env['esg.catering.menu.planner']._esg_open(self, self.env.context.get('esg_planner_mode', 'day'))


class EsgMenuGridOrder(models.Model):
    _inherit = 'sale.order'

    esg_cat_menu_grid = fields.Html(compute='_compute_esg_cat_menu_grid', sanitize=False, string='Menu Grid')
    esg_cat_grid_view = fields.Selection(selection=lambda self: _grid_view_selection(self), string='Show',
                                         default='cycle', copy=False,
                                         help='The menu cycle, or a month: its contract weeks and the menu week each one serves.')
    esg_cat_grid_week = fields.Selection(GRID_WEEKS, string='Week', default='all', copy=False,
                                         help='With the menu cycle: a menu week. With a month: the n-th week '
                                              '(Monday to Sunday) of that month.')
    esg_cat_copy_from = fields.Selection(COPY_WEEKS, string='Copy from', default='1', copy=False)
    esg_cat_copy_target = fields.Char(compute='_compute_esg_cat_copy_target')

    @api.depends('esg_cat_grid_view', 'esg_cat_grid_week', 'esg_cat_cycle_id')
    def _compute_esg_cat_copy_target(self):
        for record in self:
            try:
                week = grid_target_week(record)
            except UserError:
                week = 0
            record.esg_cat_copy_target = _('menu week %s', week) if week else False

    def action_esg_copy_into_week(self):
        self.ensure_one()
        if 'state' in self._fields and self._name == 'sale.order' and self.state == 'sale':
            raise UserError(_('This order is confirmed: change a planned menu week from its planning sheet.'))
        target = grid_target_week(self)
        if not target:
            raise UserError(_('Pick the week to fill first.'))
        copy_menu_week(self, int(self.esg_cat_copy_from or 1), target)
        return True

    @api.depends('esg_cat_menu_line_ids', 'esg_cat_menu_line_ids.dish', 'esg_cat_menu_line_ids.day',
                 'esg_cat_menu_line_ids.meal', 'esg_cat_menu_line_ids.feedback', 'esg_cat_grid_view',
                 'esg_cat_grid_week', 'esg_cat_cycle_id')
    def _compute_esg_cat_menu_grid(self):
        for record in self:
            record.esg_cat_menu_grid = menu_grid_html(record, record.esg_cat_grid_view, record.esg_cat_grid_week)


class EsgMenuPlanner(models.TransientModel):
    _name = 'esg.catering.menu.planner'
    _description = 'Menu Cycle Planner'

    mode = fields.Selection([('day', 'Plan a Day'), ('copy', 'Copy a Week')], default='day', required=True)
    lead_id = fields.Many2one('crm.lead', required=True, ondelete='cascade')
    company_id = fields.Many2one(related='lead_id.company_id')
    week = fields.Integer(string='Menu Week', default=1, required=True)
    plan_mon = fields.Boolean(string='Mon', default=True)
    plan_tue = fields.Boolean(string='Tue')
    plan_wed = fields.Boolean(string='Wed')
    plan_thu = fields.Boolean(string='Thu')
    plan_fri = fields.Boolean(string='Fri')
    plan_sat = fields.Boolean(string='Sat')
    plan_sun = fields.Boolean(string='Sun')
    meal = fields.Selection(selection=_meal_selection_fn, default='lunch')
    dish_ids = fields.Many2many('esg.catering.dish', 'esg_menu_planner_dish_rel', 'planner_id', 'dish_id',
                                string='Dishes', domain="[('company_id', 'in', [company_id, False])]")
    replace = fields.Boolean(string='Replace what is already planned',
                             help='Day plan: clear this meal on the chosen days first. '
                                  'Copy: clear the target week first.')
    to_week = fields.Integer(string='Copy to Week')
    existing = fields.Html(compute='_compute_existing', sanitize=False)
    # Copy a Week: pick a month and its week (or the menu cycle and a menu week), from and to.
    from_month = fields.Selection(selection=lambda self: _grid_view_selection(self), string='From Month',
                                  default='cycle')
    from_week = fields.Selection(GRID_WEEKS[1:], string='From Week', default='1')
    to_month = fields.Selection(selection=lambda self: _grid_view_selection(self), string='To Month',
                                default='cycle')
    to_week_sel = fields.Selection(GRID_WEEKS[1:], string='To Week', default='2')
    copy_summary = fields.Html(compute='_compute_copy_summary', sanitize=False)

    @api.onchange('from_month', 'from_week', 'to_month', 'to_week_sel')
    def _onchange_copy_choice(self):
        for wiz in self.filtered(lambda w: w.mode == 'copy' and w.lead_id):
            try:
                wiz.week = resolve_menu_week(wiz.lead_id, wiz.from_month, wiz.from_week, source=True)[0]
                wiz.to_week = resolve_menu_week(wiz.lead_id, wiz.to_month, wiz.to_week_sel)[0]
            except UserError:
                pass

    @api.depends('from_month', 'from_week', 'to_month', 'to_week_sel', 'lead_id')
    def _compute_copy_summary(self):
        for wiz in self:
            if wiz.mode != 'copy' or not wiz.lead_id:
                wiz.copy_summary = False
                continue
            length = rotation_length(wiz.lead_id)
            share = wiz.lead_id.esg_menu_share_ids[:1] if 'esg_menu_share_ids' in wiz.lead_id._fields else False
            weeks = ', '.join(_('week %(w)s = %(s)s', w=w, s=serves_text(length, w)) for w in range(1, length + 1))
            parts = [Markup('<div class="mb-1"><b>%s</b> %s</div>') % (
                _('Menu rotation: %s week(s)%s.', length, _(' (from the client menu planner)') if share else ''),
                weeks + ('; ' + _('a fifth week serves menu week 5') if 1 < length < 5 else ''))]
            try:
                for label, month, week, source in ((_('From'), wiz.from_month, wiz.from_week, True),
                                                   (_('To'), wiz.to_month, wiz.to_week_sel, False)):
                    menu_week, monday = resolve_menu_week(wiz.lead_id, month, week, source=source)
                    when = _('%(a)s – %(b)s', a=monday.strftime('%d %b %Y'),
                             b=(monday + timedelta(days=6)).strftime('%d %b')) if monday else _('menu cycle')
                    parts.append(Markup('<div><b>%s</b> %s: menu week %s · serves %s</div>') % (
                        label, when, menu_week, serves_text(length, menu_week)))
                src, dst = (resolve_menu_week(wiz.lead_id, wiz.from_month, wiz.from_week, source=True)[0],
                            resolve_menu_week(wiz.lead_id, wiz.to_month, wiz.to_week_sel)[0])
                if src == dst:
                    parts.append(Markup('<div class="text-danger">%s</div>') % _(
                        'Both weeks serve menu week %s: pick a week that serves another menu week.', src))
                elif dst > length and not (dst == 5 and length > 1):
                    parts.append(Markup('<div class="text-danger">%s</div>') % _(
                        'The rotation has %(l)s menu week(s): menu week %(w)s is never served. Change the menu '
                        'rotation in the client menu planner first.', l=length, w=dst))
            except UserError as err:
                parts.append(Markup('<div class="text-danger">%s</div>') % err.args[0])
            wiz.copy_summary = Markup('').join(parts)

    @api.model
    def _esg_open(self, lead, mode):
        weeks = lead.esg_cat_menu_line_ids.mapped('cycle_week')
        vals = {'lead_id': lead.id, 'mode': mode, 'week': max(weeks) if weeks else 1}
        if mode == 'copy':
            vals.update(week=min(weeks) if weeks else 1, to_week=(max(weeks) + 1) if weeks else 2)
            start = _contract_start(lead)
            month = start.strftime('%Y-%m') if start else 'cycle'
            if month != 'cycle' and month not in dict(_grid_view_selection(self)):
                month = 'cycle'
            length = rotation_length(lead)
            filled = set(weeks)
            target = next((w for w in range(2, length + 1) if w not in filled), min(2, length) if length > 1 else 1)
            vals.update(from_month='cycle', to_month='cycle', from_week='1', to_week_sel=str(target))
        planner = self.create(vals)
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': planner.id,
                'view_mode': 'form', 'target': 'new',
                'name': _('Plan a Day') if mode == 'day' else _('Copy a Week')}

    def _days(self):
        return [i for i, f in enumerate(DAY_FIELDS) if self[f]]

    @api.depends('week', 'meal', 'mode', *DAY_FIELDS)
    def _compute_existing(self):
        for wiz in self:
            if wiz.mode != 'day' or not wiz.lead_id:
                wiz.existing = False
                continue
            days = [(wiz.week - 1) * 7 + d + 1 for d in wiz._days()]
            lines = wiz.lead_id.esg_cat_menu_line_ids.filtered(lambda l: l.day in days and l.meal == wiz.meal)
            if not lines:
                wiz.existing = Markup('<span class="text-muted">%s</span>') % _('Nothing planned yet for this.')
                continue
            rows = Markup('').join(Markup('<li><b>%s</b> · %s · %s</li>') % (
                DAYS[(l.day - 1) % 7], l.course_id.name or '', l.dish_id.name or l.dish) for l in lines)
            wiz.existing = Markup('<ul class="mb-0">%s</ul>') % rows

    def _owner_lines(self):
        return self.lead_id.esg_cat_menu_line_ids

    def action_apply(self):
        self.ensure_one()
        if self.week < 1:
            raise UserError(_('Menu weeks start at 1.'))
        return self.action_apply_day() if self.mode == 'day' else self.action_apply_copy()

    def action_apply_day(self):
        days = self._days()
        if not days:
            raise UserError(_('Tick at least one day.'))
        if not self.dish_ids:
            raise UserError(_('Choose the dishes.'))
        targets = [(self.week - 1) * 7 + d + 1 for d in days]
        if self.replace:
            self._owner_lines().filtered(lambda l: l.day in targets and l.meal == self.meal).unlink()
        commands = []
        for day in targets:
            for seq, dish in enumerate(self.dish_ids.sorted(lambda d: (d.course_id.sequence, d.name))):
                commands.append(fields.Command.create({
                    'day': day, 'meal': self.meal, 'dish_id': dish.id, 'dish': dish.name,
                    'course_id': dish.course_id.id, 'cuisine_id': dish.cuisine_id.id, 'is_veg': dish.is_veg,
                    'portion': dish.portion, 'calories': dish.calories, 'allergens': dish.allergens,
                    'diet': dish.diet, 'sequence': (seq + 1) * 10}))
        self.lead_id.write({'esg_cat_menu_line_ids': commands})
        return {'type': 'ir.actions.act_window_close'}

    def action_apply_copy(self):
        if self.from_month or self.to_month:
            self.week = resolve_menu_week(self.lead_id, self.from_month, self.from_week, source=True)[0]
            self.to_week = resolve_menu_week(self.lead_id, self.to_month, self.to_week_sel)[0]
            if self.to_week == self.week:
                raise UserError(_('Both weeks serve menu week %s: pick a week that serves another menu week.',
                                  self.week))
            length = rotation_length(self.lead_id)
            if self.to_week > length and not (self.to_week == 5 and length > 1):
                raise UserError(_('The rotation has %(l)s menu week(s): menu week %(w)s is never served. Change '
                                  'the menu rotation in the client menu planner first.', l=length, w=self.to_week))
        if self.to_week < 1 or self.to_week == self.week:
            raise UserError(_('Choose a different week to copy to.'))
        src = self._owner_lines().filtered(lambda l: l.cycle_week == self.week and l.feedback != 'rejected')
        if not src:
            raise UserError(_('Week %s has no dishes to copy.', self.week))
        offset = (self.to_week - self.week) * 7
        if self.replace:
            self._owner_lines().filtered(lambda l: l.cycle_week == self.to_week).unlink()
        commands = []
        for vals in src._esg_copy_values():
            vals.update(day=vals['day'] + offset, sampled=False, feedback_id=False, feedback=False,
                        feedback_note=False, score_taste=False, score_portion=False,
                        score_presentation=False, score_temperature=False)
            commands.append(fields.Command.create(vals))
        self.lead_id.write({'esg_cat_menu_line_ids': commands})
        return {'type': 'ir.actions.act_window_close'}
