# -*- coding: utf-8 -*-
from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    esg_kyc_company_ids = fields.Many2many(
        'res.company', string='Approvers per Company',
        default=lambda self: self.env.user.company_ids)

    esg_kyc_primary_approver_id = fields.Many2one(related='company_id.esg_kyc_primary_approver_id', readonly=False)
    esg_kyc_primary_approver_group_id = fields.Many2one(related='company_id.esg_kyc_primary_approver_group_id', readonly=False)
    esg_kyc_block_conversion = fields.Boolean(related='company_id.esg_kyc_block_conversion', readonly=False)
    esg_kyc_reuse_group = fields.Boolean(related='company_id.esg_kyc_reuse_group', readonly=False)
    esg_kyc_activity_due_days = fields.Integer(related='company_id.esg_kyc_activity_due_days', readonly=False)
    esg_kyc_gate_enabled = fields.Boolean(
        related='company_id.esg_kyc_gate_enabled', readonly=False)
    esg_kyc_threshold_basis = fields.Selection(
        related='company_id.esg_kyc_threshold_basis', readonly=False)
    esg_kyc_second_approval_mode = fields.Selection(
        related='company_id.esg_kyc_second_approval_mode', readonly=False)
    esg_kyc_authority_limit = fields.Monetary(
        related='company_id.esg_kyc_authority_limit', readonly=False)
    esg_kyc_second_approver_id = fields.Many2one(
        related='company_id.esg_kyc_second_approver_id', readonly=False)
    esg_kyc_second_approver_group_id = fields.Many2one(
        related='company_id.esg_kyc_second_approver_group_id', readonly=False)
    esg_kyc_no_expiry_policy = fields.Selection(
        related='company_id.esg_kyc_no_expiry_policy', readonly=False)
    esg_kyc_fixed_term_months = fields.Integer(
        related='company_id.esg_kyc_fixed_term_months', readonly=False)
    esg_kyc_renewal_reminder_days = fields.Integer(
        related='company_id.esg_kyc_renewal_reminder_days', readonly=False)
    esg_kyc_escalation_after_days = fields.Integer(
        related='company_id.esg_kyc_escalation_after_days', readonly=False)
    esg_kyc_escalation_user_id = fields.Many2one(
        related='company_id.esg_kyc_escalation_user_id', readonly=False)
    esg_kyc_escalation_group_id = fields.Many2one(
        related='company_id.esg_kyc_escalation_group_id', readonly=False)
    esg_kyc_intercompany_exempt = fields.Boolean(
        related='company_id.esg_kyc_intercompany_exempt', readonly=False)
    esg_kyc_sync_credit_limit = fields.Boolean(
        related='company_id.esg_kyc_sync_credit_limit', readonly=False)
    esg_kyc_block_self_approval = fields.Boolean(
        related='company_id.esg_kyc_block_self_approval', readonly=False)
    # Gate 1: the unit head's decision, and the existing-client branch of the
    # process flow. Both live on res.company; the Settings page edits them
    # through these mirrors, and crm_lead_gate1_decision_views.xml places them.
    esg_gate1_decision_required = fields.Boolean(
        related='company_id.esg_gate1_decision_required', readonly=False)
    esg_kyc_existing_client_exempt = fields.Boolean(
        related='company_id.esg_kyc_existing_client_exempt', readonly=False)
