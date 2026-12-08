"""Industrial contracts: plan the pattern once, run it week by week.

A contract of several months is not planned as one job. The planning sheet holds the contract plan, done
once and revised when the contract changes:

* contract dates, menu type and minimum headcount (editable here when Sales did not fill them);
* delivery points, per meal: heads, delivery window, service days and the kitchen that cooks them. These are
  the contract baselines that generate the daily lines, so a change here (a split location, a new kitchen,
  a different headcount) reaches every future day that the client has not changed;
* the menu cycle as a grid per cycle week, with the days that have no menu marked;
* the recipes per head for every dish of the cycle (see order_planning_ops).

Marking the sheet Planned approves the template. Week plans are then opened automatically for each coming
week, as early as the sheet's lead times require. A week plan shows that week's heads per point and day,
the cycle week's menu and the exceptions (menu or recipe missing, headcount changes, below minimum, team on
leave or double booked, public holidays, points without a kitchen). Only weeks the planner confirms are
bought for and produced.
"""
import time
from collections import defaultdict
from datetime import timedelta

from markupsafe import escape as e

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.custom_crm_sales.models.esg_menu_rotation import has_fifth_week, menu_week_for

from .common import local_today

# Dish cost per (database, company, sheet, dish, recipe-sheet version): kept 10 minutes per worker.
_COST_MEMO = {}
_COST_TTL = 600

DAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']


def _monday(day):
    return day - timedelta(days=day.weekday())


# ---------------------------------------------------------------------------------------------- baselines
class EcsDeliveryBaselinePlanning(models.Model):
    _inherit = 'ecs.delivery.baseline'
    _order = 'site_name, meal_sequence, id'

    active = fields.Boolean(default=True, string='In Service')
    kitchen_id = fields.Many2one('ecs.kitchen', string='Kitchen',
                                 domain="[('company_id', '=', company_id)]",
                                 help='Kitchen that cooks this point and meal.')
    address = fields.Char(string='Address')

    _SYNC_FIELDS = {'qty', 'window', 'kitchen_id', 'active', 'site_name', 'mon', 'tue', 'wed', 'thu', 'fri',
                    'sat', 'sun'}

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        if not self.env.context.get('ecs_no_sync'):
            records.filtered(lambda b: not b.event_date).order_id._ecs_generate_mandates()
            records._ecs_sync_future()
        return records

    def write(self, vals):
        result = super().write(vals)
        if self._SYNC_FIELDS & set(vals) and not self.env.context.get('ecs_no_sync'):
            self.filtered(lambda b: not b.event_date)._ecs_sync_future()
        return result

    def unlink(self):
        used = self.filtered(lambda b: self.env['ecs.mandate'].sudo().search_count([('baseline_id', '=', b.id)],
                                                                                   limit=1))
        if used:
            raise UserError(_('%s already has daily lines. Untick "In Service" to stop it from tomorrow instead.',
                              ', '.join(set(used.mapped('site_name')))))
        return super().unlink()

    def _ecs_sync_future(self):
        """Future daily lines follow their baseline, unless the client changed that day's number."""
        Mandate = self.env['ecs.mandate'].sudo().with_context(ecs_mandate_system=True)
        for baseline in self.with_context(active_test=False):
            order = baseline.order_id
            today = local_today(order.company_id)
            lines = Mandate.search([('baseline_id', '=', baseline.id), ('date', '>', today),
                                    ('state', 'in', ('forecast', 'confirmed'))])
            for line in lines:
                if not baseline.active or not baseline._runs_on(line.date):
                    line.write({'state': 'cancelled', 'qty': 0,
                                'cancel_reason': _('Delivery point changed in planning')})
                    continue
                vals = {'site_name': baseline.site_name, 'window': baseline.window,
                        'kitchen_id': baseline.kitchen_id.id or line.kitchen_id.id}
                if line.is_changed:
                    vals['baseline_qty'] = baseline.qty
                else:
                    vals.update(baseline_qty=baseline.qty, qty=baseline.qty)
                line.write(vals)


class SaleOrderIndustrialPlanning(models.Model):
    _inherit = 'sale.order'

    def _ecs_mandate_window(self):
        start, end = super()._ecs_mandate_window()
        until = self.env.context.get('ecs_window_end')
        if until and until > end:
            contract_end = self._ecs_contract_end()
            end = min(until, contract_end) if contract_end else until
        return start, end

    def _ecs_generate_mandates(self):
        created = super()._ecs_generate_mandates()
        for line in created.filtered(lambda m: m.baseline_id.kitchen_id and not m.kitchen_id):
            line.kitchen_id = line.baseline_id.kitchen_id
        WeekPlan = self.env['ecs.week.plan'].sudo()
        for line in created.filtered(lambda m: m.order_id.esg_cat_mode == 'industrial'):
            plan = WeekPlan.search([('order_id', '=', line.order_id.id), ('week_start', '=', _monday(line.date)),
                                    ('state', '!=', 'cancel')], limit=1)
            if plan:
                line.week_plan_id = plan
        return created

    def _ecs_rotation_length(self):
        self.ensure_one()
        return max(self.esg_cat_cycle_id.length or 1, 1) if self.esg_cat_cycle_id.mode == 'weeks' else 1

    def _ecs_cycle_week(self, day):
        """Menu week (1..length, or 5 for the fifth week of a month) that a date serves."""
        self.ensure_one()
        return menu_week_for(self._ecs_rotation_length(), day)

    def _ecs_has_fifth_week(self):
        self.ensure_one()
        start = self.esg_expected_start_date or self.date_order.date()
        return has_fifth_week(self._ecs_rotation_length(), start, self._ecs_contract_end())


