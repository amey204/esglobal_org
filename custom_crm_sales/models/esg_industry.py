# -*- coding: utf-8 -*-
"""Industry controls the sales flow was missing.

* Shipping agency: the final disbursement account (FDA) reconciled against the
  proforma (PDA) and the advance received.
* Freight forwarding: carrier buy rates with a validity, and their surcharges.
* Projects (engineering): a tender register, retention and a payment schedule.
* Every business: sales targets against confirmed orders.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


# ----------------------------------------------------------------------
# Shipping: final disbursement account
# ----------------------------------------------------------------------
class EsgShippingFdaLine(models.Model):
    _name = 'esg.shipping.fda.line'
    _description = 'Final Disbursement Account Line'
    _order = 'sequence, id'

    order_id = fields.Many2one('sale.order', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(string='Service Item', required=True)
    currency_id = fields.Many2one(related='order_id.currency_id')
    pda_amount = fields.Monetary(string='PDA Estimate', currency_field='currency_id')
    actual_amount = fields.Monetary(string='Actual (FDA)', currency_field='currency_id')
    variance = fields.Monetary(compute='_compute_variance', currency_field='currency_id', store=True)
    voucher_ref = fields.Char(string='Voucher / Receipt', help='Port, vendor or authority receipt supporting the actual amount.')

    @api.depends('pda_amount', 'actual_amount')
    def _compute_variance(self):
        for line in self:
            line.variance = line.actual_amount - line.pda_amount


class SaleOrderShippingFda(models.Model):
    _inherit = 'sale.order'

    esg_fda_line_ids = fields.One2many('esg.shipping.fda.line', 'order_id', string='Final Disbursement Account', copy=False)
    esg_fda_state = fields.Selection(
        [('none', 'Not started'), ('draft', 'Being prepared'), ('issued', 'Issued to principal'),
         ('settled', 'Settled')], string='FDA Status', default='none', copy=False, tracking=True)
    esg_fda_date = fields.Date(string='FDA Date', copy=False)
    esg_fda_pda_total = fields.Monetary(compute='_compute_esg_fda_totals', string='PDA Total', currency_field='currency_id')
    esg_fda_total = fields.Monetary(compute='_compute_esg_fda_totals', string='FDA Total', currency_field='currency_id')
    esg_fda_funds_received = fields.Monetary(
        string='Funds Received', currency_field='currency_id', copy=False,
        help='Advance funds received from the principal against the PDA.')
    esg_fda_balance = fields.Monetary(
        compute='_compute_esg_fda_totals', string='Balance', currency_field='currency_id',
        help='FDA total less funds received. Positive: due from the principal. Negative: refund due to the principal.')
    esg_fda_balance_label = fields.Char(compute='_compute_esg_fda_totals')

    @api.depends('esg_fda_line_ids.pda_amount', 'esg_fda_line_ids.actual_amount', 'esg_fda_funds_received')
    def _compute_esg_fda_totals(self):
        for order in self:
            order.esg_fda_pda_total = sum(order.esg_fda_line_ids.mapped('pda_amount'))
            order.esg_fda_total = sum(order.esg_fda_line_ids.mapped('actual_amount'))
            order.esg_fda_balance = order.esg_fda_total - order.esg_fda_funds_received
            if not order.esg_fda_line_ids:
                order.esg_fda_balance_label = False
            elif order.currency_id.is_zero(order.esg_fda_balance):
                order.esg_fda_balance_label = _('Settled in full')
            elif order.esg_fda_balance > 0:
                order.esg_fda_balance_label = _('Due from principal')
            else:
                order.esg_fda_balance_label = _('Refund due to principal')

    def action_esg_fda_prepare(self):
        """Start the FDA from the PDA: one line per charge, actual = estimate."""
        for order in self:
            if order.state != 'sale':
                raise UserError(_('The FDA is prepared after the PDA is confirmed as an order.'))
            if order.esg_fda_line_ids:
                raise UserError(_('The FDA has already been started for %s.', order.name))
            lines = order.order_line.filtered(lambda l: not l.display_type)
            order.write({
                'esg_fda_state': 'draft',
                'esg_fda_line_ids': [fields.Command.create({
                    'sequence': line.sequence, 'name': line.name.splitlines()[0] if line.name else line.product_id.display_name,
                    'pda_amount': line.price_subtotal, 'actual_amount': line.price_subtotal,
                }) for line in lines],
            })
        return True

    def action_esg_fda_issue(self):
        for order in self:
            if not order.esg_fda_line_ids:
                raise UserError(_('Add the actual charges before issuing the FDA.'))
            missing = order.esg_fda_line_ids.filtered(
                lambda l: not order.currency_id.is_zero(l.variance) and not l.voucher_ref)
            if missing:
                raise UserError(_(
                    'Record the voucher or receipt for every line that differs from the PDA: %s',
                    ', '.join(missing.mapped('name'))))
            order.write({'esg_fda_state': 'issued', 'esg_fda_date': fields.Date.context_today(order)})
            order.message_post(body=_(
                'FDA issued: %(fda)s against a PDA of %(pda)s; funds received %(funds)s; %(label)s %(bal)s.',
                fda='{:,.2f}'.format(order.esg_fda_total), pda='{:,.2f}'.format(order.esg_fda_pda_total),
                funds='{:,.2f}'.format(order.esg_fda_funds_received), label=order.esg_fda_balance_label,
                bal='{:,.2f}'.format(abs(order.esg_fda_balance))))
        return True

    def action_esg_fda_settle(self):
        for order in self:
            if order.esg_fda_state != 'issued':
                raise UserError(_('Issue the FDA before settling it.'))
            order.esg_fda_state = 'settled'
            order.message_post(body=_('FDA settled with the principal.'))
        return True

    def action_esg_fda_reopen(self):
        self.filtered(lambda o: o.esg_fda_state in ('issued', 'settled')).write({'esg_fda_state': 'draft'})
        return True


# ----------------------------------------------------------------------
# Freight: carrier buy rates and surcharges
# ----------------------------------------------------------------------
class EsgFreightSurchargeType(models.Model):
    _name = 'esg.freight.surcharge.type'
    _description = 'Freight Surcharge Type'
    _order = 'code'

    code = fields.Char(required=True, help='BAF, THC, PSS, DGS ...')
    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    _unique_code = models.Constraint('UNIQUE(code)', 'This surcharge code already exists.')

    @api.depends('code', 'name')
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = '%s – %s' % (rec.code, rec.name) if rec.code else rec.name


class EsgFreightRate(models.Model):
    _name = 'esg.freight.rate'
    _description = 'Carrier Buy Rate'
    _order = 'valid_to desc, id desc'
    _inherit = ['mail.thread']

    name = fields.Char(compute='_compute_name', store=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    carrier_id = fields.Many2one('res.partner', string='Carrier / Line', required=True, tracking=True)
    mode = fields.Selection([('sea', 'Sea'), ('air', 'Air'), ('road', 'Road')], required=True, default='sea')
    origin = fields.Char(string='Port / Airport of Loading', required=True)
    destination = fields.Char(string='Port / Airport of Discharge', required=True)
    unit = fields.Selection(
        [('20gp', "20' GP"), ('40gp', "40' GP"), ('40hc', "40' HC"), ('lcl_cbm', 'LCL per CBM'),
         ('kg', 'Per chargeable kg'), ('truck', 'Per truck'), ('shipment', 'Per shipment')],
        string='Rate Basis', required=True, default='20gp')
    currency_id = fields.Many2one('res.currency', required=True, default=lambda self: self.env.company.currency_id)
    rate = fields.Monetary(string='Buy Rate', currency_field='currency_id', required=True, tracking=True)
    transit_days = fields.Char(string='Transit Time (days)')
    free_days = fields.Integer(string='Free Days', help='Free time at destination before detention / demurrage.')
    valid_from = fields.Date(required=True, default=fields.Date.context_today)
    valid_to = fields.Date(required=True, tracking=True)
    is_expired = fields.Boolean(compute='_compute_is_expired', search='_search_is_expired')
    surcharge_ids = fields.One2many('esg.freight.rate.surcharge', 'rate_id', string='Surcharges', copy=True)
    all_in = fields.Monetary(compute='_compute_all_in', string='All-in Buy Rate', currency_field='currency_id')
    note = fields.Char()
    active = fields.Boolean(default=True)

    @api.depends('carrier_id', 'origin', 'destination', 'unit', 'valid_to')
    def _compute_name(self):
        units = dict(self._fields['unit'].selection)
        for rec in self:
            rec.name = '%s · %s → %s · %s' % (
                rec.carrier_id.name or '', rec.origin or '', rec.destination or '', units.get(rec.unit, ''))

    @api.depends('valid_to')
    def _compute_is_expired(self):
        today = fields.Date.context_today(self)
        for rec in self:
            rec.is_expired = bool(rec.valid_to and rec.valid_to < today)

    def _search_is_expired(self, operator, value):
        today = fields.Date.context_today(self)
        expired = (operator in ('=', 'in') and bool(value)) or (operator in ('!=', 'not in') and not value)
        return [('valid_to', '<', today)] if expired else [('valid_to', '>=', today)]

    @api.depends('rate', 'surcharge_ids.amount')
    def _compute_all_in(self):
        for rec in self:
            rec.all_in = rec.rate + sum(rec.surcharge_ids.mapped('amount'))

    @api.constrains('valid_from', 'valid_to')
    def _check_validity(self):
        for rec in self:
            if rec.valid_to and rec.valid_from and rec.valid_to < rec.valid_from:
                raise ValidationError(_('"Valid to" must be on or after "Valid from".'))


class EsgFreightRateSurcharge(models.Model):
    _name = 'esg.freight.rate.surcharge'
    _description = 'Carrier Rate Surcharge'

    rate_id = fields.Many2one('esg.freight.rate', required=True, ondelete='cascade')
    type_id = fields.Many2one('esg.freight.surcharge.type', string='Surcharge', required=True)
    currency_id = fields.Many2one(related='rate_id.currency_id')
    amount = fields.Monetary(currency_field='currency_id', required=True)


class EsgFreightCharge(models.Model):
    """Buy-side build-up of a freight quotation: base freight and surcharges."""
    _name = 'esg.freight.charge'
    _description = 'Freight Quotation Charge'
    _order = 'sequence, id'

    order_id = fields.Many2one('sale.order', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(required=True)
    kind = fields.Selection([('freight', 'Base freight'), ('surcharge', 'Surcharge')], default='surcharge', required=True)
    surcharge_type_id = fields.Many2one('esg.freight.surcharge.type')
    currency_id = fields.Many2one(related='order_id.currency_id')
    quantity = fields.Float(default=1.0)
    buy_amount = fields.Monetary(string='Buy (per unit)', currency_field='currency_id')
    sell_amount = fields.Monetary(string='Sell (per unit)', currency_field='currency_id')
    buy_total = fields.Monetary(compute='_compute_totals', currency_field='currency_id', store=True)
    sell_total = fields.Monetary(compute='_compute_totals', currency_field='currency_id', store=True)

    @api.depends('quantity', 'buy_amount', 'sell_amount')
    def _compute_totals(self):
        for line in self:
            line.buy_total = line.quantity * line.buy_amount
            line.sell_total = line.quantity * line.sell_amount


class SaleOrderFreightRate(models.Model):
    _inherit = 'sale.order'

    esg_freight_rate_id = fields.Many2one(
        'esg.freight.rate', string='Carrier Rate', copy=False,
        domain="[('company_id', '=', company_id)]",
        help='The carrier buy rate this quotation is priced from.')
    esg_freight_rate_valid_to = fields.Date(related='esg_freight_rate_id.valid_to', string='Carrier Rate Valid To')
    esg_freight_rate_expired = fields.Boolean(compute='_compute_esg_freight_rate_expired')
    esg_freight_units = fields.Float(string='Units', default=1.0, help='Containers, CBM or chargeable kg, per the rate basis.')
    esg_freight_charge_ids = fields.One2many('esg.freight.charge', 'order_id', string='Freight Charges', copy=True)
    esg_freight_buy_total = fields.Monetary(compute='_compute_esg_freight_totals', currency_field='currency_id', string='Total Buy')
    esg_freight_sell_total = fields.Monetary(compute='_compute_esg_freight_totals', currency_field='currency_id', string='Total Sell')
    esg_free_days = fields.Integer(string='Free Days', help='Free time before detention / demurrage, printed on the quotation.')

    @api.depends('esg_freight_rate_id.valid_to')
    def _compute_esg_freight_rate_expired(self):
        today = fields.Date.context_today(self)
        for order in self:
            valid_to = order.esg_freight_rate_id.valid_to
            order.esg_freight_rate_expired = bool(valid_to and valid_to < today)

    @api.depends('esg_freight_charge_ids.buy_total', 'esg_freight_charge_ids.sell_total')
    def _compute_esg_freight_totals(self):
        for order in self:
            order.esg_freight_buy_total = sum(order.esg_freight_charge_ids.mapped('buy_total'))
            order.esg_freight_sell_total = sum(order.esg_freight_charge_ids.mapped('sell_total'))

    def action_esg_apply_freight_rate(self):
        """Load the carrier's base freight and surcharges as the buy build-up."""
        for order in self:
            rate = order.esg_freight_rate_id
            if not rate:
                raise UserError(_('Choose a carrier rate first.'))
            if rate.is_expired:
                raise UserError(_(
                    'The carrier rate %(rate)s expired on %(date)s. Ask the carrier for a current rate.',
                    rate=rate.display_name, date=rate.valid_to))
            company = order.company_id
            today = fields.Date.context_today(order)
            convert = lambda amount: rate.currency_id._convert(amount, order.currency_id, company, today)
            units = order.esg_freight_units or 1.0
            charges = [fields.Command.clear(), fields.Command.create({
                'sequence': 1, 'kind': 'freight', 'quantity': units,
                'name': _('Freight %(o)s → %(d)s (%(u)s)', o=rate.origin, d=rate.destination,
                          u=dict(rate._fields['unit'].selection)[rate.unit]),
                'buy_amount': convert(rate.rate), 'sell_amount': convert(rate.rate),
            })]
            for index, surcharge in enumerate(rate.surcharge_ids, start=2):
                charges.append(fields.Command.create({
                    'sequence': index, 'kind': 'surcharge', 'quantity': units,
                    'surcharge_type_id': surcharge.type_id.id, 'name': surcharge.type_id.display_name,
                    'buy_amount': convert(surcharge.amount), 'sell_amount': convert(surcharge.amount),
                }))
            values = {'esg_freight_charge_ids': charges}
            if 'esg_logistics_carrier_line' in order._fields and not order.esg_logistics_carrier_line:
                values['esg_logistics_carrier_line'] = rate.carrier_id.name
            if 'esg_logistics_transit_time' in order._fields and rate.transit_days and not order.esg_logistics_transit_time:
                values['esg_logistics_transit_time'] = rate.transit_days
            if rate.free_days and not order.esg_free_days:
                values['esg_free_days'] = rate.free_days
            if not order.validity_date or order.validity_date > rate.valid_to:
                values['validity_date'] = rate.valid_to
            order.write(values)
        return True

    def _esg_assert_freight_rate_current(self):
        for order in self:
            if order.esg_freight_rate_expired and order.state in ('draft', 'sent'):
                raise UserError(_(
                    'Quotation %(order)s is priced from a carrier rate that expired on %(date)s. '
                    'Refresh the carrier rate before sending or confirming.',
                    order=order.name, date=order.esg_freight_rate_valid_to))

    def action_quotation_send(self):
        self._esg_assert_freight_rate_current()
        return super().action_quotation_send()

    def action_confirm(self):
        self._esg_assert_freight_rate_current()
        return super().action_confirm()


