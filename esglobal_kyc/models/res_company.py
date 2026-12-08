# -*- coding: utf-8 -*-
from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    esg_kyc_primary_approver_id = fields.Many2one('res.users', string='KYC Approver')
    esg_kyc_primary_approver_group_id = fields.Many2one('res.groups', string='KYC Approver Team')
    esg_kyc_block_conversion = fields.Boolean(
        string='Block Convert to Opportunity', default=False,
        help="Gate 1 on the lead: convert only for verified customers. Off by "
             "default so a lead converts once its customer is identified and "
             "simply carries the Unverified flag; switch it on to hold "
             "conversion until KYC is approved or the unit head decides Gate 1.")
    esg_kyc_existing_client_exempt = fields.Boolean(
        string='Existing clients skip the Gate 1 KYC check', default=True,
        help="Matches the process flow's \"New client?\" branch: a customer who "
             "already has a confirmed order in this company goes straight to "
             "Qualified lead. It does NOT exempt them from KYC before a sales "
             "order is confirmed.")
    esg_gate1_decision_required = fields.Boolean(
        string='Require a Gate 1 decision before converting', default=False,
        help="The unit head records Approve, Approve - bypass KYC, or Reject with a "
             "reason, and that decision unlocks Convert to Opportunity. Off by "
             "default: switching it on starts refusing conversions that have no "
             "decision, so each company turns it on when its unit head is ready "
             "to work that way.")
    esg_kyc_reuse_group = fields.Boolean(string='Re-use KYC across group companies', default=True)
    esg_kyc_activity_due_days = fields.Integer(string='Approval activity due in days', default=1)
    # KYC gate (off by default: enabling is the explicit grandfathering act)
    esg_kyc_gate_enabled = fields.Boolean(
        string='Require KYC before confirming sales orders',
        help="When enabled, draft quotations may be prepared and sent for customer "
             "signature before KYC is complete, but they cannot be confirmed or "
             "linked to an operational job until valid KYC clearance exists for "
             "this company. A signed quotation awaiting clearance appears as KYC "
             "Pending in the backend. Existing customers are not auto-approved.")
    # Second-approval routing: UNDECIDED policy points are required
    # configuration with fail-closed behaviour (no invented rule, no bypass).
    esg_kyc_threshold_basis = fields.Selection([
        ('requested', 'Requested credit'),
        ('proposed', 'Proposed approved credit'),
    ], string='Second approval threshold basis',
        help="Which credit amount the authority threshold compares. "
             "REQUIRED when second approvals can apply; when unset, routing "
             "stops with an actionable message instead of assuming a rule.")
    esg_kyc_second_approval_mode = fields.Selection([
        ('over_limit', 'When the compared amount exceeds the authority limit'),
        ('never', 'Never require a second approval'),
    ], string='Second approval', default='over_limit', required=True)
    esg_kyc_authority_limit = fields.Monetary(
        string='Authority limit (above this amount a second approval is required)',
        help="Equal to the limit does NOT require a second approval; only "
             "amounts strictly above it do. 0 means any positive amount needs "
             "a second approval (fail-safe).")
    esg_kyc_second_approver_id = fields.Many2one('res.users', string='Second Approver')
    # Optional third level, above a higher limit than the second.
    esg_kyc_third_approval_mode = fields.Selection([
        ('never', 'No third approval'),
        ('over_limit', 'When the compared amount exceeds the third-level limit'),
    ], string='Third approval', default='never', required=True)
    esg_kyc_third_authority_limit = fields.Monetary(
        string='Third-level limit',
        help='Credit strictly above this amount also needs the third approver, '
             'after the first and (where it applies) the second.')
    esg_kyc_third_approver_id = fields.Many2one('res.users', string='Third Approver')
    esg_kyc_second_approver_group_id = fields.Many2one(
        'res.groups', string='Second Approver Group')
    # Validity policy for evidence without expiry (e.g. government/foreign
    # entities): required configuration, fail-closed when unset.
    esg_kyc_no_expiry_policy = fields.Selection([
        ('indefinite', 'Evidence without expiry stays valid indefinitely'),
        ('fixed_term', 'Valid for a fixed term from submission'),
    ], string='Validity policy for evidence without expiry')
    esg_kyc_fixed_term_months = fields.Integer(
        string='Fixed term (months)', default=12)
    esg_kyc_renewal_reminder_days = fields.Integer(
        string='Renewal reminder days before expiry', default=30,
        help="The scheduled job requests renewal this many days before the "
             "valid-until date (artifact default: 30).")
    esg_kyc_escalation_after_days = fields.Integer(
        string='Escalate approval after (days awaiting decision)',
        default=2, help="Escalation happens only when a recipient AND this delay are "
             "configured. No recipient is ever invented from a delay alone.")
    esg_kyc_escalation_user_id = fields.Many2one('res.users', string='Escalation Recipient')
    esg_kyc_escalation_group_id = fields.Many2one(
        'res.groups', string='Escalation Recipient Group')
    esg_kyc_intercompany_exempt = fields.Boolean(
        string='Exempt real intercompany customers from the KYC gate',
        help="Only partners that ARE a res.company partner (intercompany "
             "relationship) qualify. Lead/demo scenario flags never do.")
    esg_kyc_sync_credit_limit = fields.Boolean(
        string='Synchronize approved credit to the native credit limit',
        default=True,
        help="At final approval the approved amount is written to the native "
             "company-dependent credit limit of this company's customer "
             "(converted to the company currency at the decision date).")
    esg_kyc_block_self_approval = fields.Boolean(
        string='Block self-approval', default=True)