# ---------------------------------------------------------------------------------------------- mandates
class EcsMandateRelease(models.Model):
    _inherit = 'ecs.mandate'

    week_plan_id = fields.Many2one('ecs.week.plan', string='Week Plan', index=True, ondelete='set null')

    @api.model
    def _cron_ecs_daily(self):
        result = super()._cron_ecs_daily()
        self.env['ecs.order.planning'].sudo()._cron_ecs_week_plans()
        return result

    def _ecs_released(self):
        """Production and procurement may work on this line."""
        self.ensure_one()
        order = self.order_id
        if order.ecs_lead_missing:
            return False
        if order.esg_cat_mode == 'industrial':
            return self.week_plan_id.state in ('confirmed', 'done')
        return True


class EcsProductionPlanWeekGate(models.Model):
    _inherit = 'ecs.production.plan'

    def _ecs_mandates(self):
        mandates = super()._ecs_mandates()
        if self.env.context.get('ecs_include_unplanned'):
            return mandates
        waiting = mandates.filtered(lambda m: m.order_id.esg_cat_mode == 'industrial' and not m._ecs_released())
        if waiting:
            names = set(filter(None, (self.awaiting_planning or '').split(', ')))
            names |= {_('%s (week not confirmed)', o.name) for o in waiting.order_id}
            self.awaiting_planning = ', '.join(sorted(names))
        return mandates - waiting


