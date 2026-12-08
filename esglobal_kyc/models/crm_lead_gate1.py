# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError


class CrmLeadGate1(models.Model):
    """Gate 1 ("Lead Qualification") board: a read-mostly stage computed from
    three already-existing signals — customer identification / KYC (this
    module), capacity (custom_crm_sales), and the approval decision
    (dynamic_approval_workflow, when installed). No new approval engine or
    KYC override is introduced here; this only visualizes and sequences
    actions that already exist on the lead.
    """

    _inherit = 'crm.lead'

    # --- The Gate 1 decision ------------------------------------------------
    # Until now Gate 1 recorded nothing: the board grouped leads by whether KYC
    # and capacity were ticked, both of which are already on the lead list, and
    # conversion was gated on KYC alone. The agreed flow has the unit head make
    # an explicit, reasoned decision, and that decision is what unlocks Convert
    # to Opportunity.
    esg_gate1_decision = fields.Selection(
        [('pending', 'Pending'), ('approve', 'Approve'),
         ('bypass', 'Approve - bypass KYC'), ('reject', 'Reject')],
        string='Gate 1 Decision', default='pending', required=True, copy=False,
        tracking=True,
    )
    esg_gate1_reason = fields.Text(
        string='Decision Reason', copy=False, tracking=True,
        help='Mandatory when the lead is rejected, and when KYC is bypassed.',
    )
    esg_gate1_decided_by_id = fields.Many2one(
        'res.users', string='Decided By', readonly=True, copy=False, tracking=True)
    esg_gate1_decided_on = fields.Datetime(
        string='Decided On', readonly=True, copy=False)
    # Drives the Convert button. The server already refused an undecided
    # conversion when the company requires a decision, but the button stayed
    # on screen, so clicking it straight away looked like the system quietly
    # waiving Gate 1. Hidden until the unit head approves or bypasses.
    esg_gate1_convert_locked = fields.Boolean(
        compute='_compute_esg_gate1_convert_locked')
    esg_gate1_blocked_reason = fields.Char(
        string='Gate 1 Blocker', compute='_compute_esg_gate1_blocked_reason',
        help='Why the decision cannot be confirmed yet.',
    )

    esg_gate1_stage = fields.Selection(
        [('to_verify', 'To Verify'), ('capacity_check', 'Capacity Check'),
         ('ready_to_approve', 'Ready to Approve'), ('approved', 'Approved'),
         ('rejected', 'Rejected')],
        string='Gate 1 Stage', compute='_compute_esg_gate1_stage', store=True,
    )

    @api.depends(lambda model: [
        'esg_kyc_verified', 'capacity_available', 'esg_gate1_decision',
        'esg_gate1_decided_on',
    ] + (['dyn_approval_state'] if 'dyn_approval_state' in model._fields else []))
    def _compute_esg_gate1_stage(self):
        """The stage reports the decision that was CONFIRMED, not the one selected.

        esg_gate1_decision is an editable field on the form: it holds what the
        reviewer has picked, which may be a choice the gate is still refusing
        (Approve on an unverified customer, say). Only action_esg_gate1_confirm
        stamps esg_gate1_decided_on, so that stamp is what the stage follows --
        otherwise a list or kanban grouped by Gate 1 Stage files a lead under
        Approved while its decision has never been accepted.
        """
        for lead in self:
            approval_state = lead.dyn_approval_state if 'dyn_approval_state' in lead._fields else False
            decision = lead.esg_gate1_decision if lead.esg_gate1_decided_on else 'pending'
            if decision == 'reject' or approval_state == 'rejected':
                lead.esg_gate1_stage = 'rejected'
            elif decision in ('approve', 'bypass') or approval_state == 'approved':
                lead.esg_gate1_stage = 'approved'
            elif not lead.esg_kyc_verified:
                lead.esg_gate1_stage = 'to_verify'
            elif not lead.capacity_available:
                lead.esg_gate1_stage = 'capacity_check'
            else:
                lead.esg_gate1_stage = 'ready_to_approve'

    @api.depends('esg_gate1_decision', 'esg_gate1_reason', 'esg_kyc_verified',
                 'capacity_available')
    def _compute_esg_gate1_blocked_reason(self):
        for lead in self:
            lead.esg_gate1_blocked_reason = lead._esg_gate1_blocker()

    def _esg_gate1_blocker(self):
        """Why this decision cannot be confirmed, or an empty string when it can."""
        self.ensure_one()
        decision = self.esg_gate1_decision
        if decision == 'pending':
            return _('Choose Approve, Approve - bypass KYC, or Reject.')
        if decision in ('reject', 'bypass') and not (self.esg_gate1_reason or '').strip():
            return _('Enter the reason for this decision.')
        if decision == 'approve' and not self.esg_kyc_verified:
            return _('The customer is not KYC verified. Verify the customer, or use '
                     'Approve - bypass KYC and record why.')
        if decision in ('approve', 'bypass') and not self.capacity_available:
            return _('Confirm that capacity is available first.')
        return ''

    def action_esg_gate1_confirm(self):
        """Record the unit head's decision. This is what unlocks conversion."""
        for lead in self:
            lead.check_access('write')
            if not self.env.user.has_group('sales_team.group_sale_manager'):
                raise AccessError(_(
                    'Only a Sales Manager / unit head can confirm the Gate 1 decision.'))
            blocker = lead._esg_gate1_blocker()
            if blocker:
                raise UserError(blocker)
            if lead.esg_gate1_decided_on:
                raise UserError(_('This lead already has a Gate 1 decision. Reopen it '
                                  'to decide again.'))
            lead.write({
                'esg_gate1_decided_by_id': self.env.uid,
                'esg_gate1_decided_on': fields.Datetime.now(),
            })
            label = dict(lead._fields['esg_gate1_decision'].selection)[lead.esg_gate1_decision]
            if lead.esg_gate1_decision == 'bypass':
                # The one decision that lets an unverified customer through. Logged
                # loudly and on purpose: it is an exception, not a shortcut.
                body = _('Gate 1: KYC BYPASSED by %(user)s. Reason: %(reason)s. The '
                         'customer is not KYC verified; this lead may be converted, but '
                         'KYC is still required before any sales order is confirmed.',
                         user=self.env.user.name, reason=lead.esg_gate1_reason)
            else:
                body = _('Gate 1: %(decision)s by %(user)s.%(reason)s',
                         decision=label, user=self.env.user.name,
                         reason=_(' Reason: %s', lead.esg_gate1_reason)
                         if lead.esg_gate1_reason else '')
            lead.message_post(body=body, subtype_xmlid='mail.mt_note')
        return True

    def _esg_gate1_decide_action(self, decision):
        """Open the Gate 1 decision dialog for this lead, pre-set.

        A row button rather than an editable column, because bypass and reject
        both require a reason and a dropdown in a list cannot insist on one.
        """
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Gate 1 Decision'),
            'res_model': 'esg.gate1.decide',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'active_model': 'crm.lead',
                'active_ids': self.ids,
                'esg_gate1_default_decision': decision,
            },
        }

    def action_esg_convert_with_gate1(self):
        """Convert to Opportunity on a lead still waiting at Gate 1.

        The decision and the conversion are one step for the person working the lead: the Gate 1
        dialog opens (bypass KYC pre-selected for a customer not yet verified), and recording the
        decision converts the lead and moves it to Enquiry with everything captured on it.
        """
        self.ensure_one()
        if not self.esg_gate1_convert_locked:
            return self.env['ir.actions.act_window']._for_xml_id('crm.action_crm_lead2opportunity_partner')
        action = self._esg_gate1_decide_action('approve' if self.esg_kyc_verified else 'bypass')
        action['name'] = _('Approve & Convert') if self.esg_kyc_verified else _('Bypass KYC & Convert')
        action['context']['esg_gate1_from_convert'] = True
        return action

    def action_esg_gate1_decide_bypass(self):
        return self._esg_gate1_decide_action('bypass')

    def action_esg_gate1_decide_reject(self):
        return self._esg_gate1_decide_action('reject')

    def action_esg_gate1_reopen(self):
        """Return a decided lead to Pending so it can be decided again."""
        for lead in self:
            lead.check_access('write')
            if not self.env.user.has_group('sales_team.group_sale_manager'):
                raise AccessError(_('Only a Sales Manager / unit head can reopen a '
                                    'Gate 1 decision.'))
            if lead.type == 'opportunity':
                raise UserError(_('This lead has already been converted; its Gate 1 '
                                  'decision is kept for the audit trail.'))
            lead.message_post(
                body=_('Gate 1 decision reopened by %s.', self.env.user.name),
                subtype_xmlid='mail.mt_note')
            lead.write({'esg_gate1_decision': 'pending', 'esg_gate1_decided_by_id': False,
                        'esg_gate1_decided_on': False})
        return True

    @api.depends('company_id.esg_gate1_decision_required',
                 'esg_gate1_decided_on', 'esg_gate1_decision')
    def _compute_esg_gate1_convert_locked(self):
        for lead in self:
            company = lead.company_id or self.env.company
            lead.esg_gate1_convert_locked = bool(
                company.esg_gate1_decision_required
                and (not lead.esg_gate1_decided_on
                     or lead.esg_gate1_decision == 'reject'))

    def _esg_gate1_assert_convertible(self):
        """Gate 1 must be decided before a lead becomes an opportunity."""
        for lead in self:
            company = lead.company_id or self.env.company
            if not company.esg_gate1_decision_required:
                continue
            if not lead.esg_gate1_decided_on:
                raise UserError(_(
                    'Gate 1 has not been decided for "%(lead)s". The unit head must '
                    'approve it before it can become an opportunity.', lead=lead.name))
            if lead.esg_gate1_decision == 'reject':
                raise UserError(_(
                    '"%(lead)s" was rejected at Gate 1 (%(reason)s) and cannot be '
                    'converted.', lead=lead.name, reason=lead.esg_gate1_reason or ''))

    def _esg_gate1_kyc_bypassed(self):
        """True when the unit head consciously waived KYC for this lead."""
        self.ensure_one()
        return bool(self.esg_gate1_decision == 'bypass' and self.esg_gate1_decided_on)

    def action_esg_confirm_capacity(self):
        """Record that the unit can actually deliver the work.

        Capacity is a fact about our own resources, not about the customer, and
        the process flow asks it BEFORE it asks whether the client is new and
        needs KYC. Requiring the stage to be 'capacity_check' meant requiring
        esg_kyc_verified first, which deadlocked the one path Gate 1 exists to
        offer: "Approve - bypass KYC" needs capacity confirmed, capacity needed
        verification, and verification is the very thing being bypassed. So a
        lead for an unverified customer could never be waived through.

        Capacity may now be confirmed while the Gate 1 decision is still open,
        whatever the KYC position. Once the decision is confirmed the lead has
        left Gate 1 and there is nothing left to confirm.
        """
        for lead in self:
            lead.check_access('write')
            if lead.esg_gate1_decided_on:
                raise UserError(_(
                    'Gate 1 has already been decided for "%(lead)s". Reopen the '
                    'decision before changing capacity.', lead=lead.name or ''))
            if lead.esg_gate1_stage not in ('to_verify', 'capacity_check'):
                raise UserError(_('Capacity cannot be confirmed at this stage.'))
        self.write({'capacity_available': True})
