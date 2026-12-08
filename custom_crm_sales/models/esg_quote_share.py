# -*- coding: utf-8 -*-
"""The customer's quotation link, and what the customer's answer does to the deal.

The link the client receives in the quotation email opens the portal page
where they accept and sign, decline, or ask for changes. The salesperson can
now copy the same link to send on WhatsApp or paste into their own email.

Each answer moves the opportunity: signing is handled by the stage
automation (Won, confirmation); a change request is a negotiation, so the
deal moves to Negotiation and its owner is asked to revise; a decline marks
the opportunity lost with the client's reason when the pipeline has no
"Client rejects" stage of its own.
"""
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.http import request


class EsgQuoteShareLink(models.TransientModel):
    _name = 'esg.quote.share.link'
    _description = 'Customer Quotation Link'

    order_id = fields.Many2one('sale.order', required=True, readonly=True)
    url = fields.Char(string='Customer link', readonly=True)
    approved = fields.Boolean(readonly=True)
    status_note = fields.Char(readonly=True)
    order_state = fields.Selection(related='order_id.state')

    def action_send_email(self):
        """Odoo's own quotation email, carrying the same link."""
        self.ensure_one()
        return self.order_id.with_context(esg_direct_send=True).action_quotation_send()

    def action_mark_sent(self):
        """Shared the link another way (WhatsApp, own email): record it as sent."""
        self.ensure_one()
        order = self.order_id
        order._esg_check_customer_revision_approval()
        if order.state == 'draft':
            order.write({'state': 'sent'})
        order.message_post(body=_('Quotation link shared with the client outside Odoo email.'),
                           subtype_xmlid='mail.mt_note')
        return {'type': 'ir.actions.act_window_close'}


