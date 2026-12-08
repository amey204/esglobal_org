# -*- coding: utf-8 -*-
# Part of custom_crm_sales. See LICENSE file for full copyright and licensing details.
"""Gate 3 — advance payment.

The agreed flow releases a confirmed order to Operations only once three things
are true: the customer's acceptance document is on the order, the customer's KYC
is cleared, and — for the service lines that demand it — the advance has been
received. The first two were already enforced; this file adds the third.

Which service lines demand an advance is master data, not code: it is the
"Advance payment required" flag on the Service Type (Agency and Husbandry
against the PDA, Event Catering's booking advance, Scrap Sale on confirmation).
"""
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError


class SaleOrderAdvance(models.Model):
    _inherit = 'sale.order'

    esg_advance_required = fields.Boolean(
        string='Advance Required', compute='_compute_esg_advance_terms', store=True,
        help='Taken from the Service Type of the originating enquiry.',
    )
    esg_advance_percent = fields.Float(
        string='Advance %', compute='_compute_esg_advance_terms', store=True, digits=(5, 2),
    )
    esg_advance_due = fields.Monetary(
        string='Advance Due', compute='_compute_esg_advance_due', currency_field='currency_id',
    )
    esg_advance_received = fields.Boolean(
        string='Advance Received', readonly=True, copy=False, tracking=True,
    )
    esg_advance_received_on = fields.Datetime(readonly=True, copy=False, string='Advance Confirmed On')
    esg_advance_received_by_id = fields.Many2one(
        'res.users', readonly=True, copy=False, string='Advance Confirmed By')
    esg_advance_reference = fields.Char(
        string='Advance Reference', readonly=True, copy=False,
        help='Receipt, payment or bank reference recorded when the advance was confirmed.',
    )
    esg_advance_blocked = fields.Boolean(
        string='Awaiting Advance', compute='_compute_esg_advance_due',
        help='True while this order needs an advance that has not been confirmed yet.',
    )

    @api.depends('esg_service_type_id.esg_advance_required',
                 'esg_service_type_id.esg_advance_percent')
    def _compute_esg_advance_terms(self):
        for order in self:
            service_type = order.esg_service_type_id
            order.esg_advance_required = bool(service_type and service_type.esg_advance_required)
            order.esg_advance_percent = service_type.esg_advance_percent if service_type else 0.0

    esg_advance_invoice_ids = fields.Many2many(
        'account.move', string='Advance Invoices', compute='_compute_esg_advance_due',
        help='Standard down-payment invoices of this order.')
    esg_advance_paid = fields.Monetary(
        string='Advance Paid', compute='_compute_esg_advance_due', currency_field='currency_id',
        help='Paid on the down-payment invoices (standard Register Payment / bank reconciliation).')
    esg_advance_status = fields.Selection(
        [('none', 'Not required'), ('to_invoice', 'To invoice'), ('invoiced', 'Invoiced, unpaid'),
         ('paid', 'Paid')], string='Advance Status', compute='_compute_esg_advance_due')

    @api.depends('esg_advance_required', 'esg_advance_percent', 'esg_advance_received',
                 'amount_total', 'state', 'invoice_ids.state', 'invoice_ids.payment_state',
                 'invoice_ids.amount_residual')
    def _compute_esg_advance_due(self):
        for order in self:
            order.esg_advance_due = (
                order.amount_total * (order.esg_advance_percent or 0.0) / 100.0
                if order.esg_advance_required else 0.0
            )
            # The advance is the standard down-payment invoice; it counts as received once paid.
            moves = order.invoice_ids.filtered(
                lambda m: m.move_type == 'out_invoice' and m.state != 'cancel'
                and m.invoice_line_ids.filtered('is_downpayment'))
            order.esg_advance_invoice_ids = moves
            posted = moves.filtered(lambda m: m.state == 'posted')
            paid = sum(m.amount_total - m.amount_residual for m in posted)
            order.esg_advance_paid = paid
            settled = order.esg_advance_received or (
                order.esg_advance_due and paid >= order.esg_advance_due - 0.01)
            order.esg_advance_blocked = bool(order.esg_advance_required and not settled)
            if not order.esg_advance_required:
                order.esg_advance_status = 'none'
            elif settled:
                order.esg_advance_status = 'paid'
            elif posted or moves:
                order.esg_advance_status = 'invoiced'
            else:
                order.esg_advance_status = 'to_invoice'

    def action_confirm(self):
        result = super().action_confirm()
        for order in self.filtered(lambda o: o.state == 'sale' and o.esg_advance_required
                                   and o.esg_advance_percent and not o.esg_advance_invoice_ids
                                   and not o.esg_advance_received):
            order._esg_create_advance_invoice()
        return result

    def _esg_create_advance_invoice(self):
        """The booking advance as a standard down-payment invoice (draft), for Finance to post and collect."""
        self.ensure_one()
        try:
            with self.env.cr.savepoint():
                wizard = self.env['sale.advance.payment.inv'].with_context(
                    active_model='sale.order', active_ids=self.ids, active_id=self.id).create({
                        'advance_payment_method': 'percentage', 'amount': self.esg_advance_percent})
                wizard.create_invoices()
        except Exception as error:  # noqa: BLE001 - the order is confirmed; Finance can invoice by hand
            self.message_post(body=_('The advance invoice could not be created automatically (%s). Create it '
                                     'with Create Invoice > Down payment (percentage).', error))
            return False
        invoice = self.invoice_ids.filtered(lambda m: m.state == 'draft').sorted('id')[-1:]
        finance = self.env.ref('account.group_account_manager').sudo().user_ids.filtered(
            lambda u: self.company_id in u.company_ids and not u.share)[:1] or self.user_id
        if invoice:
            invoice.activity_schedule(
                'mail.mail_activity_data_todo', user_id=finance.id,
                summary=_('Post and collect the %s%% advance', int(self.esg_advance_percent)),
                note=_('Booking advance for %(order)s: %(amount)s. Production is not held for it, but it is '
                       'flagged as advance pending until paid.', order=self.name,
                       amount='%.2f %s' % (self.esg_advance_due, self.currency_id.name)))
            self.message_post(body=_('Advance invoice %s created (draft) for Finance.', invoice.name or _('draft')))
        return invoice

    def action_esg_confirm_advance(self):
        """Finance confirms the advance has landed.

        Deliberately a Finance action rather than an automatic read of the
        payment ledger: on these service lines the advance frequently arrives
        as a telegraphic transfer against a proforma or a PDA, days before the
        receipt is allocated to the order.
        """
        for order in self:
            order.check_access('write')
            if not order.env.user.has_group('account.group_account_invoice') \
                    and not order.env.user.has_group('sales_team.group_sale_manager'):
                raise AccessError(_(
                    'Only Finance or a Sales Manager can confirm that the advance '
                    'has been received.'))
            if not order.esg_advance_required:
                raise UserError(_('This order does not require an advance payment.'))
            if order.esg_advance_received:
                raise UserError(_('The advance on this order is already confirmed.'))
            if order.state not in ('sale', 'sent', 'draft'):
                raise UserError(_('Confirm the advance on a live quotation or order.'))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Confirm Advance Received'),
            'res_model': 'esg.advance.confirm',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_order_id': self[:1].id},
        }

    def _esg_check_job_ready(self):
        """Extend the operational-release checks with the advance."""
        super()._esg_check_job_ready()
        for order in self:
            if order.esg_advance_blocked:
                raise UserError(_(
                    'The advance of %(amount)s (%(percent)s%%) for this order has not '
                    'been confirmed by Finance. Operations cannot be released until the '
                    'advance is received.',
                    amount=order.currency_id.format(order.esg_advance_due)
                    if hasattr(order.currency_id, 'format') else order.esg_advance_due,
                    percent=order.esg_advance_percent,
                ))

    @api.depends('esg_advance_required', 'esg_advance_received')
    def _compute_job_release(self):
        super()._compute_job_release()
        for order in self:
            if order.esg_advance_required and not order.esg_advance_received:
                order.esg_operations_released = False


class EsgAdvanceConfirm(models.TransientModel):
    _name = 'esg.advance.confirm'
    _description = 'Confirm Advance Received'

    order_id = fields.Many2one('sale.order', required=True, readonly=True)
    currency_id = fields.Many2one(related='order_id.currency_id')
    amount_due = fields.Monetary(related='order_id.esg_advance_due', currency_field='currency_id')
    reference = fields.Char(
        string='Receipt / Payment Reference', required=True,
        help='The bank, receipt or payment reference evidencing the advance.')

    def action_confirm(self):
        self.ensure_one()
        order = self.order_id
        order.check_access('write')
        if order.esg_advance_received:
            raise UserError(_('The advance on this order is already confirmed.'))
        order.sudo().write({
            'esg_advance_received': True,
            'esg_advance_received_on': fields.Datetime.now(),
            'esg_advance_received_by_id': self.env.uid,
            'esg_advance_reference': self.reference,
        })
        order.message_post(
            body=_('Advance of %(amount)s confirmed as received by %(user)s (reference %(ref)s).',
                   amount=order.esg_advance_due, user=self.env.user.name, ref=self.reference),
            subtype_xmlid='mail.mt_note')
        return {'type': 'ir.actions.act_window_close'}
