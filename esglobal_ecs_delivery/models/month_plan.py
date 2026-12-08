"""Planning sheet, industrial contracts: pick a month (and a week) to see and plan the contract week by week.

* Menu tab: Month + Week dropdowns. Menu cycle shows the menu weeks; a month shows each of its weeks (Monday to
  Sunday) with the menu week it serves, at the version served on those dates.
* Month Plan tab: the month's weeks as cards (dates, menu week, meals, food cost, margin, status). "Plan this
  month" creates the week plans and daily lines up to the end of that month in one go.
"""
from collections import defaultdict
from datetime import date, timedelta

from dateutil.relativedelta import relativedelta
from markupsafe import escape as e

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.custom_crm_sales.models.esg_menu_planner import GRID_WEEKS, month_mondays
from .common import local_today


def _month_selection(model):
    today = fields.Date.context_today(model)
    first = date(today.year, today.month, 1) - relativedelta(months=3)
    options = [('cycle', _('Menu cycle'))]
    for i in range(40):
        month = first + relativedelta(months=i)
        options.append((month.strftime('%Y-%m'), month.strftime('%B %Y')))
    return options


class EcsOrderPlanningMonth(models.Model):
    _inherit = 'ecs.order.planning'

    view_month = fields.Selection(selection=lambda self: _month_selection(self), string='Month', default='cycle',
                                  copy=False, help='Menu cycle, or a month of the contract.')
    view_week = fields.Selection(GRID_WEEKS, string='Week', default='all', copy=False,
                                 help='With the menu cycle: a menu week. With a month: its 1st, 2nd ... week '
                                      '(Monday to Sunday).')
    month_plan_html = fields.Html(compute='_compute_month_plan', sanitize=False, string='Month Plan')
    month_plan_open = fields.Integer(compute='_compute_month_plan', string='Weeks not planned yet')

    # ------------------------------------------------------------------ helpers
    def _ecs_month_key(self):
        """The month the Month Plan shows: the chosen one, else the month of the next service week."""
        self.ensure_one()
        if self.view_month and self.view_month != 'cycle':
            return self.view_month
        today = local_today(self.company_id)
        day = max(today, self.service_date or today)
        return day.strftime('%Y-%m')

    def _ecs_month_weeks(self, month):
        """Mondays of the month's weeks that overlap the contract."""
        self.ensure_one()
        start, end = self.service_date, self._ecs_end()
        mondays = month_mondays(month)
        if self.view_week and self.view_week != 'all':
            n = int(self.view_week)
            mondays = mondays[n - 1:n]
        return [m for m in mondays if start and m + timedelta(days=6) >= start and m <= end]

    # ------------------------------------------------------------------ menu tab
    @api.depends('order_id.esg_cat_offered_line_ids', 'order_id.esg_cat_cycle_id', 'order_id.esg_cat_meal_type_ids',
                 'view_month', 'view_week')
    def _compute_menu_grid(self):
        super()._compute_menu_grid()
        for sheet in self.filtered(lambda s: s.kind == 'industrial' and s.order_id):
            month, week = sheet.view_month or 'cycle', sheet.view_week or 'all'
            if month == 'cycle':
                if week != 'all':
                    sheet.menu_grid_html = sheet._ecs_menu_grid(weeks=[int(week)])[0] or \
                        '<p class="text-muted">%s</p>' % e(_('Menu week %s is not part of this rotation.', week))
                continue
            mondays = month_mondays(month)
            rows = list(enumerate(mondays, 1))
            if week != 'all':
                rows = [r for r in rows if r[0] == int(week)]
            end = sheet._ecs_end()
            html = []
            for n, monday in rows:
                sunday = monday + timedelta(days=6)
                head = _('Week %(n)s · %(a)s – %(b)s', n=n, a=monday.strftime('%d %b'), b=sunday.strftime('%d %b'))
                if not sheet.service_date or sunday < sheet.service_date or monday > end:
                    html.append('<div class="mb-3"><div class="fw-bold">%s</div><div class="text-muted">%s</div></div>' % (
                        e(head), e(_('Outside the contract.'))))
                    continue
                menu_week = sheet.order_id._ecs_cycle_week(monday)
                grid = sheet._ecs_menu_grid(weeks=[menu_week], on_date=max(monday, sheet.service_date))[0]
                html.append('<div class="fs-5 fw-bold mt-2">%s <span class="badge text-bg-light border ms-1">%s</span></div>%s' % (
                    e(head), e(_('menu week %s', menu_week)), grid))
            sheet.menu_grid_html = ''.join(html) or '<p class="text-muted">%s</p>' % e(_('This month has no such week.'))

    # ------------------------------------------------------------------ month plan
    @api.depends('view_month', 'view_week', 'week_plan_ids.state', 'service_date', 'baseline_ids.qty')
    def _compute_month_plan(self):
        for sheet in self:
            sheet.month_plan_html, sheet.month_plan_open = False, 0
            if sheet.kind != 'industrial' or not sheet.order_id or not sheet.service_date:
                continue
            month = sheet._ecs_month_key()
            first = date(*(int(x) for x in month.split('-')), 1)
            symbol = sheet.company_id.currency_id.symbol or ''
            plans = {p.week_start: p for p in sheet.week_plan_ids if p.state != 'cancel'}
            baselines = sheet.baseline_ids.filtered(lambda b: b.active and not b.event_date)
            end = sheet._ecs_end()
            cards, open_weeks = [], 0
            tot_meals = tot_cost = tot_rev = 0.0
            for n, monday in enumerate(month_mondays(month), 1):
                if sheet.view_week and sheet.view_week != 'all' and n != int(sheet.view_week):
                    continue
                sunday = monday + timedelta(days=6)
                dates = '%s – %s' % (monday.strftime('%d %b'), sunday.strftime('%d %b'))
                if sunday < sheet.service_date or monday > end:
                    cards.append(self._ecs_card(n, dates, '', _('Outside the contract'), 'secondary', []))
                    continue
                menu_week = sheet.order_id._ecs_cycle_week(monday)
                plan = plans.get(monday)
                days = [monday + timedelta(days=i) for i in range(7)
                        if sheet.service_date <= monday + timedelta(days=i) <= end]
                if plan:
                    tot_meals += plan.meals
                    tot_cost += plan.food_cost
                    tot_rev += plan.revenue
                    status, tone = (_('Running'), 'success') if plan.state == 'confirmed' else (
                        (_('Held'), 'warning') if plan.state == 'draft' else (plan.state.title(), 'secondary'))
                    facts = [
                        (_('Service days'), str(len(days))),
                        (_('Meals'), '{:,}'.format(plan.meals)),
                        (_('Food cost'), '%s %s' % (symbol, '{:,.0f}'.format(plan.food_cost))),
                        (_('Revenue'), '%s %s' % (symbol, '{:,.0f}'.format(plan.revenue))),
                        (_('Margin'), '%.1f %%' % plan.margin_pct),
                    ]
                    link = '/odoo/ecs.week.plan/%s' % plan.id
                else:
                    open_weeks += 1
                    meals = sum(b.qty for d in days for b in baselines if b._runs_on(d))
                    status, tone = _('Not planned yet'), 'info'
                    facts = [(_('Service days'), str(len(days))), (_('Meals (expected)'), '≈ {:,}'.format(meals))]
                    link = False
                cards.append(self._ecs_card(n, dates, _('Menu week %s', menu_week), status, tone, facts, link))
            sheet.month_plan_open = open_weeks
            margin = (tot_rev - tot_cost) / tot_rev * 100 if tot_rev else 0.0
            summary = '<div class="d-flex flex-wrap gap-4 mb-3 p-3 rounded" style="background:#f6f4ef">' + ''.join(
                '<div><div class="small text-muted text-uppercase">%s</div><div class="fs-5 fw-bold">%s</div></div>' % (
                    e(k), e(v)) for k, v in [
                    (_('Month'), first.strftime('%B %Y')),
                    (_('Weeks planned'), '%s / %s' % (len([c for c in cards if c[1]]) - open_weeks,
                                                      len([c for c in cards if c[1]]))),
                    (_('Meals'), '{:,.0f}'.format(tot_meals)),
                    (_('Food cost'), '%s %s' % (symbol, '{:,.0f}'.format(tot_cost))),
                    (_('Revenue'), '%s %s' % (symbol, '{:,.0f}'.format(tot_rev))),
                    (_('Food margin'), '%.1f %%' % margin if tot_rev else '–')]) + '</div>'
            sheet.month_plan_html = summary + '<div class="d-flex flex-wrap gap-3">%s</div>' % ''.join(
                c[0] for c in cards)

    @api.model
    def _ecs_card(self, n, dates, menu_week, status, tone, facts, link=False):
        body = ''.join('<div class="d-flex justify-content-between small"><span class="text-muted">%s</span>'
                       '<span class="fw-bold">%s</span></div>' % (e(k), e(v)) for k, v in facts)
        open_link = ('<a class="btn btn-sm btn-link px-0 mt-1" href="%s">%s</a>' % (e(link), e(_('Open week'))))\
            if link else ''
        html = ('<div class="border rounded p-3" style="width:230px;background:#fbfaf7">'
                '<div class="small" style="color:#a3412f">%s · %s</div>'
                '<div class="fs-5 fw-bold">%s</div>'
                '<span class="badge text-bg-%s mb-2">%s</span>%s%s</div>') % (
            e(_('Week %s', n)), e(dates), e(menu_week or '–'), tone, e(status), body, open_link)
        return html, bool(menu_week)

    def action_plan_month(self):
        """Create the week plans (and daily lines) of every week up to the end of the shown month."""
        self.ensure_one()
        if self.kind != 'industrial':
            return True
        if not self.handed_over_on:
            raise UserError(_('Approve the contract plan first (Mark Planned), then plan the months.'))
        month = self._ecs_month_key()
        mondays = month_mondays(month)
        horizon = mondays[-1] + timedelta(days=6)
        today = local_today(self.company_id)
        if horizon < today:
            raise UserError(_('This month is over.'))
        before = len(self.week_plan_ids)
        self.with_context(ecs_week_horizon=horizon)._ecs_open_week_plans()
        added = len(self.week_plan_ids) - before
        self.message_post(body=_('%(m)s planned: %(n)s week plan(s) added.',
                                 m=date(*(int(x) for x in month.split('-')), 1).strftime('%B %Y'), n=added))
        return True
