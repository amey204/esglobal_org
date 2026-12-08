import re
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.custom_crm_sales.models.esg_meal_type import meal_label, meal_window
from .common import ECS_MEALS, local_today, utc_to_local_date, ecs_meals, ecs_meal_order, ecs_meal_selection

WEEKDAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']
MEAL_WORDS = {
    'breakfast': ('breakfast',),
    'lunch': ('lunch',),
    'dinner': ('dinner', 'supper'),
    'snack': ('snack', 'tea'),
    'midnight': ('midnight', 'night'),
}


class EcsDeliveryBaseline(models.Model):
    """The contracted daily quantity per delivery point and meal."""
    _name = 'ecs.delivery.baseline'
    _description = 'Contract Baseline per Site and Meal'
    _order = 'order_id, site_name, meal_sequence, id'

    order_id = fields.Many2one('sale.order', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='order_id.company_id', store=True)
    site_name = fields.Char(string='Delivery Point', required=True)
    meal = fields.Selection(selection=ecs_meal_selection, required=True, default='lunch')
    meal_sequence = fields.Integer(compute='_compute_meal_sequence', store=True)
    qty = fields.Integer(string='Meals / Day', required=True, default=0)
    window = fields.Char(string='Delivery Window', help='E.g. 11:30-12:30.')
    sale_line_id = fields.Many2one(
        'sale.order.line', string='Billed On', ondelete='set null',
        domain="[('order_id', '=', order_id), ('display_type', '=', False)]",
        help='The order line whose unit price is the rate per meal on the billing sheet.')
    price_unit = fields.Float(related='sale_line_id.price_unit', string='Rate')
    event_date = fields.Date(help='Events only: the service date.')
    mon = fields.Boolean(default=True)
    tue = fields.Boolean(default=True)
    wed = fields.Boolean(default=True)
    thu = fields.Boolean(default=True)
    fri = fields.Boolean(default=True)
    sat = fields.Boolean(default=True)
    sun = fields.Boolean(default=True)

    @api.depends('meal')
    def _compute_meal_sequence(self):
        order = {code: index for index, (code, _label) in enumerate(ecs_meals(self.env))}
        for line in self:
            line.meal_sequence = order.get(line.meal, 99)

    def _runs_on(self, day):
        self.ensure_one()
        if self.event_date:
            return day == self.event_date
        return bool(self[WEEKDAYS[day.weekday()]])


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    ecs_delivery_active = fields.Boolean(
        compute='_compute_ecs_delivery_active',
        help='Catering order of a company that runs delivery planning.')
    ecs_service_end = fields.Date(
        string='Service End', help='Industrial contracts: last day mandates are generated. '
                                   'Leave empty to keep rolling while the order is open.')
    ecs_baseline_ids = fields.One2many('ecs.delivery.baseline', 'order_id', string='Delivery Baseline')
    ecs_mandate_count = fields.Integer(compute='_compute_ecs_counts')
    ecs_note_count = fields.Integer(compute='_compute_ecs_counts')
    ecs_sheet_count = fields.Integer(compute='_compute_ecs_counts')
    ecs_mandate_portal_url = fields.Char(compute='_compute_ecs_mandate_portal_url',
                                         string='Client Mandate Link')

    @api.depends('company_id.ecs_delivery_enabled', 'esg_cat_mode')
    def _compute_ecs_delivery_active(self):
        for order in self:
            order.ecs_delivery_active = bool(order.company_id.ecs_delivery_enabled and order.esg_cat_mode)

    def _compute_ecs_counts(self):
        groups = {}
        for model in ('ecs.mandate', 'ecs.delivery.note', 'ecs.billing.sheet'):
            data = self.env[model]._read_group([('order_id', 'in', self.ids)], ['order_id'], ['__count'])
            groups[model] = {order.id: count for order, count in data}
        for order in self:
            order.ecs_mandate_count = groups['ecs.mandate'].get(order.id, 0)
            order.ecs_note_count = groups['ecs.delivery.note'].get(order.id, 0)
            order.ecs_sheet_count = groups['ecs.billing.sheet'].get(order.id, 0)

    def _compute_ecs_mandate_portal_url(self):
        base = self.env['ir.config_parameter'].sudo().get_param('web.base.url')
        for order in self:
            if order.id and order.ecs_delivery_active and order.esg_cat_mode == 'industrial':
                order._portal_ensure_token()
                order.ecs_mandate_portal_url = '%s/my/ecs/orders/%s/mandates?access_token=%s' % (
                    base, order.id, order.access_token)
            else:
                order.ecs_mandate_portal_url = False

    # ------------------------------------------------------------------ baseline
    def _ecs_line_for_meal(self, meal):
        self.ensure_one()
        lines = self.order_line.filtered(lambda line: not line.display_type and line.product_id)
        if meal == 'event':
            return lines[:1]
        words = MEAL_WORDS.get(meal, (meal, meal_label(self.env, meal).lower()))
        for line in lines:
            text = ('%s %s' % (line.product_id.display_name, line.name or '')).lower()
            if any(word in text for word in words):
                return line
        return lines[:1] if len(lines) == 1 else self.env['sale.order.line']

    def _ecs_site_windows(self, site):
        """Split '05:30 / 11:30 / 18:30' into breakfast, lunch and dinner drops."""
        times = re.findall(r'\d{1,2}[:.]\d{2}', site.drop_times or '')
        # The times belong to the meals this site actually takes, in meal order.
        order = ecs_meal_order(self.env)
        served = sorted(site.meal_type_ids.mapped('code'), key=lambda c: order.get(c, 99))
        windows = dict(zip(served, times))
        for code in served:
            windows.setdefault(code, meal_window(self.env, code) or False)
        return windows

    def action_ecs_prepare_baseline(self):
        for order in self.filtered('ecs_delivery_active'):
            if order.ecs_baseline_ids:
                continue
            vals = []
            if order.esg_cat_mode == 'event':
                event_day = utc_to_local_date(order.company_id, order.esg_evt_date) \
                    if order.esg_evt_date else False
                vals.append({
                    'order_id': order.id,
                    'site_name': order.esg_evt_venue or order.partner_shipping_id.name or order.partner_id.name,
                    'meal': 'event',
                    'qty': order.esg_evt_guests or 0,
                    'event_date': event_day,
                    'window': order.esg_evt_date and fields.Datetime.context_timestamp(
                        order, order.esg_evt_date).strftime('%H:%M') or False,
                    'sale_line_id': order._ecs_line_for_meal('event').id,
                })
            else:
                for site in order.esg_cat_site_ids:
                    windows = order._ecs_site_windows(site)
                    for meal in site.meal_type_ids.sorted('sequence').mapped('code'):
                        vals.append({
                                'order_id': order.id,
                                'site_name': site.name,
                                'meal': meal,
                                'qty': site.headcount or 0,
                                'window': windows.get(meal),
                                'sale_line_id': order._ecs_line_for_meal(meal).id,
                            })
                if not vals and order.esg_cat_headcount:
                    # No delivery points recorded: one site at the quoted headcount.
                    for meal in order.esg_cat_meal_type_ids.sorted('sequence').mapped('code'):
                        if True:
                            vals.append({
                                'order_id': order.id,
                                'site_name': order.partner_shipping_id.name or order.partner_id.name,
                                'meal': meal,
                                'qty': order.esg_cat_headcount,
                                'window': meal_window(self.env, meal) or False,
                                'sale_line_id': order._ecs_line_for_meal(meal).id,
                            })
            if vals:
                self.env['ecs.delivery.baseline'].create(vals)
            else:
                order.message_post(body=_(
                    'Delivery planning: no delivery points with meals on this order, so no '
                    'baseline was created. Add them under Delivery Plan.'))
        return True

    # ------------------------------------------------------------------ mandates
    def _ecs_mandate_window(self):
        self.ensure_one()
        company = self.company_id
        today = local_today(company)
        start = max(today, self.esg_expected_start_date or self.date_order.date())
        end = today + timedelta(days=company.ecs_plan_horizon or 14)
        contract_end = self._ecs_contract_end()
        if contract_end:
            end = min(end, contract_end)
        return start, end

    def _ecs_generate_mandates(self):
        Mandate = self.env['ecs.mandate'].sudo()
        created = Mandate
        for order in self.filtered(lambda o: o.ecs_delivery_active and o.state == 'sale'):
            if order.esg_cat_mode == 'event':
                baselines = order.ecs_baseline_ids.filtered('event_date')
                days = sorted(set(baselines.mapped('event_date')))
            else:
                baselines = order.ecs_baseline_ids.filtered(lambda b: not b.event_date)
                start, end = order._ecs_mandate_window()
                days = [start + timedelta(days=n) for n in range((end - start).days + 1)]
            if not baselines or not days:
                continue
            existing = set(Mandate.search([('order_id', '=', order.id), ('date', 'in', days)]).mapped(
                lambda m: (m.site_name, m.meal, m.date)))
            vals = []
            for day in days:
                for baseline in baselines:
                    key = (baseline.site_name, baseline.meal, day)
                    if key in existing or not baseline._runs_on(day):
                        continue
                    vals.append({
                        'order_id': order.id,
                        'baseline_id': baseline.id,
                        'site_name': baseline.site_name,
                        'meal': baseline.meal,
                        'date': day,
                        'baseline_qty': baseline.qty,
                        'qty': baseline.qty,
                        'window': baseline.window,
                        'sale_line_id': baseline.sale_line_id.id,
                        'source': 'baseline',
                        # The order is confirmed, so is its number for the day. The client may still raise or
                        # lower it until the cut-off; that shows as a change against this number.
                        'state': 'confirmed',
                        'confirmed_at': fields.Datetime.now(),
                        'confirmed_by': _('Sales order %s', order.name),
                    })
            if vals:
                created |= Mandate.create(vals)
        return created

    def action_ecs_generate_mandates(self):
        self.action_ecs_prepare_baseline()
        if any(order.state != 'sale' for order in self):
            raise UserError(_('Mandates are generated from confirmed orders only.'))
        created = self._ecs_generate_mandates()
        self._ecs_generate_periods()
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'type': 'success', 'sticky': False,
                       'message': _('%s daily mandates generated.', len(created))},
        }

    def action_confirm(self):
        res = super().action_confirm()
        planned = self.filtered(lambda o: o.ecs_delivery_active and o.state == 'sale')
        if planned:
            planned.action_ecs_prepare_baseline()
            planned._ecs_generate_mandates()
            planned._ecs_generate_periods()
        return res

    # ------------------------------------------------------------------ smart buttons
    def _ecs_open(self, model, name, views='list,form'):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': name, 'res_model': model,
            'view_mode': views, 'domain': [('order_id', '=', self.id)],
            'context': {'default_order_id': self.id},
        }

    def action_ecs_view_mandates(self):
        return self._ecs_open('ecs.mandate', _('Daily Mandates'), 'list,calendar,pivot,form')

    def action_ecs_view_notes(self):
        return self._ecs_open('ecs.delivery.note', _('Delivery Notes'))

    def action_ecs_view_sheets(self):
        return self._ecs_open('ecs.billing.sheet', _('Billing Sheets'))
