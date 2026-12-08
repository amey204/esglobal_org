from collections import Counter, defaultdict
from datetime import datetime, timedelta
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

class SalesDashboard(models.AbstractModel):
    _name = 'esg.sales.dashboard'
    _description = 'ES Global Sales Dashboard'

    def _check_dashboard_access(self):
        if not self.env.su and not self.env.user.has_group('sales_team.group_sale_salesman'):
            raise AccessError(_('Sales access is required to view this dashboard.'))

    def _domains(self, filters):
        self._check_dashboard_access()
        filters = filters or {}
        now = fields.Datetime.now()
        period = filters.get('period', '90')
        if period == 'quarter':
            start = datetime(now.year, ((now.month - 1) // 3) * 3 + 1, 1)
        elif period == 'year':
            start = datetime(now.year, 1, 1)
        elif period in ('30', '90'):
            start = now - timedelta(days=int(period))
        else:
            raise UserError(_('Choose a valid dashboard period.'))
        # The company the user is working in, not every company ticked in the
        # switcher: a Catering GM was reading Manpower's pipeline.
        company = self.env.company
        common = [('company_id', '=', company.id)]
        if filters.get('salesperson_id'):
            common += [('user_id', '=', int(filters['salesperson_id']))]
        leads = [('company_id', '=', company.id)]
        if filters.get('salesperson_id'):
            leads += [('user_id', '=', int(filters['salesperson_id']))]
        orders = common + [('esg_revision_superseded', '=', False)]
        if filters.get('service_type'):
            try:
                type_id = int(filters['service_type'])
            except (TypeError, ValueError):
                raise UserError(_('Choose a valid service type.'))
            leads += [('esg_service_type_id', '=', type_id)]
            orders += [('esg_service_type_id', '=', type_id)]
        return start, now, leads, orders

    def _my_pending_requests(self, order_ids):
        if 'dynamic.approval.request' not in self.env:
            return []
        Request = self.env['dynamic.approval.request']
        if not Request.has_access('read'):
            return []
        return Request.search([('res_model', '=', 'sale.order'), ('res_id', 'in', order_ids), ('state', '=', 'pending')]).filtered('can_approve')

    def _esg_deal_sets(self, start, now, lead_domain, order_domain):
        Lead = self.env['crm.lead'].with_context(active_test=False)
        Order = self.env['sale.order']
        # Won, as the ES Global flow means it: the client accepted (deal in
        # Won or a later stage) or the quotation became an order. Odoo's own
        # won flag needs a 'won' stage, which these pipelines reach only at
        # the end, so it read 0 while orders were being confirmed.
        confirmed_all = Order.search(order_domain + [('state', '=', 'sale'), ('opportunity_id', '!=', False)])
        first_confirmed = {}
        for order in confirmed_all:
            when = order.date_order
            lead_id = order.opportunity_id.id
            if lead_id not in first_confirmed or when < first_confirmed[lead_id]:
                first_confirmed[lead_id] = when
        opportunities = Lead.search(lead_domain + [('type', '=', 'opportunity')])
        def won_on(lead):
            if lead.id in first_confirmed:
                return first_confirmed[lead.id]
            if lead.active and 'esg_won_phase' in lead._fields and lead.esg_won_phase:
                return lead.date_last_stage_update or lead.write_date
            if lead.won_status == 'won':
                return lead.date_closed
            return False
        won = opportunities.filtered(lambda lead: (won_on(lead) or datetime.min) >= start and won_on(lead) <= now)
        lost = opportunities.filtered(lambda lead: lead.won_status == 'lost' and lead.date_closed
                                      and start <= lead.date_closed <= now)
        won_any = opportunities.filtered(won_on)
        # Open pipeline is everything still open now, whenever it was created.
        pipeline = opportunities.filtered(lambda lead: lead.active and lead.won_status != 'lost'
                                          and lead not in won_any)
        return won, lost, won_any, pipeline, won_on

    @api.model
    def get_dashboard_data(self, filters=None):
        start, now, lead_domain, order_domain = self._domains(filters)
        Lead = self.env['crm.lead'].with_context(active_test=False)
        Order = self.env['sale.order']
        created = Lead.search(lead_domain + [('create_date', '>=', start), ('create_date', '<=', now)])
        won, lost, won_any, pipeline, won_on = self._esg_deal_sets(start, now, lead_domain, order_domain)
        orders = Order.search(order_domain + [('create_date', '>=', start), ('create_date', '<=', now)])
        confirmed = Order.search(order_domain + [('state', '=', 'sale'), ('date_order', '>=', start), ('date_order', '<=', now)])
        currency = self.env.company.currency_id
        def value(amount, from_currency, date):
            return from_currency._convert(amount, currency, self.env.company, date or fields.Date.today())
        def series(counter):
            return [{'label': str(key), 'value': val} for key, val in counter.most_common()]
        pipeline_value = sum(value(lead.expected_revenue, lead.company_currency, fields.Date.today()) for lead in pipeline)
        by_source = Counter(lead.source_id.display_name or _('Unspecified') for lead in created)
        reasons = Counter(lead.lost_reason_id.display_name or _('Unspecified') for lead in lost)
        executives = defaultdict(lambda: {'won': 0, 'lost': 0})
        for lead in won: executives[lead.user_id.display_name or _('Unassigned')]['won'] += 1
        for lead in lost: executives[lead.user_id.display_name or _('Unassigned')]['lost'] += 1
        scorecard = [{'label': name, **counts, 'rate': round(100 * counts['won'] / (counts['won'] + counts['lost']))} for name, counts in executives.items()]
        scorecard.sort(key=lambda row: row['won'], reverse=True)
        months = []
        cursor = start.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        while cursor <= now:
            months.append(cursor.strftime('%Y-%m'))
            cursor = cursor.replace(year=cursor.year + 1, month=1) if cursor.month == 12 else cursor.replace(month=cursor.month + 1)
        created_by_month = Counter(lead.create_date.strftime('%Y-%m') for lead in created)
        won_by_month = Counter(won_on(lead).strftime('%Y-%m') for lead in won)
        trend = [{'label': month, 'leads': created_by_month[month], 'won': won_by_month[month]} for month in months]
        company_types = self.env['esg.crm.service.type'].search(
            self.env.company._esg_service_type_domain()) if hasattr(self.env.company, '_esg_service_type_domain') \
            else self.env['esg.crm.service.type'].search([])
        services = {str(t.id): t.display_name for t in company_types}
        service_value = Counter()
        monthly_service = defaultdict(Counter)
        for order in confirmed:
            service = order.esg_service_type_id.display_name or _('Unspecified')
            amount = value(order.amount_untaxed, order.currency_id, order.date_order.date())
            service_value[service] += amount
            monthly_service[order.date_order.strftime('%Y-%m')][service] += amount
        service_months = [{'label': month, 'segments': [{'label': label, 'value': monthly_service[month][label]} for label in services.values()] + [{'label': _('Unspecified'), 'value': monthly_service[month][_('Unspecified')]}]} for month in months]
        revisions = Counter()
        # Fetch confirmed revisions once for the whole won cohort.
        won_quotes = Order.search(order_domain + [('opportunity_id', 'in', won.ids), ('state', '=', 'sale')])
        latest_revisions = defaultdict(int)
        for quote in won_quotes:
            latest_revisions[quote.opportunity_id.id] = max(latest_revisions[quote.opportunity_id.id], quote.esg_revision_number)
        for lead in won:
            number = latest_revisions[lead.id]
            revisions['Rev-00' if not number else ('1 revision' if number == 1 else '2 revisions' if number == 2 else '3 or more')] += 1
        pending = orders.filtered(lambda order: 'dyn_approval_state' in order._fields and order.dyn_approval_state == 'pending')
        queue = []
        for request in self._my_pending_requests(pending.ids):
                order = Order.browse(request.res_id)
                requested = request.request_date
                hours = max(0, (now - (requested or order.create_date)).total_seconds() / 3600)
                queue.append({'id': order.id, 'name': order.name, 'customer': order.partner_id.display_name,
                              'salesperson': order.user_id.display_name or _('Unassigned'), 'hours': round(hours, 1),
                              'amount': value(order.amount_untaxed, order.currency_id, fields.Date.today())})
        queue.sort(key=lambda row: row['hours'], reverse=True)
        # Read approval requests only with the caller's own ACLs and record rules.
        approval_hours = []
        approval_weeks = defaultdict(list)
        if 'dynamic.approval.request' in self.env:
            Request = self.env['dynamic.approval.request']
            if Request.has_access('read'):
                requests = Request.search([('res_model', '=', 'sale.order'), ('res_id', 'in', orders.ids), ('state', '=', 'approved')])
                for request in requests:
                    approved = request.line_ids.filtered(lambda line: line.state == 'approved' and line.date)
                    if approved:
                        decided = max(approved.mapped('date'))
                        submitted = request.request_date or request.create_date
                        hours = max(0, (decided - submitted).total_seconds() / 3600)
                        approval_hours.append(hours)
                        approval_weeks[decided.strftime('%Y-W%W')].append(hours)
        turnaround = sum(approval_hours) / len(approval_hours) if approval_hours else None
        within_target = round(100 * sum(hours <= 12 for hours in approval_hours) / len(approval_hours)) if approval_hours else None
        sent_leads = set(Order.search(order_domain + ['|', ('state', 'in', ('sent', 'sale')), ('signed_on', '!=', False)]).mapped('opportunity_id').ids)
        funnel = [{'label': _('Leads'), 'value': len(created)},
                  {'label': _('Qualified / Opportunities'), 'value': len(created.filtered(lambda lead: lead.type == 'opportunity'))},
                  {'label': _('Quotation Sent'), 'value': len(set(created.ids) & sent_leads)},
                  {'label': _('Won'), 'value': len(created & won_any)}]
        accessible_people = Lead.search([('company_id', '=', self.env.company.id)]).mapped('user_id') | Order.search([('company_id', '=', self.env.company.id)]).mapped('user_id')
        return {'company_name': self.env.company.display_name, 'queue_count': len(queue), 'currency': currency.name, 'symbol': currency.symbol, 'as_of': fields.Datetime.to_string(now),
                'salespeople': [{'id': user.id, 'name': user.display_name} for user in accessible_people.sorted('name')],
                'services': [{'key': key, 'name': label} for key, label in services.items()],
                'kpis': {'pipeline': pipeline_value, 'won': len(won), 'win_rate': round(100 * len(won) / (len(won) + len(lost)), 1) if won or lost else 0,
                         'turnaround': round(turnaround, 1) if turnaround is not None else None, 'pending': len(pending), 'oldest': max((row['hours'] for row in queue), default=0)},
                'funnel': funnel, 'trend': trend, 'service_value': series(service_value), 'service_months': service_months,
                'approval_trend': [{'label': key, 'value': round(sum(hours) / len(hours), 1)} for key, hours in sorted(approval_weeks.items())],
                'within_target': within_target, 'scorecard': scorecard, 'lost_reasons': series(reasons), 'sources': series(by_source),
                'revisions': [{'label': label, 'value': revisions[label]} for label in ['Rev-00', '1 revision', '2 revisions', '3 or more']],
                'queue': queue[:20], 'security_available': False, 'approval_available': 'dyn_approval_state' in Order._fields}

    @api.model
    def action_open_dashboard_report(self, key, filters=None):
        start, now, leads, orders = self._domains(filters)
        lead_created = leads + [('create_date', '>=', start), ('create_date', '<=', now)]
        lead_closed = leads + [('type', '=', 'opportunity'), ('date_closed', '>=', start), ('date_closed', '<=', now)]
        order_created = orders + [('create_date', '>=', start), ('create_date', '<=', now)]
        deal_sets = self._esg_deal_sets(start, now, leads, orders)
        reports = {
            'pipeline': ('crm.lead', [('id', 'in', deal_sets[3].ids)], 'Open Pipeline'),
            'leads': ('crm.lead', lead_created, 'Leads and Opportunities'),
            'won': ('crm.lead', [('id', 'in', deal_sets[0].ids)], 'Won Deals'),
            'closed': ('crm.lead', lead_closed, 'Sales Executive Scorecard'),
            'lost': ('crm.lead', lead_closed + [('active', '=', False), ('probability', '=', 0)], 'Lost Analysis'),
            'sources': ('crm.lead', lead_created, 'Leads by Enquiry Source'),
            'sales': ('sale.order', orders + [('state', '=', 'sale'), ('date_order', '>=', start), ('date_order', '<=', now)], 'Sales by Service Type'),
            'revisions': ('sale.order', orders + [('opportunity_id', 'in', deal_sets[0].ids)], 'Quotation Revisions'),
        }
        if key in ('pending', 'my_pending', 'approval'):
            if 'dyn_approval_state' not in self.env['sale.order']._fields:
                raise UserError(_('The approval workflow is not configured.'))
            domain = order_created + [('dyn_approval_state', '=', 'approved' if key == 'approval' else 'pending')]
            if key == 'my_pending':
                records = self.env['sale.order'].search(domain)
                domain = [('id', 'in', [request.res_id for request in self._my_pending_requests(records.ids)])]
            reports[key] = ('sale.order', domain, 'My Quotation Approvals' if key == 'my_pending' else 'Quotation Approvals')
        if key not in reports:
            raise UserError(_('Unknown dashboard report.'))
        model, domain, title = reports[key]
        return {'type': 'ir.actions.act_window', 'name': _(title), 'res_model': model,
                'view_mode': 'list,form', 'domain': domain, 'context': {'active_test': False}}