# ----------------------------------------------------------------------
# Projects: tender register, retention and payment schedule
# ----------------------------------------------------------------------
class EsgTender(models.Model):
    _name = 'esg.tender'
    _description = 'Tender'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'submission_deadline, id desc'

    name = fields.Char(string='Tender Title', required=True, tracking=True)
    reference = fields.Char(string='Tender No.', tracking=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    partner_id = fields.Many2one('res.partner', string='Client / Authority', required=True)
    lead_id = fields.Many2one('crm.lead', string='Opportunity', domain="[('type', '=', 'opportunity')]")
    user_id = fields.Many2one('res.users', string='Bid Owner', default=lambda self: self.env.user, tracking=True)
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.company.currency_id)
    estimated_value = fields.Monetary(currency_field='currency_id')
    clarification_deadline = fields.Date()
    submission_deadline = fields.Datetime(required=True, tracking=True)
    days_left = fields.Integer(compute='_compute_days_left')
    tender_fee = fields.Monetary(currency_field='currency_id')
    bid_bond_required = fields.Boolean(string='Bid Bond Required')
    bid_bond_amount = fields.Monetary(currency_field='currency_id')
    bid_bond_ref = fields.Char(string='Bid Bond Ref.')
    bid_bond_expiry = fields.Date()
    performance_bond_percent = fields.Float(string='Performance Bond %')
    retention_percent = fields.Float(string='Retention %')
    state = fields.Selection(
        [('preparing', 'Preparing'), ('submitted', 'Submitted'), ('awarded', 'Awarded'),
         ('lost', 'Lost'), ('cancelled', 'Cancelled')], default='preparing', tracking=True, required=True)
    result_note = fields.Text(string='Result / Feedback')

    @api.depends('submission_deadline', 'state')
    def _compute_days_left(self):
        now = fields.Datetime.now()
        for rec in self:
            rec.days_left = (rec.submission_deadline - now).days if rec.submission_deadline and rec.state == 'preparing' else 0

    def action_submit(self):
        for rec in self:
            if rec.bid_bond_required and not rec.bid_bond_ref:
                raise UserError(_('Record the bid bond reference before marking "%s" as submitted.', rec.name))
            rec.state = 'submitted'

    def action_award(self):
        self.write({'state': 'awarded'})

    def action_lost(self):
        self.write({'state': 'lost'})

    def action_reset(self):
        self.write({'state': 'preparing'})