class SaleOrderShareLink(models.Model):
    _inherit = 'sale.order'

    def _esg_customer_link(self):
        """The portal link with its access token, on the host the user is on."""
        self.ensure_one()
        self._portal_ensure_token()
        path = self.get_portal_url()
        base = ''
        try:
            if request and request.httprequest:
                base = request.httprequest.host_url.rstrip('/')
        except RuntimeError:
            base = ''
        return (base or self.get_base_url()) + path

    def action_esg_customer_link(self):
        self.ensure_one()
        self.check_access('read')
        if self.state not in ('draft', 'sent'):
            raise UserError(_('Only an open quotation has a customer link.'))
        approved = self._esg_portal_approval_ready()
        if not approved:
            note = _('Waiting for approval: until the quotation is approved the client '
                     'sees a "being prepared" page instead of the quotation.')
        elif self.state == 'draft':
            note = _('Approved. Send it by email to mark it sent, or share this link; '
                     'the client can accept and sign, decline, or request changes.')
        else:
            note = _('Sent. The client can accept and sign, decline, or request changes.')
        wizard = self.env['esg.quote.share.link'].create({
            'order_id': self.id, 'url': self._esg_customer_link(),
            'approved': approved, 'status_note': note,
        })
        return {
            'type': 'ir.actions.act_window',
            'name': _('Send %s', self.name),
            'res_model': 'esg.quote.share.link',
            'res_id': wizard.id,
            'view_mode': 'form',
            'target': 'new',
        }

    def write(self, vals):
        res = super().write(vals)
        if vals.get('signature') or vals.get('signed_on'):
            self.sudo()._esg_kyc_followups()
        if vals.get('signed_on') or vals.get('state') in ('sent', 'sale'):
            # The client has the revised quotation: the change request is answered.
            done = self.sudo().activity_ids.filtered(
                lambda a: (a.summary or '').startswith('Customer requested quotation changes'))
            if done:
                done.action_feedback(feedback=_('Revised quotation sent to the client.'))
        return res

    def _esg_kyc_followups(self):
        """Once the client accepts, line up KYC and the credit check.

        The quotation can be accepted before the customer is verified; the
        order cannot be confirmed until they are. So the moment of acceptance
        is when the salesperson needs to chase KYC and finance needs to look
        at credit -- raised here as activities instead of being remembered.
        """
        todo = self.env.ref('mail.mail_activity_data_todo', raise_if_not_found=False)
        for order in self.filtered('opportunity_id'):
            lead = order.opportunity_id
            partner = order.partner_id.commercial_partner_id
            if 'esg_kyc_flag' not in partner._fields:
                continue
            owner = lead.user_id or order.user_id or self.env.user
            approver = order.company_id.esg_kyc_primary_approver_id \
                if 'esg_kyc_primary_approver_id' in order.company_id._fields else False
            flag = partner.esg_kyc_flag
            credit = partner.with_company(order.company_id).esg_kyc_approved_credit or 0.0
            open_summaries = set(lead.activity_ids.mapped('summary'))

            def plan(summary, note, user):
                if summary in open_summaries:
                    return
                lead.activity_schedule(
                    activity_type_id=todo.id if todo else False, summary=summary, note=note,
                    user_id=user.id, date_deadline=fields.Date.context_today(lead))
                open_summaries.add(summary)

            if flag:
                status = dict(partner._fields['esg_kyc_flag'].selection).get(flag)
                plan(_('Complete KYC: %s', partner.name),
                     _('%(client)s accepted %(order)s. KYC status: %(status)s. Collect the '
                       'documents and submit KYC; the order cannot be confirmed until it '
                       'is approved.', client=partner.name, order=order.name, status=status),
                     owner)
                lead._esg_advance_stage('kyc')
            if flag or order.amount_total > credit:
                plan(_('Credit check: %s', partner.name),
                     _('%(order)s accepted for %(amount)s %(currency)s. Approved credit in this '
                       'company: %(credit)s. Decide the credit terms, or the advance needed, '
                       'before confirmation.', order=order.name,
                       amount='{:,.2f}'.format(order.amount_total),
                       currency=order.currency_id.name, credit='{:,.2f}'.format(credit)),
                     approver or owner)

    def action_quotation_send(self):
        # One Send: the dialog offers the email or the link to share another way.
        if (len(self) == 1 and not self.env.context.get('esg_direct_send')
                and self.state in ('draft', 'sent')):
            self._esg_check_customer_revision_approval()
            return self.action_esg_customer_link()
        return super().action_quotation_send()

    def _esg_create_customer_revision(self, reason, customer_partner):
        result = super()._esg_create_customer_revision(reason, customer_partner)
        for order in self:
            lead = order.sudo().opportunity_id
            if not lead:
                continue
            lead._esg_advance_stage('negotiation')
            lead.message_post(
                body=Markup('<p><strong>%s</strong></p><p>%s</p>') % (
                    _('The client asked for changes to %s.', order.name), reason or ''),
                subtype_xmlid='mail.mt_note')
        return result

    def _esg_mark_opportunity_lost_from_portal_decline(self):
        result = super()._esg_mark_opportunity_lost_from_portal_decline()
        for order in self.sudo():
            lead = order.opportunity_id
            if not lead or lead.type != 'opportunity' or not lead.active:
                continue
            has_reject_stage = lead.team_id and self.env['crm.stage'].search_count([
                ('name', '=', 'Client rejects'), ('team_ids', 'in', lead.team_id.id)])
            if has_reject_stage:
                continue
            Reason = self.env['crm.lost.reason']
            reason = Reason.search([('name', '=', 'Quotation declined by the client')], limit=1) \
                or Reason.create({'name': 'Quotation declined by the client'})
            lead.with_context(esg_freeze_bypass=True).action_set_lost(lost_reason_id=reason.id)
            lead.message_post(
                body=Markup('<p><strong>%s</strong></p>') % _(
                    'The client declined %s on the portal. The opportunity is marked lost.',
                    order.name),
                subtype_xmlid='mail.mt_note')
        return result


class CrmLeadWonLock(models.Model):
    _inherit = 'crm.lead'

    esg_won_phase = fields.Boolean(
        compute='_compute_esg_won_phase',
        help='The client has accepted: the deal is in Won or a stage after it. '
             'It can no longer be marked lost from the opportunity; cancel the '
             'order instead if the booking falls through.')

    @api.depends('stage_id.is_won', 'stage_id.esg_stage_event')
    def _compute_esg_won_phase(self):
        for lead in self:
            lead.esg_won_phase = bool(
                lead.stage_id.is_won
                or lead.stage_id.esg_stage_event in ('won', 'kyc', 'advance', 'order'))

    def action_set_lost(self, **additional_values):
        if not self.env.context.get('esg_freeze_bypass') and any(self.mapped('esg_won_phase')):
            raise UserError(_(
                'This deal is won: the client accepted the quotation. It cannot be '
                'marked lost. If the booking falls through, cancel the sales order.'))
        return super().action_set_lost(**additional_values)

