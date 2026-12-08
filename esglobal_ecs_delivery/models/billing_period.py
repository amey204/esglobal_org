"""Monthly billing periods of an industrial contract, shown on the sales order."""
from collections import defaultdict
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .common import local_today

PERIOD_STATES = [
    ('upcoming', 'Upcoming'),
    ('running', 'In progress'),
    ('to_bill', 'Ready to bill'),
    ('sent', 'Sent to client'),
    ('signed', 'Signed by client'),
    ('invoiced', 'Invoiced'),
]


class EcsBillingPeriod(models.Model):
    _name = 'ecs.billing.period'
    _description = 'Contract Billing Period'
    _order = 'order_id, date_from'

    order_id = fields.Many2one('sale.order', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='order_id.company_id', store=True)
    currency_id = fields.Many2one(related='order_id.currency_id')
    sequence = fields.Integer(string='Month #')
    name = fields.Char(string='Period', required=True)
    date_from = fields.Date(required=True)
    date_to = fields.Date(required=True)
    sheet_id = fields.Many2one('ecs.billing.sheet', compute='_compute_progress', string='Billing Sheet')
    invoice_id = fields.Many2one('account.move', compute='_compute_progress', string='Invoice')
    state = fields.Selection(PERIOD_STATES, compute='_compute_progress', string='Status')
    meals_signed = fields.Integer(compute='_compute_progress', string='Meals Delivered')
    amount = fields.Monetary(compute='_compute_progress', string='Billed Amount')

    def _compute_progress(self):
        today = local_today(self.env.company)
        Sheet = self.env['ecs.billing.sheet']
        Note = self.env['ecs.delivery.note']
        for period in self:
            sheet = Sheet.search([('order_id', '=', period.order_id.id), ('date_from', '>=', period.date_from),
                                  ('date_to', '<=', period.date_to), ('state', '!=', 'cancel')],
                                 order='id desc', limit=1)
            period.sheet_id = sheet
            period.invoice_id = sheet.invoice_id
            period.amount = sheet.amount_untaxed
            notes = Note.search([('order_id', '=', period.order_id.id), ('state', '=', 'signed'),
                                 ('date', '>=', period.date_from), ('date', '<=', period.date_to)])
            period.meals_signed = sum(notes.mapped('accepted_qty'))
            if sheet.state in ('sent', 'signed', 'approved', 'invoiced'):
                period.state = 'signed' if sheet.state == 'approved' else sheet.state
            elif period.date_from > today:
                period.state = 'upcoming'
            elif period.date_to >= today:
                period.state = 'running'
            else:
                period.state = 'to_bill'

    def action_open_sheet(self):
        self.ensure_one()
        sheet = self.sheet_id
        if not sheet:
            if self.state == 'upcoming':
                raise UserError(_('%s has not started yet.', self.name))
            sheet = self.env['ecs.billing.sheet'].create({
                'order_id': self.order_id.id, 'company_id': self.order_id.company_id.id,
                'date_from': self.date_from, 'date_to': self.date_to,
            })
        return {'type': 'ir.actions.act_window', 'res_model': 'ecs.billing.sheet', 'res_id': sheet.id,
                'views': [(False, 'form')]}


class SaleOrderPeriods(models.Model):
    _inherit = 'sale.order'

    ecs_period_ids = fields.One2many('ecs.billing.period', 'order_id', string='Billing Periods')
    ecs_period_progress = fields.Char(compute='_compute_ecs_period_progress', string='Contract Progress')

    def _compute_ecs_period_progress(self):
        for order in self:
            periods = order.ecs_period_ids
            if not periods:
                order.ecs_period_progress = False
                continue
            invoiced = len(periods.filtered(lambda p: p.state == 'invoiced'))
            to_bill = len(periods.filtered(lambda p: p.state in ('to_bill', 'sent', 'signed')))
            order.ecs_period_progress = _(
                '%(done)s of %(total)s month(s) invoiced · %(open)s waiting to be billed · %(left)s to come',
                done=invoiced, total=len(periods), open=to_bill,
                left=len(periods) - invoiced - to_bill)

    def _ecs_contract_end(self):
        self.ensure_one()
        if self.ecs_service_end:
            return self.ecs_service_end
        start = self.esg_expected_start_date or self.date_order.date()
        if self.esg_duration and self.esg_duration_unit:
            step = {'days': relativedelta(days=1), 'weeks': relativedelta(weeks=1),
                    'months': relativedelta(months=1), 'years': relativedelta(years=1)}[self.esg_duration_unit]
            return start + step * int(self.esg_duration) - timedelta(days=1)
        return False

    def _ecs_generate_periods(self):
        """Calendar-month periods from service start to contract end (or the planned horizon)."""
        Period = self.env['ecs.billing.period'].sudo()
        for order in self.filtered(lambda o: o.ecs_delivery_active and o.esg_cat_mode == 'industrial'):
            start = order.esg_expected_start_date or order.date_order.date()
            end = order._ecs_contract_end()
            if not end:
                last = self.env['ecs.mandate'].search([('order_id', '=', order.id)], order='date desc', limit=1)
                end = last.date or start
            existing = set(order.ecs_period_ids.mapped('date_from'))
            cursor, number, vals = start, 1, []
            while cursor <= end:
                month_end = (cursor.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
                period_end = min(month_end, end)
                if cursor not in existing:
                    vals.append({'order_id': order.id, 'sequence': number, 'date_from': cursor, 'date_to': period_end,
                                 'name': _('Month %(n)s · %(month)s', n=number, month=cursor.strftime('%b %Y'))})
                cursor, number = period_end + timedelta(days=1), number + 1
            if vals:
                Period.create(vals)

    def action_ecs_generate_periods(self):
        self._ecs_generate_periods()
        return True

    def _ecs_sync_delivered(self):
        """Signed deliveries plus approved adjustments become the order lines' delivered quantity."""
        for order in self.filtered('ecs_delivery_active'):
            per_meal = defaultdict(int)
            notes = self.env['ecs.delivery.note'].sudo().search([('order_id', '=', order.id), ('state', '=', 'signed')])
            for note in notes:
                per_meal[note.meal] += note.delivered_qty
            adjustments = self.env['ecs.delivery.adjustment'].sudo().search(
                [('order_id', '=', order.id), ('state', '=', 'approved')])
            for adjustment in adjustments:
                per_meal[adjustment.meal] += adjustment.qty
            per_line = defaultdict(int)
            for meal, qty in per_meal.items():
                baseline = order.ecs_baseline_ids.filtered(lambda b: b.meal == meal and b.sale_line_id)[:1]
                line = baseline.sale_line_id or order._ecs_line_for_meal(meal)
                if line:
                    per_line[line] += qty
            for line, qty in per_line.items():
                if line.qty_delivered_method == 'manual':
                    line.sudo().qty_delivered = qty