# ---------------------------------------------------------------------------------------------- sheet
class EcsOrderPlanningIndustrial(models.Model):
    _inherit = 'ecs.order.planning'

    # Contract facts Sales may not have filled: planning can complete them here (they live on the order).
    contract_start = fields.Date(related='order_id.esg_expected_start_date', readonly=False, string='Service Starts')
    duration = fields.Float(related='order_id.esg_duration', readonly=False, string='Duration')
    duration_unit = fields.Selection(related='order_id.esg_duration_unit', readonly=False, string='Duration Unit')
    end_fixed = fields.Date(related='order_id.ecs_service_end', readonly=False, string='Fixed End Date',
                            help='Only when the contract ends on a set date; otherwise start + duration.')
    menu_type = fields.Selection(readonly=False)
    min_headcount = fields.Integer(readonly=False)
    max_headcount = fields.Integer(related='order_id.esg_cat_max_headcount', readonly=False,
                                   string='Maximum Headcount')
    meal_type_ids = fields.Many2many(readonly=False)
    cycle_id = fields.Many2one(readonly=False)

    baseline_ids = fields.One2many(related='order_id.ecs_baseline_ids', readonly=False, string='Delivery Points')
    points_check = fields.Html(compute='_compute_points_check', sanitize=False)
    menu_grid_html = fields.Html(compute='_compute_menu_grid', sanitize=False, string='Menu Cycle')
    menu_gaps = fields.Integer(compute='_compute_menu_grid', string='Days without Menu')
    menu_coverage = fields.Char(compute='_compute_menu_grid')
    week_plan_ids = fields.One2many('ecs.week.plan', 'planning_id', string='Week Plans')
    week_plan_count = fields.Integer(compute='_compute_week_plan_count')
    week_to_confirm = fields.Integer(compute='_compute_week_plan_count')

    @api.depends('week_plan_ids.state')
    def _compute_week_plan_count(self):
        for sheet in self:
            sheet.week_plan_count = len(sheet.week_plan_ids)
            sheet.week_to_confirm = len(sheet.week_plan_ids.filtered(lambda w: w.state == 'draft'))

    # ------------------------------------------------------------------ delivery points
    @api.depends('baseline_ids.qty', 'baseline_ids.meal', 'baseline_ids.kitchen_id', 'guests')
    def _compute_points_check(self):
        for sheet in self:
            if sheet.kind == 'event' or not sheet.baseline_ids:
                sheet.points_check = False
                continue
            per_meal = defaultdict(int)
            points = defaultdict(set)
            for b in sheet.baseline_ids:
                per_meal[b.meal] += b.qty
                points[b.meal].add(b.site_name)
            labels = dict(self.env['ecs.delivery.baseline']._fields['meal']._description_selection(self.env))
            chips = []
            for meal, heads in per_meal.items():
                ok = not sheet.guests or heads == sheet.guests
                chips.append('<span class="badge rounded-pill %s me-1">%s: %s heads at %s point(s)%s</span>' % (
                    'text-bg-success' if ok else 'text-bg-warning', e(labels.get(meal, meal)), heads,
                    len(points[meal]), '' if ok else e(_(' · contract %s', sheet.guests))))
            nokitchen = sheet.baseline_ids.filtered(lambda b: not b.kitchen_id)
            if nokitchen:
                chips.append('<span class="badge rounded-pill text-bg-danger">%s</span>' % e(
                    _('%s line(s) without kitchen', len(nokitchen))))
            sheet.points_check = '<div>%s</div>' % ''.join(chips)

    def action_split_point(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'ecs.point.split', 'view_mode': 'form',
                'target': 'new', 'name': _('Split Delivery Point'),
                'context': {'default_planning_id': self.id}}

    def action_points_from_sales(self):
        """Create the delivery points from what Sales recorded, when the order has none yet."""
        self.ensure_one()
        self.order_id.action_ecs_prepare_baseline()
        kitchen = self.kitchen_ids[:1]
        if kitchen:
            self.baseline_ids.filtered(lambda b: not b.kitchen_id).write({'kitchen_id': kitchen.id})
        return True

    # ------------------------------------------------------------------ cost
    def _ecs_cost_cache(self):
        """Dish costs of this sheet, shared for the whole request (menu grid, week plans, month plan)."""
        self.ensure_one()
        tx = self.env.transaction
        store = getattr(tx, '_ecs_dish_cost_cache', None)
        if store is None:
            store = {}
            try:
                tx._ecs_dish_cost_cache = store
            except AttributeError:
                pass
        return store.setdefault((self.id, self.env.company.id), {})

    def _ecs_dish_cost(self, dish, cache=None):
        """Food cost of one serving of a dish (combos summed), from its recipe and ingredient costs,
        including planning's per-head recipe changes for this contract."""
        if self.company_id and self.env.company != self.company_id:
            return self.with_company(self.company_id)._ecs_dish_cost(dish.with_company(self.company_id), cache)
        if cache is None:
            cache = self._ecs_cost_cache()
        if dish in cache:
            return cache[dish]
        # Shared across requests for a few minutes: switching the menu view must not re-explode every recipe.
        stamp = cache.get('__stamp__')
        if stamp is None:
            stamp = cache['__stamp__'] = str(max(self.recipe_line_ids.mapped('write_date') or [0]))
        memo_key = (self.env.cr.dbname, self.env.company.id, self.id, dish.id, stamp)
        hit = _COST_MEMO.get(memo_key)
        if hit and time.time() - hit[0] < _COST_TTL:
            cache[dish] = hit[1]
            return hit[1]
        if '__deltas__' not in cache:
            cache['__deltas__'] = self._ecs_per_head_deltas() if self.kind != 'event' else {}
        deltas = cache['__deltas__']
        total = 0.0
        for component, portions_factor in dish._ecs_components():
            product = component.ecs_product_id
            if not product:
                continue
            bom = self.env['mrp.bom']._bom_find(product, company_id=self.company_id.id,
                                                bom_type='normal').get(product)
            cost = 0.0
            if bom:
                batches = product.uom_id._compute_quantity(1.0, bom.product_uom_id) / bom.product_qty
                _boms, exploded = bom._ecs_explode_deep(product, batches)
                for bom_line, data in exploded:
                    raw = bom_line.product_id
                    if raw.type != 'consu':
                        continue
                    net = bom_line.product_uom_id._compute_quantity(data['qty'], raw.uom_id)
                    cost += net * 100.0 / (raw.product_tmpl_id.ecs_yield_pct or 100.0) * raw.standard_price
            else:
                cost = product.standard_price
            for raw, per_head in deltas.get(product, {}).items():
                cost += per_head * raw.standard_price
            total += cost * portions_factor
        cache[dish] = total
        _COST_MEMO[memo_key] = (time.time(), total)
        return total

    # ------------------------------------------------------------------ menu grid
    def _ecs_menu_grid(self, weeks=None, highlight=None, on_date=None):
        """HTML grid of the cycle: per cycle week, meals x Monday-Sunday. Returns (html, gaps, total).
        Without a date it shows the latest version of each menu week; with one, the version served then."""
        self.ensure_one()
        order = self.order_id
        if on_date:
            lines = order.esg_cat_offered_line_ids.filtered(lambda l: l.dish_id and (
                not l.valid_from or l.valid_from <= on_date) and (not l.valid_to or l.valid_to >= on_date))
        else:
            lines = order.esg_cat_offered_line_ids.filtered(lambda l: l.dish_id and not l.valid_to)
        cycle = order.esg_cat_cycle_id
        n_weeks = max(cycle.length or 1, 1) if cycle.mode == 'weeks' else max(
            ((max(lines.mapped('day') or [7]) - 1) // 7) + 1, 1)
        meal_codes = order.esg_cat_meal_type_ids.sorted('sequence').mapped('code') or \
            sorted(set(lines.mapped('meal')))
        meal_names = {m.code: m.name for m in order.esg_cat_meal_type_ids}
        by_cell = defaultdict(list)
        cell_cost = defaultdict(float)
        cost_cache = self._ecs_cost_cache()
        if weeks:
            wanted = set(weeks)
            lines = lines.filtered(lambda l: (l.day - 1) // 7 + 1 in wanted)
        bom_ids = {}
        for line in lines:
            dish = line.dish_id
            if dish not in bom_ids:
                product = dish.ecs_product_id
                bom = self.env['mrp.bom']._bom_find(product, company_id=self.company_id.id,
                                                    bom_type='normal').get(product) if product else False
                bom_ids[dish] = bom.id if bom else False
            label = e(dish.name)
            if bom_ids[dish]:
                label = '%s <a href="/odoo/mrp.bom/%s" title="Open the recipe (BOM)" ' \
                        'class="text-muted text-decoration-none">&#8599;</a>' % (label, bom_ids[dish])
            by_cell[(line.day, line.meal)].append(label)
            cell_cost[(line.day, line.meal)] += self._ecs_dish_cost(line.dish_id, cost_cache)
        symbol = self.company_id.currency_id.symbol or ''
        start = order.esg_expected_start_date or order.date_order.date()
        gaps, total, html = 0, 0, []
        if not weeks:
            weeks = sorted(self.menu_week_ids.mapped('week_no')) if 'menu_week_ids' in self._fields and \
                self.menu_week_ids else list(range(1, n_weeks + 1))
        for week in weeks:
            if week == 5 and n_weeks < 5:
                served = [_('5th week of a month')]
            else:
                served = [str(k) for k in range(week, 5, n_weeks)] if n_weeks > 1 else [_('every week')]
            head = ''.join('<th>%s</th>' % d for d in (_('Mon'), _('Tue'), _('Wed'), _('Thu'), _('Fri'),
                                                       _('Sat'), _('Sun')))
            rows = []
            for meal in meal_codes:
                cells = []
                for dow in range(7):
                    day = (week - 1) * 7 + dow + 1
                    dishes = by_cell.get((day, meal))
                    total += 1
                    if dishes:
                        cells.append('<td>%s<div class="small text-muted">%s %s</div></td>' % (
                            '<br/>'.join(dishes), e(symbol), '{:,.2f}'.format(cell_cost[(day, meal)])))
                    else:
                        gaps += 1
                        cells.append('<td class="o_ecs_gap">%s</td>' % e(_('no menu')))
                rows.append('<tr><th class="text-nowrap">%s</th>%s</tr>' % (e(meal_names.get(meal, meal)), ''.join(cells)))
            day_costs = [sum(cell_cost[((week - 1) * 7 + dow + 1, m)] for m in meal_codes) for dow in range(7)]
            rows.append('<tr class="table-light"><th class="text-nowrap">%s</th>%s</tr>' % (
                e(_('Food cost / head')), ''.join('<td class="fw-bold">%s %s</td>' % (e(symbol), '{:,.2f}'.format(c))
                                                 for c in day_costs)))
            week_cost = sum(day_costs)
            serves = _('5th week of a month') if week == 5 and n_weeks < 5 else \
                _('week(s) %s of each month', ', '.join(served))
            title = _('Menu week %(w)s', w=week) + (' · ' + serves if n_weeks > 1 else '') + \
                ' · ' + _('food cost %(s)s %(c)s per head per week (%(s)s %(d)s a day)', s=symbol,
                          c='{:,.2f}'.format(week_cost), d='{:,.2f}'.format(week_cost / 7))
            html.append('<div class="mb-3"><div class="fw-bold mb-1%s">%s</div><div class="table-responsive">'
                        '<table class="table table-sm table-bordered o_ecs_menu_grid mb-0"><thead><tr><th></th>%s</tr>'
                        '</thead><tbody>%s</tbody></table></div></div>' % (
                            ' text-primary' if highlight == week else '', e(title), head, ''.join(rows)))
        return ''.join(html), gaps, total

    @api.depends('order_id.esg_cat_offered_line_ids', 'order_id.esg_cat_cycle_id', 'order_id.esg_cat_meal_type_ids')
    def _compute_menu_grid(self):
        for sheet in self:
            if sheet.kind == 'event' or not sheet.order_id:
                sheet.menu_grid_html, sheet.menu_gaps, sheet.menu_coverage = False, 0, False
                continue
            html, gaps, total = sheet._ecs_menu_grid()
            sheet.menu_grid_html = html
            sheet.menu_gaps = gaps
            sheet.menu_coverage = _('%(f)s of %(t)s meal slots have a menu', f=total - gaps, t=total)

    def action_add_menu_week(self):
        """Next rotation length (1 -> 2 weeks: week 1 serves contract weeks 1, 3, 5 ..., week 2 serves 2, 4, 6 ...);
        the new menu week starts as a copy of the last one, to adjust."""
        self.ensure_one()
        order = self.order_id
        Cycle = self.env['esg.catering.menu.cycle'].sudo()
        current = order.esg_cat_cycle_id.length if order.esg_cat_cycle_id.mode == 'weeks' else 1
        current = max(current or 1, 1)
        target = current + 1
        if target > 8:
            raise UserError(_('A menu rotation has at most 8 weeks.'))
        cycle = Cycle.search([('mode', '=', 'weeks'), ('length', '=', target)], limit=1) or Cycle.create(
            {'name': _('%s-week rotation', target), 'mode': 'weeks', 'length': target})
        Line = self.env['esg.catering.menu.line']
        last = order.esg_cat_offered_line_ids.filtered(lambda l: (current - 1) * 7 < l.day <= current * 7)
        for line in last:
            line.copy({'order_id': order.id, 'day': line.day + 7, 'sampled': False})
        order.esg_cat_cycle_id = cycle
        if order.opportunity_id and order.opportunity_id.esg_cat_cycle_id != cycle:
            order.opportunity_id.esg_cat_cycle_id = cycle
        self.message_post(body=_('Menu rotation changed to %(n)s weeks: menu week %(n)s added as a copy of week '
                                 '%(c)s (%(l)s dishes). Adjust it so alternate weeks differ.',
                                 n=target, c=current, l=len(last)))
        return self.action_edit_menu()

    def action_edit_menu(self):
        self.ensure_one()
        action = self.order_id.action_esg_weekly_menu()
        action['context'] = dict(action.get('context') or {}, create=True, edit=True,
                                 default_order_id=self.order_id.id)
        return action

    # ------------------------------------------------------------------ still to plan
    @api.depends('kitchen_ids', 'prep_lead_days', 'procurement_lead_days', 'team_line_ids', 'service_date',
                 'team_line_ids.employee_ids', 'team_line_ids.qty', 'equipment_line_ids.short', 'hire_ids.vendor_id',
                 'service_end', 'menu_type', 'min_headcount', 'baseline_ids.kitchen_id', 'baseline_ids.qty',
                 'order_id.esg_cat_offered_line_ids')
    def _compute_missing(self):
        super()._compute_missing()
        for sheet in self.filtered(lambda s: s.kind == 'industrial'):
            extra = []
            if not sheet.service_end:
                extra.append(_('contract end or duration'))
            if not sheet.menu_type:
                extra.append(_('menu type'))
            if not sheet.min_headcount:
                extra.append(_('minimum headcount'))
            if not sheet.baseline_ids:
                extra.append(_('delivery points'))
            elif sheet.baseline_ids.filtered(lambda b: not b.kitchen_id):
                extra.append(_('kitchen per delivery point'))
            if sheet.menu_gaps:
                extra.append(_('menu for %s meal slot(s)', sheet.menu_gaps))
            if extra:
                sheet.missing = ', '.join(filter(None, [sheet.missing] + extra))

    # ------------------------------------------------------------------ approval and week plans
    def action_hand_over(self):
        result = super().action_hand_over()
        self.filtered(lambda s: s.kind == 'industrial')._ecs_open_week_plans()
        return result

    def _ecs_lead(self):
        return (self.prep_lead_days or 0) + (self.procurement_lead_days or 0)

    def _ecs_open_week_plans(self):
        """Open the week plans the lead time requires (and three days to review them)."""
        WeekPlan = self.env['ecs.week.plan'].sudo()
        for sheet in self.filtered(lambda s: s.kind == 'industrial' and s.service_date and (
                s.state == 'handed_over' or (s.state == 'planning' and s.handed_over_on))):
            order = sheet.order_id
            today = local_today(sheet.company_id)
            horizon = max(today + timedelta(days=sheet._ecs_lead() + 3),
                          self.env.context.get('ecs_week_horizon') or today)
            end = sheet._ecs_end()
            week = _monday(max(today, sheet.service_date))
            while week <= horizon and week <= end:
                plan = WeekPlan.search([('planning_id', '=', sheet.id), ('week_start', '=', week)], limit=1)
                if not plan:
                    order.with_context(ecs_window_end=week + timedelta(days=6))._ecs_generate_mandates()
                    plan = WeekPlan.create({'planning_id': sheet.id, 'week_start': week})
                    plan._ecs_link_mandates()
                    plan._ecs_notify_planner()
                week += timedelta(days=7)

    @api.model
    def _cron_ecs_week_plans(self):
        self.search([('kind', '=', 'industrial'), ('state', 'in', ('planning', 'handed_over'))])._ecs_open_week_plans()

    def action_view_week_plans(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Week Plans'), 'res_model': 'ecs.week.plan',
                'view_mode': 'list,form', 'domain': [('planning_id', '=', self.id)],
                'context': {'default_planning_id': self.id}}


# ---------------------------------------------------------------------------------------------- week plan
class EcsWeekPlan(models.Model):
    _name = 'ecs.week.plan'
    _description = 'Industrial Week Plan'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'week_start, id'

    name = fields.Char(compute='_compute_name', store=True)
    planning_id = fields.Many2one('ecs.order.planning', required=True, ondelete='cascade', index=True)
    order_id = fields.Many2one(related='planning_id.order_id', store=True)
    partner_id = fields.Many2one(related='planning_id.partner_id', store=True, string='Client')
    company_id = fields.Many2one(related='planning_id.company_id', store=True)
    planner_id = fields.Many2one(related='planning_id.planner_id')
    week_start = fields.Date(required=True, index=True)
    week_end = fields.Date(compute='_compute_name', store=True)
    cycle_week = fields.Integer(compute='_compute_name', store=True, string='Menu Week')
    due_date = fields.Date(compute='_compute_name', store=True, string='Confirm By',
                           help='Week start minus the preparation and procurement lead times.')
    state = fields.Selection([('draft', 'To Confirm'), ('confirmed', 'Confirmed'), ('done', 'Done'),
                              ('cancel', 'Cancelled')], default='draft', required=True, tracking=True, index=True)
    mandate_ids = fields.One2many('ecs.mandate', 'week_plan_id', string='Daily Lines')
    meals = fields.Integer(compute='_compute_figures', store=True, string='Meals')
    currency_id = fields.Many2one(related='company_id.currency_id')
    food_cost = fields.Monetary(compute='_compute_figures', store=True, string='Food Cost')
    revenue = fields.Monetary(compute='_compute_figures', store=True, string='Meal Revenue')
    margin_pct = fields.Float(compute='_compute_figures', store=True, string='Food Margin %', digits=(16, 1),
                              aggregator=None)
    cost_per_meal = fields.Monetary(compute='_compute_figures', store=True, string='Cost per Meal',
                                    aggregator=None)
    heads_html = fields.Html(compute='_compute_summary', sanitize=False, string='Heads')
    menu_html = fields.Html(compute='_compute_summary', sanitize=False, string='Menu of the Week')
    exceptions_html = fields.Html(compute='_compute_summary', sanitize=False, string='Exceptions')
    exception_count = fields.Integer(compute='_compute_summary', string='Exceptions')
    team_html = fields.Html(compute='_compute_summary', sanitize=False, string='Team')
    confirmed_by = fields.Many2one('res.users', readonly=True, copy=False)
    confirmed_at = fields.Datetime(readonly=True, copy=False)
    note = fields.Text(string='Planner Note')

    _week_unique = models.Constraint('UNIQUE(planning_id, week_start)', 'One week plan per contract and week.')

    @api.depends('planning_id', 'week_start', 'planning_id.prep_lead_days', 'planning_id.procurement_lead_days')
    def _compute_name(self):
        for plan in self:
            if not plan.week_start:
                plan.name = plan.week_end = plan.due_date = False
                plan.cycle_week = 0
                continue
            plan.week_end = plan.week_start + timedelta(days=6)
            plan.cycle_week = plan.order_id._ecs_cycle_week(plan.week_start) if plan.order_id else 0
            plan.due_date = plan.week_start - timedelta(days=plan.planning_id._ecs_lead())
            plan.name = '%s · %s %s–%s' % (plan.order_id.name or '', _('Week'), plan.week_start.strftime('%d %b'),
                                           plan.week_end.strftime('%d %b'))

    def _ecs_link_mandates(self):
        Mandate = self.env['ecs.mandate'].sudo()
        for plan in self:
            Mandate.search([('order_id', '=', plan.order_id.id), ('date', '>=', plan.week_start),
                            ('date', '<=', plan.week_end)]).write({'week_plan_id': plan.id})

    def _ecs_notify_planner(self):
        for plan in self:
            user = plan.planning_id.planner_id or plan.company_id.ecs_ops_manager_id or self.env.user
            plan.activity_schedule('mail.mail_activity_data_todo', date_deadline=plan.due_date,
                                   user_id=user.id, summary=_('Confirm %s', plan.name),
                                   note=_('Check the exceptions and confirm the week so procurement and production '
                                          'can start (menu week %s).', plan.cycle_week))

    # ------------------------------------------------------------------ summary
    @api.depends('mandate_ids.qty', 'mandate_ids.state', 'week_start')
    def _compute_summary(self):
        for plan in self:
            plan._ecs_summary()

    def _ecs_costs(self):
        """(meals, food cost, revenue, food cost per day) of the week's active daily lines."""
        self.ensure_one()
        sheet = self.planning_id
        order = self.order_id
        lines = self.mandate_ids.filtered(lambda m: m.state not in ('cancelled', 'hold'))
        Plan = self.env['ecs.production.plan']
        cache = sheet._ecs_cost_cache() if sheet else {}
        cost, revenue = 0.0, 0.0
        day_cost = defaultdict(float)
        dish_memo = {}
        for m in lines:
            key = (m.date, m.meal)
            if key not in dish_memo:
                dish_memo[key] = sum(sheet._ecs_dish_cost(dish, cache) * factor
                                     for dish, factor in Plan._ecs_dishes_for(order, m))
            c = dish_memo[key] * m.qty
            cost += c
            day_cost[m.date] += c
            revenue += m.qty * (m.sale_line_id.price_unit or 0.0)
        return sum(lines.mapped('qty')), cost, revenue, day_cost

    @api.depends('mandate_ids.qty', 'mandate_ids.state', 'mandate_ids.date', 'week_start')
    def _compute_figures(self):
        for plan in self:
            if not plan.planning_id:
                plan.meals = plan.food_cost = plan.revenue = plan.margin_pct = plan.cost_per_meal = 0
                continue
            # Ingredient costs are per company: compute in the contract's company whatever the user's is.
            meals, cost, revenue, _days = plan.with_company(plan.company_id or self.env.company)._ecs_costs()
            plan.meals = meals
            plan.food_cost = cost
            plan.revenue = revenue
            plan.margin_pct = (revenue - cost) / revenue * 100.0 if revenue else 0.0
            plan.cost_per_meal = cost / meals if meals else 0.0

    def _ecs_summary(self):
        self.ensure_one()
        sheet = self.planning_id
        order = self.order_id
        lines = self.mandate_ids.filtered(lambda m: m.state not in ('cancelled', 'hold'))
        _meals, cost, _revenue, day_cost = self._ecs_costs()
        if not self.week_start or not order:
            self.heads_html = self.menu_html = self.exceptions_html = self.team_html = False
            self.exception_count = 0
            return
        days = [self.week_start + timedelta(days=i) for i in range(7)]
        labels = dict(self.env['ecs.mandate']._fields['meal']._description_selection(self.env))
        grid = defaultdict(dict)
        for m in lines:
            grid[(m.site_name, m.meal, m.kitchen_id.code or '')][m.date] = m
        rows = []
        for (site, meal, kitchen), cells in sorted(grid.items(), key=lambda kv: (kv[0][0], kv[0][1])):
            tds = []
            for d in days:
                m = cells.get(d)
                if not m:
                    tds.append('<td class="text-muted text-center">–</td>')
                    continue
                cls = 'text-danger fw-bold' if m.is_changed else ''
                title = _('baseline %s', m.baseline_qty) if m.is_changed else ''
                tds.append('<td class="text-end %s" title="%s">%s</td>' % (cls, e(title), m.qty))
            rows.append('<tr><td><b>%s</b> · %s<div class="small text-muted">%s</div></td>%s<td class="text-end fw-bold">%s</td></tr>' % (
                e(site), e(labels.get(meal, meal)), e(kitchen), ''.join(tds), sum(c.qty for c in cells.values())))
        head = ''.join('<th class="text-end">%s<div class="small fw-normal">%s</div></th>' % (
            d.strftime('%a'), d.strftime('%d %b')) for d in days)
        symbol = self.company_id.currency_id.symbol or ''
        if rows:
            rows.append('<tr class="table-light"><td class="fw-bold">%s</td>%s<td class="text-end fw-bold">%s</td></tr>' % (
                e(_('Food cost')), ''.join('<td class="text-end">%s</td>' % (
                    '{:,.0f}'.format(day_cost[d]) if day_cost.get(d) else '–') for d in days),
                '%s %s' % (e(symbol), '{:,.0f}'.format(cost))))
        self.heads_html = ('<div class="table-responsive"><table class="table table-sm mb-0"><thead><tr><th>%s</th>%s'
                           '<th class="text-end">%s</th></tr></thead><tbody>%s</tbody></table></div>' % (
                               e(_('Point · meal')), head, e(_('Week')), ''.join(rows))) if rows else False
        grid_html, gaps, _total = sheet._ecs_menu_grid(weeks=[self.cycle_week or 1], on_date=self.week_start)
        self.menu_html = grid_html

        issues = []
        if gaps:
            issues.append(('fa-cutlery', _('%s meal slot(s) of menu week %s have no menu: the Day 1 menu would be '
                                           'cooked. Complete the menu.', gaps, self.cycle_week)))
        dishes = order.esg_cat_offered_line_ids.filtered(
            lambda l: l.dish_id and (l.day - 1) // 7 + 1 == (self.cycle_week or 1)).dish_id
        no_recipe = dishes.filtered(lambda d: not d.ecs_product_id or not self.env['mrp.bom']._bom_find(
            d.ecs_product_id, company_id=self.company_id.id).get(d.ecs_product_id))
        if no_recipe:
            issues.append(('fa-book', _('No recipe (BOM): %s', ', '.join(no_recipe.mapped('name')))))
        changed = lines.filtered('is_changed')
        if changed:
            issues.append(('fa-users', _('%(n)s headcount change(s) against the baseline (%(d)s)', n=len(changed),
                                         d=', '.join(sorted({'%s %s %s' % (m.date.strftime('%a'), m.site_name,
                                                                          labels.get(m.meal, m.meal))
                                                             for m in changed})[:5]))))
        # Heads are counted per day and meal over all points (a point alone is below the contract minimum).
        per_meal = defaultdict(int)
        for m in lines:
            per_meal[(m.date, m.meal)] += m.qty
        if sheet.max_headcount:
            high = [k for k, q in per_meal.items() if q > sheet.max_headcount]
            if high:
                issues.append(('fa-arrow-up', _('%(n)s meal(s) above the maximum of %(m)s heads: agree with the '
                                                'client before serving', n=len(high), m=sheet.max_headcount)))
        if sheet.min_headcount:
            low = [k for k, q in per_meal.items() if q < sheet.min_headcount]
            if low:
                issues.append(('fa-arrow-down', _('%(n)s day(s) below the minimum of %(m)s heads (billed at the '
                                                  'minimum)', n=len({d for d, _m in low}), m=sheet.min_headcount)))
        nokitchen = lines.filtered(lambda m: not m.kitchen_id)
        if nokitchen:
            issues.append(('fa-fire', _('No kitchen for: %s', ', '.join(sorted(set(nokitchen.mapped('site_name')))))))
        conflicts = sheet._ecs_team_conflicts(self.week_start, self.week_end)
        for emp, reasons in conflicts.items():
            issues.append(('fa-user-times', '%s: %s' % (emp.name, '; '.join(reasons))))
        holidays = self.env['resource.calendar.leaves'].sudo().search([
            ('resource_id', '=', False), ('company_id', 'in', (self.company_id.id, False)),
            ('date_from', '<=', fields.Datetime.to_datetime(self.week_end) + timedelta(days=1)),
            ('date_to', '>=', fields.Datetime.to_datetime(self.week_start))])
        for h in holidays:
            issues.append(('fa-calendar', _('%(n)s (%(d)s): check delivery times and headcount',
                                           n=h.name, d=h.date_from.strftime('%d %b'))))
        if not lines:
            issues.append(('fa-exclamation-triangle', _('No daily lines in this week (contract ended or no baseline).')))
        self.exception_count = len(issues)
        self.exceptions_html = ''.join('<div class="mb-1"><i class="fa %s me-2 text-warning"/>%s</div>' % (icon, e(text))
                                       for icon, text in issues) or \
            '<div class="text-success"><i class="fa fa-check-circle me-2"/>%s</div>' % e(_('No exceptions'))
        team = []
        for line in sheet.team_line_ids:
            people = ', '.join(('✗ ' if emp in conflicts else '') + emp.name for emp in line.employee_ids)
            team.append('<tr><td>%s</td><td>%s</td><td class="text-end">%s</td><td>%s</td></tr>' % (
                e(line.role), e(line.shift or ''), line.qty, e(people)))
        self.team_html = ('<table class="table table-sm mb-0"><tbody>%s</tbody></table>' % ''.join(team)) if team else False

    # ------------------------------------------------------------------ actions
    def action_confirm(self):
        for plan in self:
            if plan.state != 'draft':
                continue
            if plan.planning_id.state not in ('handed_over', 'done') and not plan.planning_id.handed_over_on:
                raise UserError(_('Approve the contract plan (mark it Planned) first.'))
            plan._ecs_link_mandates()
            plan.write({'state': 'confirmed', 'confirmed_by': self.env.uid, 'confirmed_at': fields.Datetime.now()})
            plan.activity_ids.action_feedback(feedback=_('Week confirmed'))
            plan.message_post(body=_('Week confirmed: %(m)s meals released to procurement and production.',
                                     m='{:,}'.format(plan.meals)))
            Plan = self.env['ecs.production.plan'].sudo()
            Plan.search([('company_id', '=', plan.company_id.id), ('state', '=', 'draft'),
                         ('date', '>=', plan.week_start), ('date', '<=', plan.week_end)])._ecs_recompute_quietly()
            self.env['ecs.procurement.forecast.line'].sudo()._ecs_refresh(plan.company_id)
        return True

    def action_reset(self):
        for plan in self:
            if plan.mandate_ids.filtered(lambda m: m.state in ('planned', 'delivered', 'signed')):
                raise UserError(_('Production has started on this week; change the lines in production instead.'))
            plan.write({'state': 'draft', 'confirmed_by': False, 'confirmed_at': False})
            plan.message_post(body=_('Week reopened for planning.'))
        return True

    def action_open_lines(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Daily Lines'), 'res_model': 'ecs.mandate',
                'view_mode': 'list,form', 'domain': [('week_plan_id', '=', self.id)]}


# ---------------------------------------------------------------------------------------------- split wizard
class EcsPointSplit(models.TransientModel):
    _name = 'ecs.point.split'
    _description = 'Split a Delivery Point'

    planning_id = fields.Many2one('ecs.order.planning', required=True)
    company_id = fields.Many2one(related='planning_id.company_id')
    source = fields.Selection(selection='_source_selection', string='Split From', required=True)
    new_name = fields.Char(string='New Point', required=True)
    address = fields.Char(string='Address')
    kitchen_id = fields.Many2one('ecs.kitchen', string='Cooked By', domain="[('company_id', '=', company_id)]")
    window_shift = fields.Char(string='Delivery Windows', help='Leave empty to keep the same windows.')
    line_ids = fields.One2many('ecs.point.split.line', 'wizard_id', string='Heads to Move')

    @api.model
    def _source_selection(self):
        sheet = self.env['ecs.order.planning'].browse(self.env.context.get('default_planning_id'))
        names = sorted(set(sheet.baseline_ids.mapped('site_name'))) if sheet.exists() else []
        return [(n, n) for n in names]

    @api.onchange('source')
    def _onchange_source(self):
        baselines = self.planning_id.baseline_ids.filtered(lambda b: b.site_name == self.source)
        self.line_ids = [(5, 0, 0)] + [(0, 0, {'baseline_id': b.id, 'meal': b.meal, 'current': b.qty,
                                               'move': 0}) for b in baselines]
        self.kitchen_id = baselines[:1].kitchen_id

    def action_split(self):
        self.ensure_one()
        moves = self.line_ids.filtered(lambda l: l.move > 0)
        if not moves:
            raise UserError(_('Enter how many heads move to the new point for at least one meal.'))
        for line in moves:
            if line.move > line.baseline_id.qty:
                raise UserError(_('%(m)s: only %(q)s heads at %(s)s.', m=line.meal, q=line.baseline_id.qty,
                                  s=self.source))
        Baseline = self.env['ecs.delivery.baseline']
        for line in moves:
            source = line.baseline_id
            Baseline.create({
                'order_id': source.order_id.id, 'site_name': self.new_name, 'address': self.address,
                'meal': source.meal, 'qty': line.move, 'window': source.window,
                'sale_line_id': source.sale_line_id.id, 'kitchen_id': (self.kitchen_id or source.kitchen_id).id,
                **{d: source[d] for d in DAYS},
            })
            source.qty -= line.move
        self.planning_id.message_post(body=_('Delivery point %(s)s split: %(d)s moved to %(n)s.', s=self.source,
                                             n=self.new_name, d=', '.join('%s %s' % (l.move, l.meal) for l in moves)))
        return {'type': 'ir.actions.act_window_close'}


class EcsPointSplitLine(models.TransientModel):
    _name = 'ecs.point.split.line'
    _description = 'Split a Delivery Point: Meal'

    wizard_id = fields.Many2one('ecs.point.split', required=True, ondelete='cascade')
    baseline_id = fields.Many2one('ecs.delivery.baseline', required=True)
    meal = fields.Char(readonly=True)
    current = fields.Integer(string='Heads Now', readonly=True)
    move = fields.Integer(string='Move to New Point')


# ---------------------------------------------------------------------------------------------- recipes per head
class EcsOrderPlanningRecipePerHead(models.Model):
    _inherit = 'ecs.order.planning'

    def _ecs_standard_recipe(self):
        """Contracts: ingredients per head for every dish of the menu cycle (events: totals, see ops)."""
        if self.kind == 'event':
            return super()._ecs_standard_recipe()
        result = defaultdict(float)
        missing = set()
        dishes = self.order_id.esg_cat_offered_line_ids.dish_id
        for dish in dishes:
            for component, portions_factor in dish._ecs_components():
                product = component.ecs_product_id
                if not product:
                    continue
                bom = self.env['mrp.bom']._bom_find(product, company_id=self.company_id.id,
                                                    bom_type='normal').get(product)
                if not bom:
                    missing.add(component.name)
                    continue
                batches = product.uom_id._compute_quantity(1.0, bom.product_uom_id) / bom.product_qty
                _boms, exploded = bom._ecs_explode_deep(product, batches)
                for bom_line, data in exploded:
                    raw = bom_line.product_id
                    if raw.type != 'consu':
                        continue
                    net = bom_line.product_uom_id._compute_quantity(data['qty'], raw.uom_id)
                    result[(product, raw)] = max(result[(product, raw)],
                                                 net * 100.0 / (raw.product_tmpl_id.ecs_yield_pct or 100.0))
        return result, missing

    def _ecs_per_head_deltas(self):
        """{dish product: {ingredient: change per head}} from planning's changes to the recipes."""
        self.ensure_one()
        deltas = defaultdict(dict)
        for line in self.recipe_line_ids.filtered(lambda l: l.change != 'std'):
            planned = 0.0 if line.change == 'removed' else line.qty
            deltas[line.dish_product_id][line.product_id] = planned - line.std_qty
        return deltas


class EcsForecastPerHead(models.Model):
    _inherit = 'ecs.procurement.forecast.line'

    @api.model
    def _ecs_explode(self, company, mandates):
        needs, meals, missing = super()._ecs_explode(company, mandates)
        Plan = self.env['ecs.production.plan']
        factor = 1 + (company.ecs_variance_pct or 0.0) / 100.0
        sheets = self.env['ecs.order.planning'].sudo().search([
            ('order_id', 'in', mandates.order_id.ids), ('kind', '!=', 'event'),
            ('recipe_line_ids.change', '!=', 'std')])
        for sheet in sheets:
            deltas = sheet._ecs_per_head_deltas()
            order = sheet.order_id
            for mandate in mandates.filtered(lambda m: m.order_id == order):
                kitchen = mandate.kitchen_id or order.ecs_kitchen_ids[:1]
                for dish, portions_factor in Plan._ecs_dishes_for(order, mandate):
                    change = deltas.get(dish.ecs_product_id)
                    if not change:
                        continue
                    portions = mandate.qty * factor * portions_factor
                    for raw, per_head in change.items():
                        key = (raw, mandate.date, kitchen, order)
                        needs[key] = max(needs.get(key, 0.0) + per_head * portions, 0.0)
        return needs, meals, missing


class EcsProductionPlanPerHead(models.Model):
    _inherit = 'ecs.production.plan'

    def _ecs_apply_recipe_sheets(self):
        super()._ecs_apply_recipe_sheets()
        factor = 1 + (self.variance_pct or 0.0) / 100.0
        sheets = self.env['ecs.order.planning'].sudo().search([
            ('order_id', 'in', self.mandate_ids.order_id.ids), ('kind', '!=', 'event'),
            ('recipe_line_ids.change', '!=', 'std')])
        Move = self.env['stock.move']
        for sheet in sheets:
            deltas = sheet._ecs_per_head_deltas()
            order = sheet.order_id
            portions = defaultdict(float)
            for mandate in self.mandate_ids.filtered(lambda m: m.order_id == order):
                for dish, portions_factor in self._ecs_dishes_for(order, mandate):
                    if dish.ecs_product_id in deltas:
                        portions[dish.ecs_product_id] += mandate.qty * factor * portions_factor
            notes = []
            for dish_product, qty in portions.items():
                production = self.line_ids.filtered(
                    lambda l: l.product_id == dish_product and l.production_id).production_id[:1]
                if not production or production.state not in ('draft', 'confirmed'):
                    notes.append(_('%s: no open manufacturing order to adjust', dish_product.display_name))
                    continue
                for raw, per_head in deltas[dish_product].items():
                    delta = per_head * qty
                    if abs(delta) < 1e-6:
                        continue
                    move = production.move_raw_ids.filtered(lambda m: m.product_id == raw)[:1]
                    if move:
                        move.product_uom_qty = max(move.product_uom_qty + raw.uom_id._compute_quantity(
                            delta, move.product_uom), 0.0)
                    elif delta > 0:
                        Move.create(production._get_move_raw_values(raw, delta, raw.uom_id))
                    notes.append(_('%(i)s %(q)s %(u)s on %(mo)s', i=raw.display_name,
                                   q='{:+,.2f}'.format(delta), u=raw.uom_id.name, mo=production.name))
            if notes:
                self.message_post(body=_('Contract recipe changes of %(o)s applied: %(n)s', o=order.name,
                                         n='; '.join(notes)))
