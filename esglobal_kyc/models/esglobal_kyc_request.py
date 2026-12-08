# -*- coding: utf-8 -*-
import logging
from datetime import timedelta
from markupsafe import Markup, escape

from odoo import api, fields, models, _
from odoo.exceptions import UserError, AccessError

_logger = logging.getLogger(__name__)

_KYC_FLOW_TOKEN = object()

LOCKED_STATES = ('submitted', 'pending_second', 'approved', 'expired')


class EsglobalKycRequest(models.Model):
    """KYC request: evidence, validity, credit approval routing and audit.

    Gate semantics (``cleared``): a request only clears the customer/credit
    gate when it is approved, every required approval step is decided, and its
    validity has not expired. A required second decision that is still pending
    therefore never releases the gate.
    """
    _name = 'esglobal.kyc.request'
    _description = 'KYC Request'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'submitted_date desc, id desc'

    can_decide = fields.Boolean(compute='_compute_can_decide', compute_sudo=False)

    @api.depends_context('uid', 'company')
    @api.depends('state', 'requester_id', 'step_ids.state', 'step_ids.role', 'evidence_version')
    def _compute_can_decide(self):
        for request in self:
            request.can_decide = False
            if request.state not in ('submitted', 'pending_second') or not self.env.user.has_group('esglobal_kyc.esg_kyc_approver'):
                continue
            step = request._next_pending_step()
            if not step:
                continue
            try:
                request._check_can_decide(step, check_validity=False)
            except (UserError, AccessError):
                continue
            request.can_decide = True

    name = fields.Char(compute='_compute_name', store=True, precompute=True)
    partner_id = fields.Many2one(
        'res.partner', string='Customer', required=True, ondelete='restrict', index=True)
    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company,
        index=True)
    origin_lead_id = fields.Many2one(
        'crm.lead', string='Origin Lead', ondelete='set null')
    requester_id = fields.Many2one(
        'res.users', default=lambda self: self.env.user, readonly=True)
    kyc_type_id = fields.Many2one(
        'esglobal.kyc.type', string='KYC Type', required=True, ondelete='restrict')
    state = fields.Selection([
        ('draft', 'Draft'),
        ('submitted', 'Waiting for Finance'),
        ('pending_second', 'Pending Second Approval'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
        ('expired', 'Expired'),
        ('cancelled', 'Cancelled'),
    ], default='draft', required=True, index=True, tracking=True)
    submitted_date = fields.Datetime(readonly=True)
    decision_date = fields.Datetime(readonly=True)
    last_digest_date = fields.Date(readonly=True)
    rejected_reason = fields.Text(readonly=True)
    currency_id = fields.Many2one(
        'res.currency', required=True,
        default=lambda self: self.env.company.currency_id)
    requested_credit = fields.Monetary(currency_field='currency_id')
    proposed_credit = fields.Monetary(
        currency_field='currency_id', readonly=True,
        help="Amount the first approver proposes to approve.")
    approved_credit = fields.Monetary(
        currency_field='currency_id', readonly=True,
        help="Final approved credit amount.")
    evidence_version = fields.Integer(default=1, readonly=True)
    step_ids = fields.One2many(
        'esglobal.kyc.approval.step', 'request_id', string='Approval Steps')
    document_ids = fields.One2many(
        'esglobal.kyc.document', 'request_id', string='Evidence')
    valid_until = fields.Date(
        compute='_compute_valid_until', store=True,
        help="KYC valid-until date. Derived from validity-defining evidence "
             "(e.g. trade licence expiry) or from the configured policy when "
             "the evidence carries no expiry.")
    validity_source = fields.Char(compute='_compute_valid_until', store=True)
    kyc_activity_ids = fields.One2many('mail.activity', 'esg_kyc_request_id',
        string='KYC Activities', readonly=True, copy=False)

    cleared = fields.Boolean(compute='_compute_cleared')
    pending_second = fields.Boolean(compute='_compute_cleared')
    is_intercompany = fields.Boolean(compute='_compute_intercompany')
    revision_of_id = fields.Many2one(
        'esglobal.kyc.request', string='Revision Of', ondelete='set null')
    company_currency_id = fields.Many2one(related='company_id.currency_id', string='Company Currency')

    # ------------------------------------------------------------------
    # Computes
    # ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('partner_id'):
                partner = self.env['res.partner'].browse(vals['partner_id'])
                partner.check_access('read')
                partner = partner._esg_kyc_request_partner()
                partner.check_access('read')
                vals['partner_id'] = partner.id
            if vals.get('origin_lead_id'):
                self.env['crm.lead'].browse(vals['origin_lead_id']).check_access('read')
            if vals.get('state', 'draft') != 'draft' or any(
                    vals.get(key) for key in ('approved_credit', 'proposed_credit', 'decision_date', 'submitted_date')):
                raise UserError(_('Create a draft request and use the KYC actions to approve it.'))
            vals['requester_id'] = self.env.uid
        return super().create(vals_list)

    @api.constrains('partner_id', 'company_id', 'origin_lead_id', 'kyc_type_id')
    def _check_customer_source(self):
        for request in self:
            request.partner_id.check_access('read')
            if request.kyc_type_id.company_id and request.kyc_type_id.company_id != request.company_id:
                raise UserError(_('This KYC type belongs to a different company.'))
            lead = request.origin_lead_id
            if lead:
                lead.check_access('read')
                if lead.company_id and lead.company_id != request.company_id:
                    raise UserError(_('The KYC request must use the originating lead company.'))
                if lead.partner_id and lead.partner_id.commercial_partner_id != request.partner_id.commercial_partner_id:
                    raise UserError(_('The originating lead belongs to a different customer.'))

    @api.constrains('requested_credit', 'proposed_credit', 'approved_credit')
    def _check_credit_nonnegative(self):
        for request in self:
            if min(request.requested_credit, request.proposed_credit, request.approved_credit) < 0:
                raise UserError(_('Credit amounts cannot be negative.'))

    def _reuse_group_evidence(self):
        self.ensure_one()
        if self.state != 'draft' or not self.company_id.esg_kyc_reuse_group:
            return False
        source = self.with_context(allowed_company_ids=self.env.user.company_ids.ids).search([
            ('partner_id', '=', self.partner_id.id), ('company_id', '!=', self.company_id.id),
            ('company_id', 'in', self.env.user.company_ids.ids), ('state', '=', 'approved'),
            ('kyc_type_id', '=', self.kyc_type_id.id),
        ]).filtered(lambda request: request.cleared)[:1]
        if not source:
            return False
        for document in source.document_ids.filtered(lambda d: not d.parent_document_id):
            parent = document.copy({
                'request_id': self.id, 'component_ids': [],
                'attachment_ids': [fields.Command.set([attachment.copy({'res_model': False, 'res_id': 0}).id for attachment in document.attachment_ids])],
                'review_state': 'pending',
            })
            for component in document.component_ids:
                component.copy({
                    'request_id': self.id, 'parent_document_id': parent.id,
                    'attachment_ids': [fields.Command.set([attachment.copy({'res_model': False, 'res_id': 0}).id for attachment in component.attachment_ids])],
                    'review_state': 'pending',
                })
        self.message_post(body=_('Valid group-company evidence reused; this company still requires its own credit approval.'), subtype_xmlid='mail.mt_note')
        return True

    def action_prepare_documents(self):
        self._check_can('submit')
        return self._prepare_document_checklist()

    def _prepare_document_checklist(self):
        for request in self:
            if request.state != 'draft':
                raise UserError(_('Only draft evidence can be prepared.'))
            for requirement in request.kyc_type_id.requirement_ids.sorted('sequence'):
                doc_type = requirement.document_type_id
                parent = request.document_ids.filtered(lambda d: d.document_type_id == doc_type and not d.parent_document_id)[:1]
                if not parent:
                    parent = self.env['esglobal.kyc.document'].create({
                        'request_id': request.id, 'document_type_id': doc_type.id,
                        'sequence': requirement.sequence,
                    })
                for offset, component in enumerate(doc_type.component_ids, 1):
                    if not parent.component_ids.filtered(lambda d: d.document_type_id == component):
                        self.env['esglobal.kyc.document'].create({
                            'request_id': request.id, 'document_type_id': component.id,
                            'parent_document_id': parent.id, 'sequence': requirement.sequence + offset,
                        })
        return True

    @api.depends('partner_id', 'kyc_type_id')
    def _compute_name(self):
        for req in self:
            req.name = "%s / %s" % (
                req.partner_id.display_name or _('New'),
                req.kyc_type_id.display_name or _('KYC'))

    @api.depends('document_ids.expiry_date', 'document_ids.defines_validity',
                 'partner_id.esg_kyc_licence_expiry', 'submitted_date', 'create_date',
                 'company_id.esg_kyc_no_expiry_policy', 'company_id.esg_kyc_fixed_term_months')
    def _compute_valid_until(self):
        for req in self:
            req.valid_until, req.validity_source = req._determine_validity()

    def _determine_validity(self):
        """Return (valid_until, source). Fail-closed: when evidence without
        expiry is met and no validity policy is configured, the source is
        'missing_policy' and every protected action refuses to continue
        (actionable message, never a silent 'valid forever' rule)."""
        self.ensure_one()
        expiries = []
        for doc in self.document_ids:
            if not doc.defines_validity:
                continue
            if doc.expiry_date:
                expiries.append(doc.expiry_date)
        if not expiries and self.partner_id.esg_kyc_licence_expiry:
            expiries.append(self.partner_id.esg_kyc_licence_expiry)
        if expiries:
            return min(expiries), 'evidence'
        policy = self.company_id.esg_kyc_no_expiry_policy
        if not policy:
            return False, 'missing_policy'
        if policy == 'indefinite':
            return False, 'policy_indefinite'
        months = self.company_id.esg_kyc_fixed_term_months or 12
        base = self.submitted_date or self.create_date or fields.Datetime.now()
        return fields.Date.add(fields.Date.to_date(base), months=months), 'policy_fixed_term'

    @api.depends('state', 'valid_until', 'step_ids.state', 'step_ids.required')
    def _compute_cleared(self):
        today = fields.Date.context_today(self)
        for req in self:
            pending = any(
                step.required and step.state == 'pending' for step in req.step_ids)
            req.pending_second = pending and req.state == 'pending_second'
            req.cleared = (
                req.state == 'approved'
                and not pending
                and (not req.valid_until or req.valid_until >= today))

    @api.depends('partner_id')
    def _compute_intercompany(self):
        Company = self.env['res.company'].sudo()
        for req in self:
            company_partner = req.partner_id.commercial_partner_id
            req.is_intercompany = bool(Company.search(
                [('partner_id', 'in', company_partner.ids)], limit=1))

    # ------------------------------------------------------------------
    # Server-side guards (UI attributes are never authorization)
    # ------------------------------------------------------------------

    @api.model
    def _esg_user_has_company(self, user, company):
        # A reviewer may belong to several companies while the current UI
        # context permits reading only one. Read the membership relation as
        # system, then compare ids; this does not grant access or a decision.
        return bool(company and company.id in user.sudo().company_ids.ids)

    def _check_can(self, action):
        user = self.env.user
        is_approver = user.has_group('esglobal_kyc.esg_kyc_approver')
        is_manager = user.has_group('esglobal_kyc.esg_kyc_manager')
        for req in self:
            if action == 'submit':
                if not (is_manager or is_approver
                        or user.has_group('esglobal_kyc.esg_kyc_user')):
                    raise UserError(_("You are not allowed to submit KYC requests."))
                if req.state != 'draft':
                    raise UserError(_(
                        "Only draft KYC requests can be submitted (%s).",
                        req.display_name))
            elif action in ('approve', 'reject'):
                if not (is_approver or is_manager):
                    raise UserError(_("Only KYC approvers can decide on KYC requests."))
            elif action in ('reopen', 'revise', 'cancel'):
                if not (is_manager or req.requester_id == user):
                    raise UserError(_(
                        "Only the requester or a KYC manager can %s a KYC request.",
                        action))
            if not req._esg_user_has_company(user, req.company_id):
                raise UserError(_(
                    "You are not allowed to act on KYC requests of company %s.",
                    req.company_id.display_name))

    def _check_no_direct_state_write(self, vals):
        if 'state' in vals and self.env.context.get('esg_kyc_flow') is not _KYC_FLOW_TOKEN:
            raise UserError(_(
                "The KYC status can only change through the KYC actions "
                "(Submit / Approve / Reject / Reopen / Expire), not by direct write."))

    # ------------------------------------------------------------------
    # Write protections / amount re-routing
    # ------------------------------------------------------------------

    def write(self, vals):
        self._check_no_direct_state_write(vals)
        if self.env.context.get('esg_kyc_flow') is not _KYC_FLOW_TOKEN:
            protected = {'requester_id', 'step_ids', 'proposed_credit', 'approved_credit', 'decision_date', 'submitted_date', 'evidence_version', 'rejected_reason', 'last_digest_date'}
            if protected & vals.keys():
                raise UserError(_('Decision and audit fields can only be changed through KYC actions.'))
            if {'partner_id', 'company_id', 'origin_lead_id', 'kyc_type_id', 'currency_id', 'document_ids'} & vals.keys() and any(r.state in LOCKED_STATES for r in self):
                raise UserError(_('Submitted KYC identity and evidence are locked. Create a revision for changes.'))
        amount_fields = {'requested_credit', 'proposed_credit', 'approved_credit'}
        if amount_fields & set(vals) and self.env.context.get('esg_kyc_flow') is not _KYC_FLOW_TOKEN:
            for req in self:
                if req.state in LOCKED_STATES:
                    raise UserError(_(
                        "Credit amounts of %(ref)s cannot be changed directly in "
                        "%(state)s state.\nUse 'Reopen' for corrections or "
                        "'Create Revision'; every amount change invalidates "
                        "existing approval routing.",
                        ref=req.display_name, state=req.state))
        res = super().write(vals)
        if amount_fields & set(vals) and self.env.context.get('esg_kyc_reroute'):
            for req in self:
                if req.state in ('submitted', 'pending_second'):
                    req._route_steps(reset_pending=True)
        return res

    # ------------------------------------------------------------------
    # Submission
    # ------------------------------------------------------------------

    def action_submit(self):
        for req in self:
            req._check_can('submit')
            req._check_evidence_complete()
            req._refresh_validity_or_fail()
            req._route_steps(reset_pending=False)
            reviewers = req._company_decision_users(req.company_id)
            if req.company_id.esg_kyc_block_self_approval:
                reviewers = reviewers - self.env.user
            if not reviewers:
                raise UserError(_('Choose a Finance reviewer other than the person submitting KYC.'))
            if req._second_required():
                reviewers = req._second_decision_users(req.company_id)
                if req.company_id.esg_kyc_block_self_approval:
                    reviewers = reviewers - self.env.user
                if not reviewers:
                    raise UserError(_('Choose a second reviewer other than the person submitting KYC.'))
            req.with_context(esg_kyc_flow=_KYC_FLOW_TOKEN).write({
                'state': 'submitted',
                'submitted_date': fields.Datetime.now(),
                'requester_id': self.env.uid,
                'rejected_reason': False,
            })
            req.message_post(
                body=_("KYC request submitted. Evidence version %s.",
                       req.evidence_version),
                subtype_xmlid='mail.mt_note')
            req.kyc_activity_ids.filtered(lambda activity: activity.activity_type_id == self.env.ref('esglobal_kyc.esg_kyc_activity_fix')).sudo().action_feedback(feedback=_('KYC resubmitted.'))
            req._schedule_decision_activity()
            # Log activity scheduling
            req._post_customer_lead(_('KYC submitted for Finance approval.'))
        return True

    def _check_evidence_complete(self):
        """Server-side checklist enforcement: an incomplete submission always
        fails here, regardless of UI state."""
        self.ensure_one()
        partner = self.partner_id
        missing = []
        for req_line in self.kyc_type_id.requirement_ids.sorted('sequence'):
            doc_type = req_line.document_type_id
            if doc_type.applicability == 'company' and not partner.is_company:
                continue
            if doc_type.applicability == 'individual' and partner.is_company:
                continue
            if not req_line.requirement_applies(partner):
                continue
            doc = self.document_ids.filtered(
                lambda d: d.document_type_id == doc_type and not d.parent_document_id)
            if not doc:
                missing.append(doc_type.name)
                continue
            if not doc_type.is_composite and not doc.attachment_ids:
                missing.append(_("%s (no file uploaded)", doc_type.name))
                continue
            if doc_type.has_expiry and doc.expiry_date and doc.expiry_date < fields.Date.context_today(self):
                missing.append(_('%s (expired)', doc_type.name))
            if doc_type.defines_validity and not doc.expiry_date and not partner.esg_kyc_licence_expiry:
                missing.append(_('%s (expiry date missing)', doc_type.name))
            if doc_type.is_composite:
                for comp in doc_type.component_ids:
                    comp_doc = doc.component_ids.filtered(
                        lambda d: d.document_type_id == comp)
                    if comp_doc and comp.defines_validity and not comp_doc.expiry_date and not partner.esg_kyc_licence_expiry:
                        missing.append(_('%s (expiry date missing)', comp.name))
                    if comp_doc and comp_doc.expiry_date and comp_doc.expiry_date < fields.Date.context_today(self):
                        missing.append(_('%s (expired)', comp.name))
                    if not comp_doc or not comp_doc.attachment_ids:
                        missing.append(_("%s › component: %s", doc_type.name, comp.name))
        if missing:
            raise UserError(_(
                "KYC submission is incomplete. Missing evidence for %s:\n- %s",
                self.kyc_type_id.display_name, "\n- ".join(missing)))
        if 'ubo_owner_ids' in partner._fields:
            partner.check_access('read')
            today = fields.Date.context_today(self)
            # Validate existence for this readable customer's UBOs only. Sales
            # need not acquire equity/accounting access to upload KYC evidence.
            owners = partner.sudo().ubo_owner_ids.filtered(lambda owner: not owner.end_date or owner.end_date >= today)
            for owner in owners:
                evidence = self.env['ir.attachment'].sudo().search_count([
                    ('res_model', '=', 'equity.ubo'), ('res_id', '=', owner.id), ('type', '=', 'binary'),
                ])
                if not evidence or owner.attachment_expiration_date and owner.attachment_expiration_date < today:
                    raise UserError(_('Review the UBO tab: a current owner has no valid supporting identity document.'))

    def _refresh_validity_or_fail(self):
        self.ensure_one()
        self._compute_valid_until()
        if self.validity_source == 'missing_policy':
            raise UserError(_(
                "No validity policy is configured for company %(company)s and "
                "this KYC type can carry evidence without expiry date.\n"
                "In Settings â†’ CRM â†’ Esglobal KYC, set 'Validity policy for "
                "evidence without expiry' to 'Valid indefinitely' or "
                "'Fixed term from submission' — or capture the expiry date on "
                "the evidence. The system will not decide this policy for you.",
                company=self.company_id.display_name))
        today = fields.Date.context_today(self)
        if self.valid_until and self.valid_until < today:
            raise UserError(_(
                "The KYC evidence for %(partner)s expired on %(date)s. "
                "Renew the evidence before submitting/approving.",
                partner=self.partner_id.display_name, date=self.valid_until))
        return True

    # ------------------------------------------------------------------
    # Approval routing (threshold basis = required configuration)
    # ------------------------------------------------------------------

    def _compared_amount(self, basis):
        self.ensure_one()
        if basis == 'requested':
            return self.requested_credit
        return self.proposed_credit if self.state != 'draft' else self.requested_credit

    def _second_required(self):
        self.ensure_one()
        company = self.company_id
        if company.esg_kyc_second_approval_mode == 'never':
            return False
        basis = company.esg_kyc_threshold_basis
        if not basis:
            raise UserError(_(
                "The KYC second-approval threshold basis is not configured for "
                "%(company)s.\nIn Settings â†’ CRM â†’ Esglobal KYC, choose whether "
                "the authority threshold compares 'Requested credit' or "
                "'Proposed approved credit'. Until then the request cannot be "
                "routed (no rule is assumed, no gate is bypassed).",
                company=company.display_name))
        amount = self.currency_id._convert(self._compared_amount(basis), company.currency_id, company, fields.Date.context_today(self))
        return amount > company.esg_kyc_authority_limit

    def _third_required(self):
        self.ensure_one()
        company = self.company_id
        if company.esg_kyc_third_approval_mode != 'over_limit':
            return False
        basis = company.esg_kyc_threshold_basis or 'requested'
        amount = self.currency_id._convert(self._compared_amount(basis), company.currency_id,
                                           company, fields.Date.context_today(self))
        return amount > company.esg_kyc_third_authority_limit

    def _third_decision_users(self, company):
        users = company.esg_kyc_third_approver_id.filtered(lambda user: user.active and not user.share
            and self._esg_user_has_company(user, company)
            and user.has_group('esglobal_kyc.esg_kyc_approver'))
        if not users:
            raise UserError(_('A third KYC approval is required but no active third approver with '
                              'company access and KYC Approver permission is set for %s.',
                              company.display_name))
        return users

    def _schedule_next_step_activity(self):
        for req in self:
            step = req._next_pending_step()
            if step.role == 'third':
                req._schedule_activity_once('esglobal_kyc.esg_kyc_activity_decision',
                    req._third_decision_users(req.company_id), _('Third KYC approval required'))
            elif step.role == 'second':
                req._schedule_second_activity()

    def _route_steps(self, reset_pending=False):
        """Create/validate approval steps. A second step that already exists
        stays required until it is decided: lowering amounts never releases a
        pending second decision."""
        Step = self.env['esglobal.kyc.approval.step'].sudo()
        for req in self:
            company = req.company_id
            basis = company.esg_kyc_threshold_basis or 'requested'
            steps = req.step_ids.filtered(lambda s: s.state != 'cancelled')
            first = steps.filtered(lambda s: s.role == 'first')
            second = steps.filtered(lambda s: s.role == 'second')
            third = steps.filtered(lambda s: s.role == 'third')
            third_needed = bool(third) or req._third_required()
            if third_needed:
                req._third_decision_users(company)
            second_needed = bool(second) or req._second_required()
            if second_needed:
                req._second_decision_users(company)
            if second_needed and not company.esg_kyc_second_approver_id and \
                    not company.esg_kyc_second_approver_group_id:
                raise UserError(_(
                    "A second approval is required for %(ref)s but no second "
                    "approver is configured for %(company)s.\nConfigure "
                    "'Second approver' (user or group) in Settings â†’ CRM â†’ "
                    "Esglobal KYC. Requests are never approved automatically.",
                    ref=req.display_name, company=company.display_name))
            vals_common = {
                'basis': basis,
                'basis_amount': req._compared_amount(basis),
                'limit_snapshot': company.esg_kyc_authority_limit,
                'evidence_version': req.evidence_version,
                'currency_id': req.currency_id.id,
            }
            if reset_pending:
                pending = (first | second | third).filtered(lambda s: s.state == 'pending')
                if pending:
                    pending.sudo().write({'state': 'cancelled',
                                   'decision_reason': _('Re-routed after amount change')})
                    first = first - pending
                    second = second - pending
                    third = third - pending
            if not first:
                Step.create(dict(vals_common, request_id=req.id,
                                 sequence=10, role='first'))
            if second_needed and not second:
                Step.create(dict(vals_common, request_id=req.id,
                                 sequence=20, role='second'))
            if third_needed and not third:
                Step.create(dict(vals_common, request_id=req.id, sequence=30, role='third',
                                 limit_snapshot=company.esg_kyc_third_authority_limit))
        return True

    # ------------------------------------------------------------------
    # Decisions
    # ------------------------------------------------------------------

    def _lock_step(self, step):
        """Row lock so duplicate/concurrent approvals cannot double-decide."""
        self.env.cr.execute(
            "SELECT id FROM esglobal_kyc_approval_step WHERE id = %s FOR UPDATE",
            [step.id])
        step.invalidate_recordset(['state'])
        self.invalidate_recordset(['state'])
        if self.state not in ('submitted', 'pending_second') or step.state != 'pending':
            raise UserError(_('This KYC approval has already been decided.'))

    def _next_pending_step(self):
        self.ensure_one()
        return self.step_ids.filtered(
            lambda s: s.required and s.state == 'pending').sorted('sequence')[:1]

    def _check_can_decide(self, step, check_validity=True):
        self.ensure_one()
        latest = self.partner_id._esg_kyc_company_requests(self.company_id).sorted('id')[-1:]
        if latest != self:
            raise UserError(_('A newer KYC request exists for this customer and company. Review the latest request; an older request cannot change current KYC or credit approval.'))
        user = self.env.user
        company = self.company_id
        if step.role == 'third':
            allowed = user in self._third_decision_users(company) or user.has_group('esglobal_kyc.esg_kyc_manager')
            if not allowed:
                raise UserError(_(
                    "Only the configured third approver of %(company)s can take "
                    "the third decision.", company=company.display_name))
        elif step.role == 'second':
            allowed = user in self._second_decision_users(company) or user.has_group('esglobal_kyc.esg_kyc_manager')
            if not allowed:
                raise UserError(_(
                    "Only the configured second approver of %(company)s can take "
                    "the second decision.", company=company.display_name))
        elif user not in self._company_decision_users(company):
            raise UserError(_('Only the configured Finance approver can decide this request.'))
        if not self._esg_user_has_company(user, company):
            raise UserError(_(
                "You are not allowed to act on KYC requests of company %s.",
                company.display_name))
        if company.esg_kyc_block_self_approval and self.requester_id == user:
            raise UserError(_(
                "Self-approval is blocked: %(user)s submitted this KYC request.",
                user=user.display_name))
        if step.evidence_version and step.evidence_version != self.evidence_version:
            raise UserError(_(
                "The evidence changed after this step was routed "
                "(version %(routed)s â†’ %(current)s). The request must be "
                "re-submitted so approval covers the current evidence.",
                routed=step.evidence_version, current=self.evidence_version))
        if check_validity:
            self._refresh_validity_or_fail()

    def action_approve(self, proposed_credit=None, approved_credit=None, reason=None):
        for req in self:
            step = req._next_pending_step()
            if not step:
                raise UserError(_(
                    "No pending approval step on %s.", req.display_name))
            req._lock_step(step)
            req._check_can_decide(step)
            company = req.company_id
            if step.role == 'first':
                amount = proposed_credit if proposed_credit is not None \
                    else req.proposed_credit or req.requested_credit
                req.with_context(esg_kyc_flow=_KYC_FLOW_TOKEN).write({'proposed_credit': amount})
                if approved_credit is not None and approved_credit != amount:
                    raise UserError(_('The final credit must equal the Finance proposal used for approval routing.'))
                step.sudo().write({
                    'state': 'approved',
                    'approver_user_id': self.env.uid,
                    'decision_date': fields.Datetime.now(),
                    'decision_reason': reason or False,
                    'basis_amount': req._compared_amount(
                        company.esg_kyc_threshold_basis or 'requested'),
                    'limit_snapshot': company.esg_kyc_authority_limit,
                    'evidence_version': req.evidence_version,
                })
                req.message_post(
                    body=_("First approval by %s. Proposed approved credit: %s. "
                           "Evidence version %s.",
                           self.env.user.display_name, amount, req.evidence_version),
                    subtype_xmlid='mail.mt_note')
                req._route_steps(reset_pending=True)
                still_pending = req.step_ids.filtered(
                    lambda s: s.required and s.state == 'pending')
                if still_pending:
                    req.with_context(esg_kyc_flow=_KYC_FLOW_TOKEN).write({'state': 'pending_second'})
                    req._complete_decision_activities(_('Finance approved; waiting for the next approval.'))
                    req._schedule_next_step_activity()
                else:
                    req._finalize(approved_credit)
            else:
                if approved_credit is not None and approved_credit != req.proposed_credit:
                    raise UserError(_(
                        "The second approval decides on the proposed amount "
                        "(%(proposed)s). Amount changes must go through "
                        "re-routing (Reopen/Revise).",
                        proposed=req.proposed_credit))
                step.sudo().write({
                    'state': 'approved',
                    'approver_user_id': self.env.uid,
                    'decision_date': fields.Datetime.now(),
                    'decision_reason': reason or False,
                })
                req.message_post(
                    body=_("%(level)s approval by %(user)s. Evidence version %(version)s.",
                           level=_('Third') if step.role == 'third' else _('Second'),
                           user=self.env.user.display_name, version=req.evidence_version),
                    subtype_xmlid='mail.mt_note')
                if req._next_pending_step():
                    req._complete_decision_activities(_('Approved; waiting for the next approval.'))
                    req._schedule_next_step_activity()
                else:
                    req._finalize(approved_credit)
        return True

    def action_reject(self, reason):
        if not reason or not reason.strip():
            raise UserError(_("A rejection reason is mandatory."))
        for req in self:
            step = req._next_pending_step()
            if not step:
                raise UserError(_(
                    "No pending approval step on %s.", req.display_name))
            req._lock_step(step)
            req._check_can_decide(step, check_validity=False)
            step.sudo().write({
                'state': 'rejected',
                'approver_user_id': self.env.uid,
                'decision_date': fields.Datetime.now(),
                'decision_reason': reason,
            })
            req.with_context(esg_kyc_flow=_KYC_FLOW_TOKEN).write({
                'state': 'rejected',
                'rejected_reason': reason,
                'decision_date': fields.Datetime.now(),
            })
            req.message_post(
                body=_("Rejected by %s. Reason: %s",
                       self.env.user.display_name, reason),
                subtype_xmlid='mail.mt_note')
            req._complete_decision_activities(_('Rejected'))
            req._post_customer_lead(_('KYC rejected. Reason: %s', reason))
            lead = req._origin_lead_for_audit()
            target = lead or req.partner_id
            user = lead.user_id or req.requester_id
            target.sudo().with_context(esg_kyc_flow=_KYC_FLOW_TOKEN).activity_schedule('esglobal_kyc.esg_kyc_activity_fix', user_id=user.id, summary=_('Fix KYC'), note=reason, esg_kyc_request_id=req.id)
        return True

    def _finalize(self, approved_credit=None):
        self.ensure_one()
        if any(step.required and step.state == 'pending' for step in self.step_ids):
            raise UserError(_(
                "A required approval decision is still pending on %s. "
                "The customer/credit gate is not released until every required "
                "decision is taken.", self.display_name))
        amount = approved_credit if approved_credit is not None else \
            self.proposed_credit
        self.with_context(esg_kyc_flow=_KYC_FLOW_TOKEN).write({
            'state': 'approved',
            'decision_date': fields.Datetime.now(),
            'approved_credit': amount,
        })
        self._compute_valid_until()
        self.message_post(
            body=_("Approved. Final approved credit %(amount)s %(currency)s. "
                   "Valid until %(valid)s (source: %(source)s).",
                   amount=amount, currency=self.currency_id.name,
                   valid=self.valid_until or _('no expiry'),
                   source=self.validity_source),
            subtype_xmlid='mail.mt_note')
        self._sync_native_credit_limit(amount)
        self._complete_decision_activities(_('Approved'))
        self.partner_id._esg_kyc_release_activation(self.company_id)
        self._post_customer_lead(_('KYC approved. Credit limit: %s %s.', amount, self.currency_id.name))

    def _post_customer_lead(self, body, notify_skip_followers=False):
        self.ensure_one()
        self.partner_id.check_access('read')
        # Contact generic approval can intentionally remove write access while
        # KYC is being reviewed. Only this authorized workflow note is elevated.
        message = self.partner_id.sudo().message_post(body=body, subtype_xmlid='mail.mt_note', author_id=self.env.user.partner_id.id, notify_skip_followers=notify_skip_followers)
        lead = self._origin_lead_for_audit()
        if lead:
            # Source was validated when linked. Finance need not acquire CRM
            # access just to append this authorized KYC workflow note.
            lead.message_post(body=body, subtype_xmlid='mail.mt_note', author_id=self.env.user.partner_id.id, notify_skip_followers=notify_skip_followers)

        return message

    def _notify_review_inbox(self, message, users):
        # Native inbox-only API: no emails, preference changes or mail retries.
        self.ensure_one()
        users = users.filtered(lambda user: user.active and not user.share
            and self._esg_user_has_company(user, self.company_id))
        if users:
            self.partner_id.sudo()._notify_thread_by_inbox(message, [
                {'id': user.partner_id.id, 'uid': user.id, 'notif': 'inbox'} for user in users])

    def _origin_lead_for_audit(self):
        self.ensure_one()
        lead = self.origin_lead_id.sudo()
        if lead and (not lead.company_id or lead.company_id == self.company_id) and lead.partner_id.commercial_partner_id == self.partner_id:
            return lead
        return self.env['crm.lead']


    def _complete_decision_activities(self, feedback):
        types = self.env.ref('esglobal_kyc.esg_kyc_activity_decision') | self.env.ref('esglobal_kyc.esg_kyc_activity_escalation')
        activities = self.activity_ids | self.kyc_activity_ids
        activities.filtered(lambda activity: activity.activity_type_id in types).sudo().action_feedback(feedback=feedback)

    # ------------------------------------------------------------------
    # Narrow authorized service: native credit limit synchronization
    # ------------------------------------------------------------------

    def _sync_native_credit_limit(self, amount):
        """Single write path to ``res.partner.credit_limit``.

        * only called from the final KYC approval;
        * writes the limit for THIS request's company only (the field is
          company_dependent, evaluated with ``with_company``);
        * converts the request currency to the company currency at the
          decision date (explicit, documented conversion);
        * uses the approval engine's documented bypass context so a KYC
          decision never re-triggers unrelated generic contact approval;
        * never touches ``active`` or any approval status field.

        Zero semantics follow native Odoo (account module): a 0.0 limit means
        "no credit limit check activated". This module does not add
        credit-exposure blocking — it only synchronizes the approved limit.
        """
        self.ensure_one()
        if not self.company_id.esg_kyc_sync_credit_limit:
            return
        company = self.company_id
        target = self.partner_id.commercial_partner_id
        company_currency = company.currency_id
        amount_company = self.currency_id._convert(
            amount, company_currency, company,
            self.decision_date or fields.Date.context_today(self))
        target.sudo().with_context(
            skip_dyn_approval_check=True, esg_kyc_flow=_KYC_FLOW_TOKEN,
        ).with_company(company).write({'credit_limit': amount_company})
        self.message_post(
            body=_("Credit limit for %(company)s synchronized to %(amount)s %(currency)s.",
                   company=company.display_name, amount=amount_company,
                   currency=company_currency.name),
            subtype_xmlid='mail.mt_note')

    # ------------------------------------------------------------------
    # Correction / revision / cancellation
    # ------------------------------------------------------------------

    def action_reopen(self):
        for req in self:
            req._check_can('reopen')
            if req.state not in ('rejected', 'expired', 'cancelled'):
                raise UserError(_(
                    "Only rejected, expired or cancelled requests can be reopened."))
            req.with_context(esg_kyc_flow=_KYC_FLOW_TOKEN).write({
                'state': 'draft',
                'evidence_version': req.evidence_version + 1,
            })
            req.step_ids.filtered(lambda s: s.state == 'pending').sudo().write(
                {'state': 'cancelled'})
            req.step_ids.filtered(lambda s: s.state != 'cancelled').sudo().write({'state': 'cancelled'})
            req.message_post(
                body=_("Reopened for correction. New evidence version %s. "
                       "Previous approval routing is void.", req.evidence_version),
                subtype_xmlid='mail.mt_note')
            req._close_kyc_activities(_('Reopened for correction.'))
        return True

    def action_create_revision(self):
        """Create a draft revision and invalidate the current clearance:
        evidence changes must never leave a valid approval in place."""
        for req in self:
            req._check_can('revise')
            revision = self.create({
                'partner_id': req.partner_id.id,
                'company_id': req.company_id.id,
                'origin_lead_id': req.origin_lead_id.id,
                'kyc_type_id': req.kyc_type_id.id,
                'currency_id': req.currency_id.id,
                'requested_credit': req.requested_credit,
                'revision_of_id': req.id,
            })
            for doc in req.document_ids.filtered(lambda d: not d.parent_document_id):
                new_doc = self.env['esglobal.kyc.document'].create({
                    'request_id': revision.id,
                    'document_type_id': doc.document_type_id.id,
                    'issuer': doc.issuer,
                    'reference': doc.reference,
                    'expiry_date': doc.expiry_date,
                    'attachment_ids': [fields.Command.set([att.copy({'res_model': False, 'res_id': 0}).id for att in doc.attachment_ids])],
                })
                for comp in doc.component_ids:
                    self.env['esglobal.kyc.document'].create({
                        'request_id': revision.id,
                        'document_type_id': comp.document_type_id.id,
                        'parent_document_id': new_doc.id,
                        'issuer': comp.issuer,
                        'reference': comp.reference,
                        'expiry_date': comp.expiry_date,
                        'attachment_ids': [fields.Command.set([att.copy({'res_model': False, 'res_id': 0}).id for att in comp.attachment_ids])],
                    })
            req._close_kyc_activities(_('Request cancelled or superseded.'))
            req.with_context(esg_kyc_flow=_KYC_FLOW_TOKEN).write({'state': 'cancelled'})
            req.message_post(
                body=_("Superseded by revision %(rev)s — clearance invalidated.",
                       rev=revision.display_name),
                subtype_xmlid='mail.mt_note')
        return True

    def action_cancel(self):
        for req in self:
            req._check_can('cancel')
            req._close_kyc_activities(_('Request cancelled or superseded.'))
            req.with_context(esg_kyc_flow=_KYC_FLOW_TOKEN).write({'state': 'cancelled'})
            req.step_ids.filtered(lambda s: s.state == 'pending').sudo().write(
                {'state': 'cancelled'})
            req.message_post(body=_("Cancelled."), subtype_xmlid='mail.mt_note')
        return True

    # ------------------------------------------------------------------
    # Activities (idempotent, never auto-approving)
    # ------------------------------------------------------------------

    def _migrate_review_activities_to_contact(self):
        """Move old tasks without resending notifications or changing decisions."""
        types = self.env.ref('esglobal_kyc.esg_kyc_activity_decision') | self.env.ref('esglobal_kyc.esg_kyc_activity_escalation')
        moved = archived = 0
        for req in self:
            legacy = self.env['mail.activity'].sudo().search([
                ('res_model', '=', self._name), ('res_id', '=', req.id),
                ('activity_type_id', 'in', types.ids)])
            for activity in legacy:
                duplicate = req.kyc_activity_ids.filtered(lambda current:
                    current != activity and current.activity_type_id == activity.activity_type_id
                    and current.user_id == activity.user_id)
                if req.state not in ('submitted', 'pending_second') or duplicate:
                    activity.sudo().with_context(mail_activity_quick_update=True).action_archive()
                    req.message_post(body=_('An obsolete or duplicate KYC review activity was archived.'),
                        subtype_xmlid='mail.mt_note', notify_skip_followers=True)
                    archived += 1
                    continue
                url = '%s/odoo/esglobal.kyc.request/%s' % (req.get_base_url().rstrip('/'), req.id)
                note = Markup('<p>%s — %s</p><p><a href="%s">%s</a></p><p>%s</p>') % (
                    req.name, req.company_id.display_name, url, _('Open KYC request'),
                    _('Use Approve KYC or Reject KYC to decide. Completing the activity alone does not approve KYC.'))
                activity.sudo().with_context(esg_kyc_flow=_KYC_FLOW_TOKEN, mail_activity_quick_update=True).write({
                    'res_model_id': self.env['ir.model']._get_id('res.partner'),
                    'res_id': req.partner_id.id, 'esg_kyc_request_id': req.id, 'note': note})
                body = Markup('<p>%s — %s · %s · %s</p><p><a href="%s">%s</a></p>') % (activity.summary or _('KYC review required'), req.company_id.display_name, activity.user_id.name, activity.date_deadline, url, _('Open KYC request'))
                message = req._post_customer_lead(body, notify_skip_followers=True)
                req._notify_review_inbox(message, activity.user_id.filtered(lambda user: user.notification_type != 'inbox'))
                moved += 1
        return {'moved_to_contact': moved, 'obsolete_or_duplicate_archived': archived}

    def _close_kyc_activities(self, feedback):
        types = self.env['mail.activity.type'].browse([
            self.env.ref('esglobal_kyc.' + name).id for name in (
                'esg_kyc_activity_decision', 'esg_kyc_activity_escalation',
                'esg_kyc_activity_renewal', 'esg_kyc_activity_fix')])
        for request in self:
            activities = request.activity_ids | request.kyc_activity_ids
            activities.filtered(lambda activity: activity.activity_type_id in types).sudo().action_feedback(feedback=feedback)

    def _schedule_activity_once(self, act_type_xmlid, users, summary):
        """One native task per user/request/type; review tasks live on Contact."""
        activity_type = self.env.ref(act_type_xmlid)
        review_type = act_type_xmlid in (
            'esglobal_kyc.esg_kyc_activity_decision', 'esglobal_kyc.esg_kyc_activity_escalation')
        for req in self:
            users = users.filtered(lambda user: user.active and not user.share
                and req._esg_user_has_company(user, req.company_id))
            if req.company_id.esg_kyc_block_self_approval and act_type_xmlid == 'esglobal_kyc.esg_kyc_activity_decision':
                users = users - req.requester_id
                if not users:
                    raise UserError(_('No eligible reviewer remains after excluding the KYC submitter.'))
            due = fields.Date.context_today(req) + timedelta(days=req.company_id.esg_kyc_activity_due_days)
            target = req.partner_id if review_type else req
            target.check_access('read')
            request_url = '%s/odoo/esglobal.kyc.request/%s' % (req.get_base_url().rstrip('/'), req.id)
            note = Markup('<p>%s — %s</p><p><a href="%s">%s</a></p><p>%s</p>') % (
                req.name, req.company_id.display_name, request_url, _('Open KYC request'),
                _('Review the evidence and use Approve KYC or Reject KYC. Completing this activity alone does not approve the customer or credit.'))
            created = self.env['res.users']
            for user in users:
                existing = self.env['mail.activity'].sudo().search_count([
                    ('esg_kyc_request_id', '=', req.id),
                    ('activity_type_id', '=', activity_type.id), ('user_id', '=', user.id)])
                legacy = req.activity_ids.filtered(lambda activity: activity.activity_type_id == activity_type and activity.user_id == user)
                if existing or legacy:
                    continue
                target.sudo().with_context(esg_kyc_flow=_KYC_FLOW_TOKEN).activity_schedule(
                    act_type_xmlid, summary=summary, user_id=user.id,
                    date_deadline=due, note=note, esg_kyc_request_id=req.id)
                created |= user
            if created and review_type:
                body = Markup('<p>%s</p><p>%s: %s · %s: %s · %s: %s</p><p><a href="%s">%s</a></p>') % (
                    summary, _('Company'), req.company_id.display_name,
                    _('Assigned to'), ', '.join(created.mapped('name')),
                    _('Due'), due, request_url, _('Open KYC request'))
                req.message_post(body=body, subtype_xmlid='mail.mt_note', notify_skip_followers=True)
                message = req._post_customer_lead(body, notify_skip_followers=True)
                # Inbox-preferring users already got native activity notification.
                in_app_only = created.filtered(lambda user: user.notification_type != 'inbox' or user == self.env.user)
                req._notify_review_inbox(message, in_app_only)

    def _company_decision_users(self, company):
        users = company.esg_kyc_primary_approver_id
        if not users and company.esg_kyc_primary_approver_group_id:
            users = self.env['res.users'].sudo().search([
                ('all_group_ids', 'in', company.esg_kyc_primary_approver_group_id.ids),
                ('company_ids', 'in', company.ids), ('active', '=', True), ('share', '=', False),
            ])
        users = users.filtered(lambda user: user.active and not user.share
            and self._esg_user_has_company(user, company)
            and user.has_group('esglobal_kyc.esg_kyc_approver'))
        if not users:
            raise UserError(_('Configure a Finance KYC approver or team for %s. Eligible users must belong to Sales / KYC Approver.', company.display_name))
        return users

    def _schedule_decision_activity(self):
        for req in self:
            req._schedule_activity_once(
                'esglobal_kyc.esg_kyc_activity_decision',
                req._company_decision_users(req.company_id),
                _('KYC decision required'))

    def _second_decision_users(self, company):
        users = company.esg_kyc_second_approver_id
        if not users and company.esg_kyc_second_approver_group_id:
            users = self.env['res.users'].sudo().search([
                ('all_group_ids', 'in', company.esg_kyc_second_approver_group_id.ids),
                ('company_ids', 'in', company.ids), ('active', '=', True), ('share', '=', False)])
        users = users.filtered(lambda user: user.active and not user.share
            and self._esg_user_has_company(user, company)
            and user.has_group('esglobal_kyc.esg_kyc_approver'))
        if not users:
            raise UserError(_('Configure an active second KYC reviewer or eligible team for %s. Reviewers need company access and Sales / KYC Approver permission.', company.display_name))
        return users

    def _schedule_second_activity(self):
        for req in self:
            req._schedule_activity_once('esglobal_kyc.esg_kyc_activity_decision',
                req._second_decision_users(req.company_id), _('Second KYC approval required'))

    def _schedule_renewal_activity(self):
        for req in self:
            user = req.partner_id.user_id or req.requester_id
            req._schedule_activity_once(
                'esglobal_kyc.esg_kyc_activity_renewal',
                user, _('KYC renewal required'))

    def _schedule_escalation_activity(self):
        for req in self:
            company = req.company_id
            users = company.esg_kyc_escalation_user_id
            if not users and company.esg_kyc_escalation_group_id:
                users = self.env['res.users'].sudo().search([
                    ('all_group_ids', 'in', company.esg_kyc_escalation_group_id.ids),
                    ('company_ids', 'in', company.ids),
                ], limit=5)
            if not users:
                continue  # no escalation recipient configured: no invented target
            req._schedule_activity_once(
                'esglobal_kyc.esg_kyc_activity_escalation',
                users, _('KYC escalation'))

    # ------------------------------------------------------------------
    # Cron: company-aware, idempotent
    # ------------------------------------------------------------------

    @api.model
    def _cron_esg_kyc_validity(self):
        today = fields.Date.context_today(self)
        for company in self.env['res.company'].sudo().search([]):
            requests = self.env['esglobal.kyc.request'].sudo().with_company(company).search([
                ('company_id', '=', company.id),
                ('state', '=', 'approved'),
            ])
            for req in requests:
                req._compute_valid_until()
                if req.valid_until and req.valid_until < today:
                    req.with_context(esg_kyc_flow=_KYC_FLOW_TOKEN).write({'state': 'expired'})
                    req.message_post(
                        body=_("KYC expired on %(date)s (marked by scheduled job).",
                               date=req.valid_until),
                        subtype_xmlid='mail.mt_note')
                    req._schedule_renewal_activity()
                elif req.valid_until and (req.valid_until - today).days <= \
                        (company.esg_kyc_renewal_reminder_days or 0):
                    req._schedule_renewal_activity()
            pending = self.env['esglobal.kyc.request'].sudo().with_company(company).search([
                ('company_id', '=', company.id), ('state', 'in', ('submitted', 'pending_second')),
                ('submitted_date', '!=', False),
            ])
            for req in pending:
                elapsed = (today - fields.Date.to_date(req.submitted_date)).days
                if company.esg_kyc_escalation_after_days > 0 and elapsed >= company.esg_kyc_escalation_after_days:
                    req._schedule_escalation_activity()
            pending._queue_pending_digest(today)
        return True

    def _queue_pending_digest(self, today):
        recipients = {}
        for request in self.filtered(lambda record: record.last_digest_date != today):
            step = request._next_pending_step()
            if not step:
                continue
            if step.role == 'first':
                try:
                    users = request._company_decision_users(request.company_id)
                except UserError:
                    continue
            else:
                users = request.company_id.esg_kyc_second_approver_id
                if not users and request.company_id.esg_kyc_second_approver_group_id:
                    users = self.env['res.users'].sudo().search([
                        ('all_group_ids', 'in', request.company_id.esg_kyc_second_approver_group_id.ids),
                        ('company_ids', 'in', request.company_id.ids), ('active', '=', True),
                    ])
            for user in users.filtered(lambda user: user.active and not user.share and user.email):
                recipients.setdefault(user.id, self.browse())
                recipients[user.id] |= request
        for user_id, requests in recipients.items():
            user = self.env['res.users'].browse(user_id)
            items = Markup('').join(Markup('<li>%s — %s</li>') % (escape(request.partner_id.display_name), escape(request.company_id.display_name)) for request in requests)
            self.env['mail.mail'].sudo().create({
                'subject': _('KYC approvals awaiting your review'),
                'email_to': user.email_formatted,
                'email_from': (requests[:1].company_id.partner_id.email_formatted or self.env.user.email_formatted),
                'body_html': Markup('<p>Your open KYC approval activities:</p><ul>%s</ul><p>Review these in Contacts / KYC to Approve.</p>') % items,
                'auto_delete': True,
            })
            requests.with_context(esg_kyc_flow=_KYC_FLOW_TOKEN).write({'last_digest_date': today})