class CrmLeadTender(models.Model):
    _inherit = 'crm.lead'

    esg_tender_ids = fields.One2many('esg.tender', 'lead_id', string='Tenders')
    esg_tender_count = fields.Integer(compute='_compute_esg_tender_count')

    def _compute_esg_tender_count(self):
        for lead in self:
            lead.esg_tender_count = len(lead.esg_tender_ids)

    def action_esg_open_tenders(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Tenders'), 'res_model': 'esg.tender',
            'view_mode': 'list,form', 'domain': [('lead_id', '=', self.id)],
            'context': {'default_lead_id': self.id, 'default_partner_id': self.partner_id.id,
                        'default_company_id': self.company_id.id, 'default_name': self.name},
        }


class EsgBillingMilestone(models.Model):
    _name = 'esg.billing.milestone'
    _description = 'Payment Schedule Milestone'
    _order = 'sequence, id'

    order_id = fields.Many2one('sale.order', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(string='Milestone', required=True)
    percent = fields.Float(string='%', required=True)
    currency_id = fields.Many2one(related='order_id.currency_id')
    amount = fields.Monetary(compute='_compute_amount', currency_field='currency_id')

    @api.depends('percent', 'order_id.amount_untaxed')
    def _compute_amount(self):
        for line in self:
            line.amount = line.order_id.amount_untaxed * line.percent / 100.0


class SaleOrderProjectTerms(models.Model):
    _inherit = 'sale.order'

    esg_retention_percent = fields.Float(
        string='Retention %', help='Withheld from each progress payment and released after the defects liability period.')
    esg_retention_release = fields.Char(
        string='Retention Release', help='e.g. "50% at handover, 50% after the 12-month defects liability period".')
    esg_performance_bond_percent = fields.Float(string='Performance Bond %')
    esg_milestone_ids = fields.One2many('esg.billing.milestone', 'order_id', string='Payment Schedule', copy=True)
    esg_milestone_total = fields.Float(compute='_compute_esg_milestone_total', string='Schedule Total %')

    @api.depends('esg_milestone_ids.percent')
    def _compute_esg_milestone_total(self):
        for order in self:
            order.esg_milestone_total = sum(order.esg_milestone_ids.mapped('percent'))

    @api.constrains('esg_milestone_ids')
    def _check_esg_milestones(self):
        for order in self:
            if order.esg_milestone_ids and abs(order.esg_milestone_total - 100.0) > 0.01:
                raise ValidationError(_(
                    'The payment schedule on %(order)s adds up to %(total)g%%; it must be 100%%.',
                    order=order.name or _('this quotation'), total=order.esg_milestone_total))


# ----------------------------------------------------------------------
# Sales targets
# ----------------------------------------------------------------------
class EsgSalesTarget(models.Model):
    _name = 'esg.sales.target'
    _description = 'Sales Target'
    _order = 'date_from desc, company_id, team_id, user_id'

    name = fields.Char(compute='_compute_name', store=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    team_id = fields.Many2one('crm.team', string='Sales Team', domain="['|', ('company_id', '=', False), ('company_id', '=', company_id)]")
    user_id = fields.Many2one('res.users', string='Salesperson')
    date_from = fields.Date(required=True)
    date_to = fields.Date(required=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    target_amount = fields.Monetary(string='Target', currency_field='currency_id', required=True)
    achieved_amount = fields.Monetary(compute='_compute_achieved', string='Won', currency_field='currency_id')
    pipeline_amount = fields.Monetary(compute='_compute_achieved', string='Open Quotations', currency_field='currency_id')
    achieved_percent = fields.Float(compute='_compute_achieved', string='Achieved %')
    order_count = fields.Integer(compute='_compute_achieved', string='Orders')

    @api.depends('company_id', 'team_id', 'user_id', 'date_from', 'date_to')
    def _compute_name(self):
        for rec in self:
            who = rec.user_id.name or rec.team_id.name or rec.company_id.name or ''
            rec.name = '%s · %s – %s' % (who, rec.date_from or '', rec.date_to or '')

    def _esg_order_domain(self):
        self.ensure_one()
        domain = [('company_id', '=', self.company_id.id),
                  ('date_order', '>=', fields.Datetime.to_datetime(self.date_from)),
                  ('date_order', '<', fields.Datetime.add(fields.Datetime.to_datetime(self.date_to), days=1))]
        if self.team_id:
            domain.append(('team_id', '=', self.team_id.id))
        if self.user_id:
            domain.append(('user_id', '=', self.user_id.id))
        return domain

    @api.depends('company_id', 'team_id', 'user_id', 'date_from', 'date_to', 'target_amount')
    def _compute_achieved(self):
        Order = self.env['sale.order'].sudo()
        for rec in self:
            if not (rec.date_from and rec.date_to and rec.company_id):
                rec.achieved_amount = rec.pipeline_amount = rec.achieved_percent = 0.0
                rec.order_count = 0
                continue
            domain = rec._esg_order_domain()
            won = Order.search(domain + [('state', '=', 'sale')])
            open_quotes = Order.search(domain + [('state', 'in', ('draft', 'sent'))])
            rec.achieved_amount = sum(won.mapped('amount_untaxed'))
            rec.pipeline_amount = sum(open_quotes.mapped('amount_untaxed'))
            rec.order_count = len(won)
            rec.achieved_percent = (rec.achieved_amount / rec.target_amount * 100.0) if rec.target_amount else 0.0

    @api.constrains('date_from', 'date_to')
    def _check_dates(self):
        for rec in self:
            if rec.date_to < rec.date_from:
                raise ValidationError(_('The target period ends before it starts.'))

    def action_open_orders(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Won orders'), 'res_model': 'sale.order',
                'view_mode': 'list,form', 'domain': self._esg_order_domain() + [('state', '=', 'sale')]}
