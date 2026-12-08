"""Data for the Planning Board client action (month / week / day)."""
from collections import defaultdict
from datetime import timedelta

from odoo import _, api, fields, models

from .common import ECS_MEALS, ECS_MEAL_ORDER, local_today, ecs_meals, ecs_meal_order, ecs_meal_selection, meal_short

MEAL_SHORT = {'breakfast': 'B', 'lunch': 'L', 'dinner': 'D', 'snack': 'S', 'midnight': 'M', 'event': 'E'}
# Board colour per mandate state.
STATE_TONE = {
    'forecast': 'fc', 'confirmed': 'conf', 'planned': 'prod', 'delivered': 'done', 'signed': 'done',
    'cancelled': 'cx', 'hold': 'cx',
}
STATE_LABEL = {
    'forecast': 'Waiting client', 'confirmed': 'Confirmed', 'planned': 'In production',
    'delivered': 'Delivered', 'signed': 'Delivered & signed', 'cancelled': 'Cancelled',
    'hold': 'On hold (order not confirmed)',
}


def _day_status(mandates):
    """One status for a day: the least advanced of its mandates."""
    if not mandates:
        return False
    order = ['forecast', 'confirmed', 'planned', 'delivered', 'signed']
    return min(mandates.mapped('state'), key=lambda s: order.index(s) if s in order else 99)


