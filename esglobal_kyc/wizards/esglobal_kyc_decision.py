# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError


class EsglobalKycDecision(models.TransientModel):
    """Approve/Reject wizard. All checks run server-side on the request."""
    _name = 'esglobal.kyc.decision'
    _description = 'KYC Decision'

    request_id = fields.Many2one(
        'esglobal.kyc.request', required=True, ondelete='cascade')
    decision = fields.Selection([
        ('approve', 'Approve'),
        ('reject', 'Reject'),
    ], required=True, default='approve')
    proposed_credit = fields.Monetary(
        currency_field='currency_id',
        help="Amount proposed for approval (first decision).")
    approved_credit = fields.Monetary(currency_field='currency_id')
    currency_id = fields.Many2one(related='request_id.currency_id')
    request_state = fields.Selection(related='request_id.state')
    reason = fields.Text(
        help="Mandatory for rejection. Stored on the decision audit.")

    rejection_reason = fields.Selection([
        ('expired', 'Trade licence copy expired'), ('missing', 'Document unreadable or missing'),
        ('signatory', 'Signatory not authorised'), ('credit', 'Credit history not acceptable'),
        ('other', 'Other (write in chatter)'),
    ], string='Rejection Reason')

    @api.model
    def default_get(self, names):
        values = super().default_get(names)
        request = self.env['esglobal.kyc.request'].browse(values.get('request_id'))
        if request:
            amount = request.proposed_credit if request.state == 'pending_second' else request.requested_credit
            values.update(proposed_credit=amount, approved_credit=amount)
        return values

    def action_confirm(self):
        self.ensure_one()
        if self.decision == 'reject':
            if not self.rejection_reason:
                raise UserError(_('Choose a rejection reason.'))
            if self.rejection_reason == 'other' and not (self.reason or '').strip():
                raise UserError(_('Explain the Other rejection reason.'))
            label = dict(self._fields['rejection_reason'].selection)[self.rejection_reason]
            self.request_id.action_reject(label + (': ' + self.reason if self.reason else ''))
        else:
            self.request_id.action_approve(
                proposed_credit=self.proposed_credit,
                approved_credit=self.proposed_credit if self.request_id.state == 'submitted' else self.approved_credit,
                reason=self.reason or None)
        return {'type': 'ir.actions.act_window_close'}
