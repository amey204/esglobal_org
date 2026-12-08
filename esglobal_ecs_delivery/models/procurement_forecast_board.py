"""Procurement Forecast board: the forecast as a buyer reads it, and the actions it calls for.

Three views of the same lines: by item (item x day, what to buy and when to order), by order and by vendor.
The actions panel turns the forecast into the next steps: order what is due today, set missing vendors,
chase planning for orders that are needed soon, send drafted requests, confirm RFQs and receive goods due.
"""
from collections import defaultdict
from datetime import timedelta

from odoo import _, api, fields, models

from .common import local_today

STAGE_LABEL = {'plan': 'To request', 'requested': 'Purchase request', 'pr': 'RFQ draft', 'rfq': 'RFQ sent',
               'po': 'PO confirmed', 'grn': 'Partly received', 'received': 'Received', 'cancel': 'Purchase cancelled'}


class EcsProcurementForecastBoard(models.Model):
    _inherit = 'ecs.procurement.forecast.line'

    @api.model
    def ecs_board_data(self, refresh=False):
        company = self.env.company
        if refresh or not company.ecs_proc_forecast_at:
            self.sudo()._ecs_refresh(company)
        today = local_today(company)
        days_n = max(company.ecs_proc_forecast_days or 5, 1)
        lines = self.search([('company_id', '=', company.id), ('date', '>=', today)], order='date, id')
        dates = sorted(set([today + timedelta(days=i) for i in range(1, days_n + 1)] + lines.mapped('date')))
        cur = company.currency_id

        def money(v):
            return '%s %s' % (cur.symbol or '', '{:,.0f}'.format(v or 0))

        def urgency(order_by):
            if not order_by:
                return 'ok'
            if order_by < today:
                return 'late'
            if order_by == today:
                return 'today'
            return 'soon' if order_by <= today + timedelta(days=2) else 'ok'

        buy = lines.filtered(lambda l: l.to_buy > 0 and l.issue != 'no_recipe')
        open_ready = buy.filtered(lambda l: l.ready and not l.purchase_line_id and not l.request_line_id)

        # ---------------------------------------------------------------- price history
        history = defaultdict(list)
        if buy:
            for pol in self.env['purchase.order.line'].sudo().search([
                    ('product_id', 'in', buy.product_id.ids), ('company_id', '=', company.id),
                    ('order_id.state', 'in', ('purchase', 'done'))], order='date_approve desc, id desc'):
                if len(history[pol.product_id.id]) < 6:
                    history[pol.product_id.id].append(pol)
        source_label = dict(self._fields['price_source']._description_selection(self.env))

        def price_info(product, current):
            pols = history.get(product.id)
            if not pols:
                return {'history': _('Never bought before'), 'trend': ''}
            prices = [p.product_uom_id._compute_price(p.price_unit, product.uom_id) for p in pols]
            last = pols[0]
            avg = sum(prices) / len(prices)
            trend = ''
            if current and prices[0]:
                diff = (current - prices[0]) / prices[0] * 100
                trend = 'up' if diff > 2 else ('down' if diff < -2 else 'flat')
            return {
                'history': _('Last %(p)s on %(d)s from %(v)s · avg %(a)s (low %(lo)s, high %(hi)s, %(n)s buys)',
                             p='{:,.2f}'.format(prices[0]),
                             d=(last.date_approve or last.create_date).strftime('%d %b %Y'),
                             v=last.partner_id.name, a='{:,.2f}'.format(avg), lo='{:,.2f}'.format(min(prices)),
                             hi='{:,.2f}'.format(max(prices)), n=len(prices)),
                'last_price': prices[0], 'trend': trend,
                'spark': [round(p, 2) for p in reversed(prices)],
            }

        # ---------------------------------------------------------------- flat lines for the board
        products = {}
        for product, group in buy.grouped('product_id').items():
            first = group.sorted(lambda l: (bool(l.purchase_line_id or l.request_line_id), l.date))[:1]
            products[product.id] = {
                **price_info(product, first.price),
                'name': product.display_name, 'uom': product.uom_id.name,
                'categ': product.categ_id.complete_name or product.categ_id.name or _('Other'),
                'price': first.price, 'price_source': source_label.get(first.price_source, ''),
                'shelf': product.ecs_shelf_life_days or 0,
                'storage': dict(product._fields['ecs_storage']._description_selection(self.env)).get(
                    product.ecs_storage, '') if product.ecs_storage else '',
            }
        board_lines = []
        for line in buy:
            stage = line.stage
            board_lines.append({
                'id': line.id, 'product_id': line.product_id.id, 'date': str(line.date),
                'order_id': line.order_id.id, 'order': line.order_id.name or '',
                'client': line.partner_id.commercial_partner_id.name or '',
                'kitchen_id': line.kitchen_id.id or False, 'kitchen': line.kitchen_id.code or line.kitchen_id.name or '',
                'vendor_id': line.vendor_id.id or False, 'vendor': line.vendor_id.name or '',
                'to_buy': round(line.to_buy, 3), 'stock': round(line.stock_used, 3), 'amount': line.amount,
                'order_by': line.order_by and str(line.order_by) or '', 'ready': line.ready,
                'state': ('open' if line.ready and stage == 'plan' else
                          'awaiting' if not line.ready and stage == 'plan' else 'requested'),
                'stage': stage, 'stage_label': STAGE_LABEL.get(stage, stage),
                'doc': line.purchase_id.name or line.request_id.name or '',
                'urgency': urgency(line.order_by) if line.ready and stage == 'plan' else '',
                'buy_from': str(line.date - timedelta(days=line.product_id.ecs_shelf_life_days))
                if line.product_id.ecs_shelf_life_days else '',
            })
        order_meta = {}
        for order in buy.order_id:
            sheet = order.ecs_planning_id
            order_meta[order.id] = {
                'name': order.name, 'client': order.partner_id.commercial_partner_id.name,
                'kind': dict(order._fields['esg_cat_mode']._description_selection(self.env)).get(
                    order.esg_cat_mode, '') if 'esg_cat_mode' in order._fields else '',
                'planning_id': sheet.id or False,
                'planning_state': dict(sheet._fields['state']._description_selection(self.env)).get(sheet.state, '')
                if sheet else '',
            }
        filters = {
            'kitchens': sorted({(l['kitchen_id'], l['kitchen']) for l in board_lines if l['kitchen_id']},
                               key=lambda k: k[1]),
            'categs': sorted({p['categ'] for p in products.values()}),
            'vendors': sorted({(l['vendor_id'], l['vendor']) for l in board_lines if l['vendor_id']},
                              key=lambda k: k[1]),
        }

        # ---------------------------------------------------------------- actions
        actions = []
        due = open_ready.filtered(lambda l: l.order_by and l.order_by <= today)
        if due:
            actions.append({
                'kind': 'due', 'icon': 'fa-shopping-cart',
                'title': _('Order today: %(n)s item(s), %(v)s', n=len(due.product_id), v=money(sum(due.mapped('amount')))),
                'detail': _('Vendors: %s', ', '.join(sorted(set(due.mapped('vendor_id.name'))))),
                'button': _('Create purchase request'), 'op': 'create', 'line_ids': due.ids})
        novendor = open_ready.filtered(lambda l: not l.vendor_id)
        awaiting = buy.filtered(lambda l: not l.ready)
        for order, group in awaiting.grouped('order_id').items():
            first = min(group.mapped('date'))
            sheet = order.ecs_planning_id
            week = self.env['ecs.week.plan'].search([('order_id', '=', order.id), ('week_start', '<=', first),
                                                     ('week_end', '>=', first)], limit=1) \
                if order.esg_cat_mode == 'industrial' and sheet.handed_over_on else False
            if week:
                actions.append({
                    'kind': 'awaiting', 'icon': 'fa-calendar-check-o',
                    'title': _('%(o)s: week of %(d)s not confirmed (%(n)s item(s) waiting)',
                               o=order.name, d=week.week_start.strftime('%d %b'), n=len(group.product_id)),
                    'detail': _('Confirm by %(c)s · %(x)s exception(s) · menu week %(w)s', c=week.due_date.strftime(
                        '%a %d %b'), x=week.exception_count, w=week.cycle_week),
                    'button': _('Open week plan'), 'op': 'week', 'res_id': week.id})
                continue
            actions.append({
                'kind': 'awaiting', 'icon': 'fa-hourglass-half',
                'title': _('%(o)s needs %(n)s item(s) from %(d)s, planning not handed over',
                           o=order.name, n=len(group.product_id), d=first.strftime('%a %d %b')),
                'detail': _('Procurement cannot buy until planning marks it Planned (%s).',
                            order.partner_id.commercial_partner_id.name),
                'button': _('Open planning'), 'op': 'planning', 'res_id': sheet.id or False})
        norecipe = lines.filtered(lambda l: l.issue == 'no_recipe')
        if norecipe:
            actions.append({
                'kind': 'norecipe', 'icon': 'fa-book',
                'title': _('%s dish(es) have no recipe, their ingredients are not in the forecast',
                           len(norecipe.product_id)),
                'detail': ', '.join(sorted(set(norecipe.mapped('product_id.name')))[:6]),
                'button': _('Open recipes'), 'op': 'recipes', 'product_ids': norecipe.product_id.ids})
        bought = lines.filtered('purchase_line_id')
        for purchase, group in bought.grouped('purchase_id').items():
            first_need = min(group.mapped('date'))
            first_by = min(group.mapped('order_by'))
            if purchase.state == 'draft' and first_by <= today + timedelta(days=1):
                kind, text, button = 'send', _('%(p)s (%(v)s) is drafted but not sent', p=purchase.name,
                                                 v=purchase.partner_id.name), _('Open and send RFQ')
            elif purchase.state == 'sent' and first_by <= today:
                kind, text, button = 'confirm', _('%(p)s: RFQ sent, not confirmed yet', p=purchase.name), \
                    _('Open and confirm')
            elif purchase.state == 'purchase' and first_need <= today + timedelta(days=1) and \
                    group.filtered(lambda l: l.stage == 'po'):
                kind, text, button = 'receive', _('%(p)s: goods due for %(d)s, not received',
                                                  p=purchase.name, d=first_need.strftime('%a %d %b')), \
                    _('Open receipt')
            else:
                continue
            actions.append({'kind': kind, 'icon': {'send': 'fa-paper-plane', 'confirm': 'fa-check',
                                                    'receive': 'fa-truck'}[kind],
                            'title': text, 'detail': _('For %s', ', '.join(sorted(set(group.mapped('order_id.name'))))),
                            'button': button, 'op': 'purchase', 'res_id': purchase.id})

        Request = self.env['ecs.purchase.request']
        to_approve = Request.search([('company_id', '=', company.id), ('state', '=', 'submitted')])
        if to_approve:
            actions.append({'kind': 'send', 'icon': 'fa-gavel',
                            'title': _('%s purchase request(s) waiting for approval', len(to_approve)),
                            'detail': ', '.join(to_approve.mapped('name')), 'button': _('Open requests'),
                            'op': 'requests', 'domain': [('id', 'in', to_approve.ids)]})
        approved = Request.search([('company_id', '=', company.id), ('state', '=', 'approved')])
        if approved:
            actions.append({'kind': 'send', 'icon': 'fa-paper-plane',
                            'title': _('%s approved request(s) without RFQ: choose vendors and create RFQs',
                                       len(approved)),
                            'detail': ', '.join(approved.mapped('name')), 'button': _('Open requests'),
                            'op': 'requests', 'domain': [('id', 'in', approved.ids)]})
        late = open_ready.filtered(lambda l: l.order_by and l.order_by < today)
        kpis = [
            {'label': _('To buy'), 'value': money(sum(open_ready.mapped('amount'))),
             'sub': _('%s item(s), planned orders', len(open_ready.product_id))},
            {'label': _('Order today'), 'value': str(len(due.product_id)), 'tone': 'warn' if due else '',
             'sub': _('%s late', len(late.product_id)) if late else _('none late')},
            {'label': _('No vendor yet'), 'value': str(len(novendor.product_id)),
             'sub': _('chosen at RFQ')},
            {'label': _('Awaiting planning'), 'value': str(len(awaiting.order_id)), 'tone': 'warn' if awaiting else '',
             'sub': _('order(s)')},
            {'label': _('Requested / in purchase'),
             'value': str(len(lines.filtered(lambda l: l.request_line_id or l.purchase_line_id).product_id)),
             'sub': _('%s received', len(bought.filtered(lambda l: l.stage == 'received').product_id))},
        ]
        return {
            'company': company.name, 'today': str(today), 'days_n': days_n, 'currency': cur.symbol or '',
            'refreshed': fields.Datetime.context_timestamp(self, company.ecs_proc_forecast_at).strftime('%d %b %H:%M')
            if company.ecs_proc_forecast_at else '',
            'days': [{'key': str(d), 'wd': d.strftime('%a'), 'label': d.strftime('%d %b'), 'today': d == today}
                     for d in dates],
            'kpis': kpis, 'actions': actions, 'lines': board_lines, 'products': products, 'orders': order_meta,
            'filters': filters, 'stage_labels': STAGE_LABEL,
        }

    @api.model
    def ecs_board_price_history(self, product_id):
        return {'type': 'ir.actions.act_window', 'name': _('Price History'), 'res_model': 'purchase.order.line',
                'view_mode': 'list', 'views': [(False, 'list')],
                'domain': [('product_id', '=', product_id), ('order_id.state', 'in', ('purchase', 'done'))],
                'context': {'search_default_groupby_partner': 0}}

    @api.model
    def ecs_board_create(self, line_ids):
        return self.browse(line_ids).action_create_purchase_request()

    @api.model
    def ecs_board_set_days(self, days):
        self.env.company.sudo().ecs_proc_forecast_days = max(1, min(int(days), 130))
        self.sudo()._ecs_refresh(self.env.company)
        return True

    @api.model
    def _ecs_forecast_alerts(self, company):
        """Nightly: tell the procurement owner what the forecast says is due today, and chase planning."""
        today = local_today(company)
        lines = self.sudo().search([('company_id', '=', company.id), ('date', '>=', today)])
        owner = company.ecs_proc_user_id or company.ecs_ops_manager_id or self.env.ref('base.user_admin')
        due = lines.filtered(lambda l: l.ready and not l.purchase_line_id and not l.request_line_id and l.to_buy > 0
                             and l.order_by and l.order_by <= today)
        if due:
            self.env['mail.thread'].sudo().message_notify(
                partner_ids=owner.partner_id.ids, subject=_('Procurement: order today'),
                body=_('%(n)s item(s) must be ordered today (vendors: %(v)s). Open Procurement > Procurement '
                       'Forecast and create the purchase requests.', n=len(due.product_id),
                       v=', '.join(sorted(set(due.mapped('vendor_id.name')))) or '-'))
        for order, group in lines.filtered(lambda l: not l.ready and l.to_buy > 0).grouped('order_id').items():
            sheet = order.ecs_planning_id
            first = min(group.mapped('date'))
            summary = _('Hand over for procurement: needed %s', first.strftime('%d %b'))
            if sheet and not sheet.activity_ids.filtered(lambda a: a.summary == summary):
                sheet.activity_schedule('mail.mail_activity_data_todo', date_deadline=today,
                                        user_id=(sheet.planner_id or owner).id, summary=summary,
                                        note=_('Procurement needs %(n)s item(s) for this order from %(d)s and cannot '
                                               'buy until planning is handed over.',
                                               n=len(group.product_id), d=first.strftime('%d %b')))


class EcsForecastAlertCron(models.Model):
    _inherit = 'ecs.procurement.plan'

    @api.model
    def _ecs_cron_rolling(self):
        result = super()._ecs_cron_rolling()
        Line = self.env['ecs.procurement.forecast.line'].sudo()
        for company in self.env['res.company'].sudo().search([('ecs_delivery_enabled', '=', True)]):
            Line._ecs_forecast_alerts(company)
        return result