class EcsMandateBoard(models.Model):
    _inherit = 'ecs.mandate'

    @api.model
    def ecs_board_data(self, view='week', anchor=False, partner_id=False, meal=False):
        company = self.env.company
        today = local_today(company)
        anchor = fields.Date.to_date(anchor) if anchor else today
        if view == 'month':
            start = anchor.replace(day=1)
            end = (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
            grid_start = start - timedelta(days=start.weekday())
            grid_end = end + timedelta(days=6 - end.weekday())
            label = start.strftime('%B %Y')
            prev_anchor, next_anchor = start - timedelta(days=1), end + timedelta(days=1)
        elif view == 'day':
            start = end = grid_start = grid_end = anchor
            label = anchor.strftime('%A %d %b %Y')
            prev_anchor, next_anchor = anchor - timedelta(days=1), anchor + timedelta(days=1)
        else:
            view = 'week'
            start = grid_start = anchor - timedelta(days=anchor.weekday())
            end = grid_end = start + timedelta(days=6)
            label = _('Week %(week)s · %(start)s – %(end)s', week=start.isocalendar()[1],
                      start=start.strftime('%d %b'), end=end.strftime('%d %b %Y'))
            prev_anchor, next_anchor = start - timedelta(days=7), start + timedelta(days=7)

        domain = [('company_id', '=', company.id), ('date', '>=', grid_start), ('date', '<=', grid_end),
                  ('state', 'not in', ('cancelled', 'hold'))]
        if partner_id:
            domain.append(('partner_id', '=', int(partner_id)))
        if meal:
            domain.append(('meal', '=', meal))
        mandates = self.search(domain)
        in_range = mandates.filtered(lambda m: start <= m.date <= end)
        # Cancelled lines stay on the week grid (struck through, not counted) so nothing silently disappears.
        cancelled = self.search([d for d in domain if d != ('state', 'not in', ('cancelled', 'hold'))] + [
            ('state', 'in', ('cancelled', 'hold'))]).filtered(lambda m: start <= m.date <= end)
        by_date = defaultdict(lambda: self.browse())
        for mandate in mandates:
            by_date[mandate.date] |= mandate
        meals = dict(ecs_meals(self.env))

        days = []
        day = start
        while day <= end:
            status = _day_status(by_date[day])
            days.append({
                'date': fields.Date.to_string(day),
                'weekday': day.strftime('%a'),
                'label': day.strftime('%d %b'),
                'is_today': day == today,
                'status': STATE_LABEL.get(status, '') if status else '',
                'tone': STATE_TONE.get(status, '') if status else '',
                'total': sum(by_date[day].mapped('qty')),
            })
            day += timedelta(days=1)

        # Week: order -> site -> meal rows, one cell per day.
        groups = []
        if view == 'week':
            shown = in_range | cancelled
            for order in shown.mapped('order_id').sorted(lambda o: o.partner_id.name or ''):
                order_mandates = shown.filtered(lambda m: m.order_id == order)
                sites = []
                for site in sorted(set(order_mandates.mapped('site_name'))):
                    rows = []
                    site_mandates = order_mandates.filtered(lambda m: m.site_name == site)
                    for meal_code in sorted(set(site_mandates.mapped('meal')), key=lambda c: ecs_meal_order(self.env).get(c, 99)):
                        cells = []
                        total = 0
                        for info in days:
                            same = site_mandates.filtered(
                                lambda m: m.meal == meal_code and fields.Date.to_string(m.date) == info['date'])
                            mandate = (same.filtered(lambda m: m.state not in ('cancelled', 'hold')) or same)[:1]
                            if mandate:
                                total += mandate.qty
                                cells.append({
                                    'id': mandate.id, 'qty': mandate.baseline_qty if mandate.state in ('cancelled', 'hold')
                                    else mandate.qty, 'baseline': mandate.baseline_qty,
                                    'changed': mandate.is_changed, 'tone': STATE_TONE.get(mandate.state, ''),
                                    'state': STATE_LABEL.get(mandate.state, ''), 'is_today': info['is_today'],
                                })
                            else:
                                cells.append({'id': False, 'is_today': info['is_today']})
                        rows.append({'meal': meals[meal_code], 'window': site_mandates.filtered(
                            lambda m: m.meal == meal_code)[:1].window or '', 'cells': cells, 'total': total})
                    sites.append({'name': site, 'rows': rows})
                groups.append({
                    'order_id': order.id, 'order': order.name, 'client': order.partner_id.commercial_partner_id.name,
                    'kind': order.esg_cat_mode, 'sites': sites,
                })

        # Month: one cell per calendar day of the grid.
        month = []
        if view == 'month':
            day = grid_start
            while day <= grid_end:
                day_mandates = by_date[day]
                split = defaultdict(int)
                for mandate in day_mandates:
                    split[mandate.meal] += mandate.qty
                status = _day_status(day_mandates)
                month.append({
                    'date': fields.Date.to_string(day), 'day': day.day, 'in_month': start <= day <= end,
                    'is_today': day == today, 'total': sum(split.values()),
                    'split': ' / '.join('%s %s' % (meal_short(self.env, c), split[c])
                                        for c in sorted(split, key=lambda c: ecs_meal_order(self.env).get(c, 99))),
                    'has_event': 'event' in split, 'changed': any(day_mandates.mapped('is_changed')),
                    'status': STATE_LABEL.get(status, '') if status else '',
                    'tone': STATE_TONE.get(status, '') if status else '',
                })
                day += timedelta(days=1)

        # Day: one row per mandate.
        day_rows = []
        if view == 'day':
            for mandate in in_range.sorted(lambda m: (m.meal_sequence, m.partner_id.name or '', m.site_name)):
                note = mandate.delivery_note_id
                day_rows.append({
                    'id': mandate.id, 'client': mandate.partner_id.commercial_partner_id.name,
                    'site': mandate.site_name, 'meal': meals[mandate.meal], 'qty': mandate.qty,
                    'baseline': mandate.baseline_qty, 'changed': mandate.is_changed,
                    'window': mandate.window or '', 'source': dict(self._fields['source'].selection).get(mandate.source),
                    'note_id': note.id, 'note': note.name or '',
                    'note_state': dict(note._fields['state'].selection).get(note.state) if note else '',
                    'tone': STATE_TONE.get(mandate.state, ''), 'state': STATE_LABEL.get(mandate.state, ''),
                })

        changed = in_range.filtered('is_changed')
        confirmed = in_range.filtered(lambda m: m.state != 'forecast')

        # Orders feeding the range.
        orders = []
        for order in in_range.mapped('order_id'):
            totals = defaultdict(int)
            for baseline in order.ecs_baseline_ids:
                totals[baseline.meal] += baseline.qty
            orders.append({
                'id': order.id, 'name': order.name, 'client': order.partner_id.commercial_partner_id.name,
                'kind': order.esg_cat_mode,
                'doc': _('Service order') if order.esg_cat_mode == 'industrial' else _('Sales order'),
                'baseline': ' · '.join('%s %s' % (meal_short(self.env, c), totals[c])
                                       for c in sorted(totals, key=lambda c: ecs_meal_order(self.env).get(c, 99))),
                'held': bool(order.esg_advance_blocked),
            })

        # Mandates still waiting for the client over the next two days.
        waiting = []
        soon = self.search([('company_id', '=', company.id), ('state', 'in', ('forecast', 'confirmed')),
                            ('cutoff_at', '>', fields.Datetime.now()),
                            ('date', '>', today), ('date', '<=', today + timedelta(days=2))])
        grouped = defaultdict(lambda: self.browse())
        for mandate in soon:
            grouped[(mandate.order_id, mandate.date)] |= mandate
        for (order, day), lines in sorted(grouped.items(), key=lambda kv: (kv[0][1], kv[0][0].name)):
            cutoff = fields.Datetime.context_timestamp(self.with_context(tz=company.ecs_tz), lines[0].cutoff_at)
            waiting.append({
                'order_id': order.id, 'client': order.partner_id.commercial_partner_id.name,
                'date': day.strftime('%a %d %b'), 'count': len(lines),
                'cutoff': cutoff.strftime('%a %H:%M') if cutoff else '',
            })

        clients = self.read_group([('company_id', '=', company.id), ('state', 'not in', ('cancelled', 'hold'))],
                                  ['partner_id'], ['partner_id'])
        plan = self.env['ecs.production.plan'].search([('company_id', '=', company.id), ('date', '=', anchor)],
                                                      limit=1)
        return {
            'view': view, 'label': label, 'anchor': fields.Date.to_string(anchor),
            'start': fields.Date.to_string(start), 'end': fields.Date.to_string(end),
            'prev': fields.Date.to_string(prev_anchor), 'next': fields.Date.to_string(next_anchor),
            'today': fields.Date.to_string(today), 'company': company.name,
            'days': days, 'groups': groups, 'month': month, 'day_rows': day_rows,
            'totals': [d['total'] for d in days], 'grand_total': sum(in_range.mapped('qty')),
            'kpis': {
                'meals': sum(in_range.mapped('qty')), 'lines': len(in_range), 'confirmed': len(confirmed),
                'changed': len(changed), 'net': sum(changed.mapped('change_qty')),
                'events': len(in_range.filtered(lambda m: m.meal == 'event')),
                'sites': len(set(in_range.mapped('site_name'))),
            },
            'orders': orders, 'waiting': waiting,
            'clients': [{'id': g['partner_id'][0], 'name': g['partner_id'][1]} for g in clients if g['partner_id']],
            'meals': [{'code': c, 'name': n} for c, n in ecs_meals(self.env)],
            'plan': {'id': plan.id, 'name': plan.name, 'state': plan.state} if plan else False,
        }

    @api.model
    def ecs_board_open_plan(self, day):
        """Open the day's production plan, creating and computing it if needed."""
        company = self.env.company
        day = fields.Date.to_date(day)
        Plan = self.env['ecs.production.plan']
        plan = Plan.search([('company_id', '=', company.id), ('date', '=', day)], limit=1)
        if not plan:
            plan = Plan.create({'company_id': company.id, 'date': day})
            plan.action_compute()
        return {'type': 'ir.actions.act_window', 'res_model': 'ecs.production.plan', 'res_id': plan.id,
                'view_mode': 'form', 'views': [(False, 'form')]}

    @api.model
    def ecs_board_confirm_day(self, day, partner_id=False):
        domain = [('company_id', '=', self.env.company.id), ('date', '=', fields.Date.to_date(day)),
                  ('state', '=', 'forecast')]
        if partner_id:
            domain.append(('partner_id', '=', int(partner_id)))
        mandates = self.search(domain)
        mandates.action_confirm_mandate()
        return len(mandates)
