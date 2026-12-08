# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import fields
from odoo.addons.esglobal_kyc.models.esglobal_kyc_request import _KYC_FLOW_TOKEN
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestEsglobalKycCore(TransactionCase):

    def setUp(self):
        super().setUp()
        env = self.env
        self.company = env.company
        self.company.write({
            'esg_kyc_threshold_basis': 'requested',
            'esg_kyc_second_approval_mode': 'over_limit',
            'esg_kyc_authority_limit': 1000.0,
            'esg_kyc_no_expiry_policy': 'indefinite',
        })
        group_user = env.ref('esglobal_kyc.esg_kyc_user')
        group_approver = env.ref('esglobal_kyc.esg_kyc_approver')
        self.second_user = env['res.users'].create({
            'name': 'KYC Second', 'login': 'kyc_second',
            'group_ids': [(6, 0, [env.ref('base.group_user').id, group_approver.id])],
        })
        self.company.esg_kyc_second_approver_id = self.second_user
        self.submitter = env['res.users'].create({
            'name': 'KYC Submitter', 'login': 'kyc_submitter',
            'group_ids': [(6, 0, [group_user.id])],
        })
        self.approver = env['res.users'].create({
            'name': 'KYC Approver', 'login': 'kyc_approver',
            'group_ids': [(6, 0, [group_approver.id])],
        })
        self.company.esg_kyc_primary_approver_id = self.approver
        for user in self.submitter | self.approver | self.second_user:
            user.write({'company_id': self.company.id, 'company_ids': [(6, 0, self.company.ids)]})
        self.customer = env['res.partner'].create({
            'name': 'KYC Test Customer', 'is_company': True,
        })
        self.type_free_zone = env.ref('esglobal_kyc.esg_kyc_type_free_zone')
        self.type_government = env.ref('esglobal_kyc.esg_kyc_type_government')
        self.doc_licence = env.ref('esglobal_kyc.esg_kyc_doc_trade_licence')

    def _attachment(self):
        return self.env['ir.attachment'].create({
            'name': 'licence.pdf', 'datas': 'dGVzdA==',
        })

    def _make_request(self, amount=500.0, kyc_type=None, with_licence=True):
        request = self.env['esglobal.kyc.request'].create({
            'partner_id': self.customer.id,
            'company_id': self.company.id,
            'kyc_type_id': (kyc_type or self.type_free_zone).id,
            'requested_credit': amount,
        })
        if with_licence:
            self.env['esglobal.kyc.document'].create({
                'request_id': request.id,
                'document_type_id': self.doc_licence.id,
                'expiry_date': fields.Date.today() + timedelta(days=365),
                'attachment_ids': [fields.Command.set(self._attachment().ids)],
            })
        request._prepare_document_checklist()
        for document in request.document_ids:
            if not with_licence and document.document_type_id.code == 'trade_licence':
                continue
            if not document.is_composite and not document.attachment_ids:
                document.write({'attachment_ids': [fields.Command.set(self._attachment().ids)],
                                'expiry_date': fields.Date.today() + timedelta(days=365) if document.has_expiry else False})
        return request

    def test_incomplete_submission_fails_server_side(self):
        request = self._make_request(with_licence=False)
        with self.assertRaises(UserError):
            request.with_user(self.submitter).action_submit()

    def test_full_flow_below_limit(self):
        request = self._make_request(amount=500.0)
        request.with_user(self.submitter).action_submit()
        request.with_user(self.approver).action_approve()
        self.assertEqual(request.state, 'approved')
        self.assertTrue(request.cleared)
        self.assertEqual(request.approved_credit, 500.0)
        limit = self.customer.with_company(self.company).credit_limit
        self.assertEqual(limit, 500.0)

    def test_threshold_second_gate_held(self):
        request = self._make_request(amount=5000.0)
        request.with_user(self.submitter).action_submit()
        self.assertEqual(len(request.step_ids), 2)
        request.with_user(self.approver).action_approve()
        self.assertEqual(request.state, 'pending_second')
        self.assertFalse(request.cleared,
                         'Gate must stay closed during pending second decision')
        request.with_user(self.second_user).action_approve()
        self.assertEqual(request.state, 'approved')
        self.assertTrue(request.cleared)

    def test_equal_to_limit_needs_no_second(self):
        request = self._make_request(amount=1000.0)
        request.with_user(self.submitter).action_submit()
        self.assertEqual(len(request.step_ids), 1)

    def test_threshold_basis_unset_blocks_routing(self):
        self.company.esg_kyc_threshold_basis = False
        request = self._make_request(amount=500.0)
        with self.assertRaises(UserError):
            request.with_user(self.submitter).action_submit()

    def test_missing_second_approver_actionable(self):
        self.company.esg_kyc_second_approver_id = False
        request = self._make_request(amount=5000.0)
        with self.assertRaises(UserError):
            request.with_user(self.submitter).action_submit()

    def test_self_approval_blocked(self):
        request = self._make_request(amount=500.0)
        request.with_user(self.submitter).action_submit()
        request.with_context(esg_kyc_flow=_KYC_FLOW_TOKEN).write({'requester_id': self.approver.id})
        with self.assertRaises(UserError):
            request.with_user(self.approver).action_approve()

    def test_proposal_crossing_limit_reroutes(self):
        self.company.esg_kyc_threshold_basis = 'proposed'
        request = self._make_request(amount=500.0)
        request.with_user(self.submitter).action_submit()
        self.assertEqual(len(request.step_ids), 1)
        request.with_user(self.approver).action_approve(proposed_credit=5000.0)
        self.assertEqual(request.state, 'pending_second')
        self.assertEqual(len(request.step_ids), 2)

    def test_evidence_locked_after_submit(self):
        request = self._make_request()
        request.with_user(self.submitter).action_submit()
        with self.assertRaises(UserError):
            request.document_ids.write({'reference': 'tampered'})
        with self.assertRaises(UserError):
            request.document_ids.attachment_ids.unlink()

    def test_direct_state_and_amount_writes_rejected(self):
        request = self._make_request(amount=500.0)
        with self.assertRaises(UserError):
            request.write({'state': 'approved'})
        request.with_user(self.submitter).action_submit()
        with self.assertRaises(UserError):
            request.write({'requested_credit': 1.0})

    def test_reject_requires_reason(self):
        request = self._make_request()
        request.with_user(self.submitter).action_submit()
        with self.assertRaises(UserError):
            request.with_user(self.approver).action_reject('')

    def test_expired_evidence_rejected_synchronously(self):
        request = self._make_request(with_licence=False)
        self.env['esglobal.kyc.document'].create({
            'request_id': request.id,
            'document_type_id': self.doc_licence.id,
            'expiry_date': fields.Date.today() - timedelta(days=1),
            'attachment_ids': [fields.Command.set(self._attachment().ids)],
        })
        with self.assertRaises(UserError):
            request.with_user(self.submitter).action_submit()

    def test_no_expiry_policy_fail_closed(self):
        self.company.esg_kyc_no_expiry_policy = False
        request = self._make_request(kyc_type=self.type_government, with_licence=False)
        self.env['esglobal.kyc.document'].create({
            'request_id': request.id,
            'document_type_id': self.env.ref(
                'esglobal_kyc.esg_kyc_doc_government_authorization').id,
            'attachment_ids': [fields.Command.set(self._attachment().ids)],
        })
        with self.assertRaises(UserError):
            request.with_user(self.submitter).action_submit()
        self.company.esg_kyc_no_expiry_policy = 'fixed_term'
        self.company.esg_kyc_fixed_term_months = 6
        request.with_user(self.submitter).action_submit()
        self.assertTrue(request.valid_until)

    def test_cron_marks_expired_and_is_idempotent(self):
        request = self._make_request(amount=500.0)
        request.with_user(self.submitter).action_submit()
        request.with_user(self.approver).action_approve()
        self.env['esglobal.kyc.document'].search([
            ('request_id', '=', request.id)]).with_context(
                esg_kyc_flow=_KYC_FLOW_TOKEN).write({
                'expiry_date': fields.Date.today() - timedelta(days=1)})
        Request = self.env['esglobal.kyc.request']
        Request._cron_esg_kyc_validity()
        self.assertEqual(request.state, 'expired')
        self.assertFalse(request.cleared)
        Request._cron_esg_kyc_validity()  # repeated run: no duplicate activities
        renewals = self.env['mail.activity'].search_count([
            ('res_model', '=', 'esglobal.kyc.request'),
            ('res_id', '=', request.id),
            ('activity_type_id', '=', self.env.ref(
                'esglobal_kyc.esg_kyc_activity_renewal').id)])
        self.assertEqual(renewals, 1)

    def test_cross_company_credit_isolation(self):
        self.company.esg_kyc_gate_enabled = True
        company_b = self.env['res.company'].create({'name': 'KYC Company B'})
        company_b.write({
            'esg_kyc_gate_enabled': True,
            'esg_kyc_threshold_basis': 'requested',
            'esg_kyc_no_expiry_policy': 'indefinite',
        })
        request = self._make_request(amount=500.0)
        request.with_user(self.submitter).action_submit()
        request.with_user(self.approver).action_approve()
        self.assertTrue(self.customer._esg_kyc_cleared_for(self.company))
        self.assertFalse(self.customer._esg_kyc_cleared_for(company_b),
                         'Company B must not reuse company A clearance')

    def test_intercompany_exemption_requires_real_relationship(self):
        self.company.write({'esg_kyc_gate_enabled': True,
                            'esg_kyc_intercompany_exempt': True})
        faker = self.env['res.partner'].create({'name': 'Not A Company Partner'})
        self.assertFalse(faker._esg_kyc_cleared_for(self.company),
                         'Forged partner must not be exempt')
        real = self.company.partner_id
        self.assertTrue(real._esg_kyc_cleared_for(self.company),
                        'Real res.company partner is exempt when configured')

    def test_credit_sync_converts_currency(self):
        usd = self.env.ref('base.USD')
        eur = self.env.ref('base.EUR')
        currency = usd if self.company.currency_id != usd else eur
        self.env['res.currency.rate'].create({
            'currency_id': currency.id,
            'name': fields.Date.today(),
            'rate': 2.0,
            'company_id': False,
        })
        request = self._make_request(amount=500.0)
        request.currency_id = currency
        request.with_user(self.submitter).action_submit()
        request.with_user(self.approver).action_approve()
        limit = self.customer.with_company(self.company).credit_limit
        expected = currency._convert(
            500.0, self.company.currency_id, self.company,
            fields.Date.context_today(request))
        self.assertAlmostEqual(limit, expected, places=2)



    def test_zero_credit_is_preserved(self):
        request = self._make_request(amount=500)
        request.with_user(self.submitter).action_submit()
        request.with_user(self.approver).action_approve(proposed_credit=0.0, approved_credit=0.0)
        self.assertEqual(request.approved_credit, 0.0)
        self.assertTrue(request.cleared)

    def test_rpc_context_cannot_forge_approval(self):
        request = self._make_request()
        with self.assertRaises(UserError):
            request.with_context(esg_kyc_flow=True).write({'state': 'approved'})
        with self.assertRaises(UserError):
            self.env['esglobal.kyc.request'].create({
                'partner_id': self.customer.id, 'kyc_type_id': self.type_free_zone.id, 'state': 'approved'})

    def test_rejection_resubmission_requires_fresh_steps(self):
        request = self._make_request(amount=5000)
        request.with_user(self.submitter).action_submit()
        request.with_user(self.approver).action_reject('Document unreadable or missing')
        request.with_user(self.submitter).action_reopen()
        request.with_user(self.submitter).action_submit()
        pending = request.step_ids.filtered(lambda step: step.state == 'pending')
        self.assertEqual(len(pending), 2)
        self.assertTrue(all(step.evidence_version == request.evidence_version for step in pending))

    def test_locked_request_rejects_new_evidence(self):
        request = self._make_request()
        request.with_user(self.submitter).action_submit()
        with self.assertRaises(UserError):
            self.env['esglobal.kyc.document'].create({
                'request_id': request.id, 'document_type_id': self.doc_licence.id})

    def test_contact_checklist_and_submit_flow(self):
        self.customer.write({'esg_kyc_type_id': self.type_free_zone.id,
                             'esg_kyc_requested_credit': 500,
                             'esg_kyc_licence_expiry': fields.Date.today() + timedelta(days=365)})
        self.customer.with_user(self.submitter).action_esg_kyc_prepare()
        request = self.customer.esg_kyc_latest_request_id
        self.assertTrue(request)
        self.assertEqual(len(self.customer.esg_kyc_document_ids), len(request.document_ids))
        for document in request.document_ids.filtered(lambda d: not d.is_composite):
            document.write({'attachment_ids': [fields.Command.set(self._attachment().ids)]})
        self.customer.with_user(self.submitter).action_esg_kyc_submit()
        self.assertEqual(request.state, 'submitted')

    def test_approval_escalates_pending_not_expiry(self):
        self.company.write({'esg_kyc_escalation_after_days': 2,
                            'esg_kyc_escalation_user_id': self.approver.id})
        request = self._make_request()
        request.with_user(self.submitter).action_submit()
        request.with_context(esg_kyc_flow=_KYC_FLOW_TOKEN).write({
            'submitted_date': fields.Datetime.now() - timedelta(days=3)})
        self.env['esglobal.kyc.request']._cron_esg_kyc_validity()
        self.env['esglobal.kyc.request']._cron_esg_kyc_validity()
        activities = request.kyc_activity_ids.filtered(lambda a: a.activity_type_id == self.env.ref('esglobal_kyc.esg_kyc_activity_escalation'))
        self.assertEqual(len(activities), 1)
        self.assertEqual(request.state, 'submitted')

    def test_weak_match_never_silently_links(self):
        partner = self.env['res.partner'].create({'name': 'Shared Domain Client', 'email': 'sales@domain.example'})
        lead = self.env['crm.lead'].create({'name': 'Domain enquiry', 'partner_name': 'Different Customer',
            'email_from': 'other@domain.example', 'type': 'lead', 'team_id': False})
        action = lead.action_esg_kyc_verify_customer()
        self.assertTrue(action.get('res_id'))
        opened_wizard = self.env['esglobal.kyc.verify'].browse(action['res_id'])
        self.assertIn(partner, opened_wizard.possible_match_ids)
        wizard = self.env['esglobal.kyc.verify'].with_context(**action['context']).create({})
        self.assertIn(partner, wizard.possible_match_ids)
        with self.assertRaises(UserError):
            wizard.action_use_existing()
        self.assertFalse(lead.partner_id)

    def test_new_customer_opens_contact_before_creation(self):
        wizard = self.env['esglobal.kyc.verify'].create({'name': 'Unique new company XYZ', 'email': 'new@unique.example'})
        action = wizard.action_create_customer()
        self.assertEqual(action['res_model'], 'res.partner')
        self.assertFalse(action.get('res_id'))
        self.assertFalse(wizard.partner_id)

    def test_artifact_checklist_counts(self):
        for code, count in [('mainland', 5), ('free_zone', 5), ('government', 4), ('foreign', 5)]:
            kind = self.env.ref('esglobal_kyc.esg_kyc_type_' + code)
            self.assertEqual(len(kind.requirement_ids), count)
        self.assertFalse(self.env['esglobal.kyc.type.requirement'].search([
            ('kyc_type_id', '=', self.type_free_zone.id), ('required_condition', '=', 'if_vat_registered')]).requirement_applies(self.customer))

    def test_group_reuse_copies_evidence_without_credit_clearance(self):
        request = self._make_request()
        request.with_user(self.submitter).action_submit()
        request.with_user(self.approver).action_approve()
        other = self.env['res.company'].create({'name': 'Evidence reuse company'})
        other.esg_kyc_gate_enabled = True
        target = self.env['esglobal.kyc.request'].with_company(other).create({
            'partner_id': self.customer.id, 'company_id': other.id,
            'kyc_type_id': self.type_free_zone.id})
        self.assertTrue(target._reuse_group_evidence())
        self.assertEqual(len(target.document_ids), len(request.document_ids))
        self.assertFalse(target.cleared)
        self.assertFalse(self.customer._esg_kyc_cleared_for(other))
        self.assertFalse(target.document_ids.attachment_ids & request.document_ids.attachment_ids)

    def test_daily_pending_digest_is_idempotent(self):
        self.approver.email = 'kyc-review@example.invalid'
        request = self._make_request()
        request.with_user(self.submitter).action_submit()
        today = fields.Date.today()
        request._queue_pending_digest(today)
        count = self.env['mail.mail'].search_count([('subject', '=', 'KYC approvals awaiting your review')])
        request._queue_pending_digest(today)
        self.assertEqual(self.env['mail.mail'].search_count([('subject', '=', 'KYC approvals awaiting your review')]), count)
        self.assertEqual(request.last_digest_date, today)

    def test_new_pending_request_does_not_reuse_older_credit_approval(self):
        self.company.esg_kyc_gate_enabled = True
        request = self._make_request()
        request.with_user(self.submitter).action_submit()
        request.with_user(self.approver).action_approve()
        self.assertTrue(self.customer._esg_kyc_cleared_for(self.company))
        newer = self._make_request(amount=5000)
        newer.with_user(self.submitter).action_submit()
        self.assertFalse(self.customer._esg_kyc_cleared_for(self.company))

    def test_contact_person_link_preserves_customer_identity(self):
        person = self.env['res.partner'].create({'name': 'Customer Contact', 'parent_id': self.customer.id, 'email': 'person@example.invalid'})
        lead = self.env['crm.lead'].create({'name': 'Contact enquiry', 'type': 'lead', 'team_id': False, 'partner_id': self.customer.id})
        customer_email = self.customer.email
        lead.write({'esg_kyc_contact_person_id': person.id})
        self.assertEqual(lead.partner_id, self.customer)
        self.assertEqual(lead.contact_name, person.name)
        self.assertEqual(self.customer.email, customer_email)
        stranger = self.env['res.partner'].create({'name': 'Other Customer Contact'})
        with self.assertRaises(UserError):
            lead.write({'esg_kyc_contact_person_id': stranger.id})

    def test_expired_pending_evidence_can_be_rejected(self):
        request = self._make_request()
        request.with_user(self.submitter).action_submit()
        request.document_ids.filtered('defines_validity').with_context(esg_kyc_flow=_KYC_FLOW_TOKEN).write({
            'expiry_date': fields.Date.today() - timedelta(days=1)})
        request.with_user(self.approver).action_reject('Trade licence copy expired')
        self.assertEqual(request.state, 'rejected')

    def test_licence_expiry_cannot_be_replaced_by_indefinite_policy(self):
        request = self._make_request()
        request.document_ids.filtered('defines_validity').write({'expiry_date': False})
        with self.assertRaises(UserError):
            request.with_user(self.submitter).action_submit()

    def test_customer_open_uses_lead_company_for_credit(self):
        other = self.env['res.company'].create({'name': 'Lead company context'})
        lead = self.env['crm.lead'].create({'name': 'Other-company enquiry', 'type': 'lead', 'team_id': False,
                                         'partner_id': self.customer.id, 'company_id': other.id})
        action = lead.action_esg_kyc_open_partner()
        # The lead's company must be reachable, and the company the user is
        # actually working in must stay valid: dropping it makes Odoo refuse
        # with 'Access to unauthorized or invalid companies'.
        self.assertIn(other.id, action['context']['allowed_company_ids'])
        self.assertIn(self.env.company.id, action['context']['allowed_company_ids'])
        self.assertEqual(action['context']['esg_kyc_origin_lead_id'], lead.id)

    def test_contact_type_change_keeps_old_evidence_in_history(self):
        old_request = self._make_request()
        old_files = old_request.document_ids.attachment_ids
        self.customer.esg_kyc_type_id = self.type_government
        self.customer.action_esg_kyc_prepare()
        current = self.customer.esg_kyc_latest_request_id
        self.assertNotEqual(current, old_request)
        self.assertEqual(old_request.state, 'cancelled')
        self.assertEqual(current.kyc_type_id, self.type_government)
        self.assertEqual(len(current.document_ids), 4)
        self.assertEqual(old_request.document_ids.attachment_ids, old_files)

    def test_direct_document_upload_cannot_be_public(self):
        request = self._make_request()
        document = request.document_ids[:1]
        attachment = self.env['ir.attachment'].create({
            'name': 'private-evidence.pdf', 'datas': 'dGVzdA==',
            'res_model': 'esglobal.kyc.document', 'res_id': document.id, 'public': True})
        self.assertFalse(attachment.public)
        with self.assertRaises(UserError):
            attachment.with_user(self.submitter).write({'public': True})

    def test_request_cannot_disclose_inaccessible_customer(self):
        other = self.env['res.company'].create({'name': 'Private customer company'})
        private = self.env['res.partner'].create({'name': 'Private customer', 'company_id': other.id})
        with self.assertRaises(AccessError):
            self.env['esglobal.kyc.request'].with_user(self.submitter).create({
                'partner_id': private.id, 'company_id': self.company.id, 'kyc_type_id': self.type_free_zone.id})

    def test_submission_notifies_reviewer_and_shows_contact_activity(self):
        self.approver.notification_type = 'inbox'
        self.submitter.write({'group_ids': [fields.Command.link(self.env.ref('sales_team.group_sale_salesman').id)]})
        lead = self.env['crm.lead'].create({'name': 'KYC notification lead', 'type': 'lead',
            'company_id': self.company.id, 'team_id': False, 'partner_id': self.customer.id, 'user_id': self.submitter.id})
        request = self._make_request()
        request.write({'origin_lead_id': lead.id})
        request.with_user(self.submitter).action_submit()
        activities = request.kyc_activity_ids
        self.assertEqual(len(activities), 1)
        self.assertEqual(activities.res_model, 'res.partner')
        self.assertEqual(activities.res_id, self.customer.id)
        self.assertEqual(activities.user_id, self.approver)
        self.assertIn(activities, self.customer.activity_ids)
        notifications = self.env['mail.notification'].search([
            ('res_partner_id', '=', self.approver.partner_id.id),
            ('mail_message_id.model', '=', 'res.partner'),
            ('mail_message_id.res_id', '=', self.customer.id)])
        self.assertTrue(notifications)
        for target in (self.customer, lead, request):
            self.assertTrue(target.message_ids.filtered(lambda message:
                'KYC decision required' in str(message.body) and self.approver.name in str(message.body)))
        request.with_user(self.submitter)._schedule_decision_activity()
        self.assertEqual(len(request.kyc_activity_ids), 1)
        request.with_user(self.approver).action_approve()
        self.assertTrue(lead.message_ids.filtered(lambda message: 'KYC approved' in str(message.body)))

    def test_completing_contact_activity_does_not_approve_kyc(self):
        request = self._make_request()
        request.with_user(self.submitter).action_submit()
        request.kyc_activity_ids.sudo().action_feedback(feedback='Task reviewed')
        self.assertEqual(request.state, 'submitted')
        self.assertFalse(request.cleared)
        self.assertFalse(request.approved_credit)

    def test_second_review_replaces_first_contact_activity(self):
        request = self._make_request(amount=5000)
        request.with_user(self.submitter).action_submit()
        self.assertEqual(request.kyc_activity_ids.user_id, self.approver)
        request.with_user(self.approver).action_approve()
        self.assertEqual(request.kyc_activity_ids.user_id, self.second_user)
        self.assertEqual(request.kyc_activity_ids.res_model, 'res.partner')
        request.with_user(self.second_user).action_approve()
        self.assertFalse(request.kyc_activity_ids)
        self.assertTrue(request.cleared)

    def test_cancelling_kyc_closes_review_tasks(self):
        request = self._make_request()
        request.with_user(self.submitter).action_submit()
        request.with_user(self.submitter).action_cancel()
        self.assertFalse(request.kyc_activity_ids)
        self.assertEqual(request.state, 'cancelled')

    def test_resubmission_clears_fix_task_and_assigns_new_review(self):
        request = self._make_request()
        request.with_user(self.submitter).action_submit()
        request.with_user(self.approver).action_reject('Unreadable evidence')
        self.assertEqual(request.kyc_activity_ids.activity_type_id, self.env.ref('esglobal_kyc.esg_kyc_activity_fix'))
        request.with_user(self.submitter).action_reopen()
        self.assertFalse(request.kyc_activity_ids)
        request.with_user(self.submitter).action_submit()
        self.assertEqual(len(request.kyc_activity_ids), 1)
        self.assertEqual(request.kyc_activity_ids.user_id, self.approver)

    def test_invalid_second_reviewer_blocks_submission(self):
        ordinary = self.env['res.users'].create({'name': 'Not a KYC reviewer', 'login': 'not_kyc_reviewer',
            'company_id': self.company.id, 'company_ids': [fields.Command.set(self.company.ids)],
            'group_ids': [fields.Command.set(self.env.ref('base.group_user').ids)]})
        self.company.esg_kyc_second_approver_id = ordinary
        request = self._make_request(amount=5000)
        with self.assertRaises(UserError):
            request.with_user(self.submitter).action_submit()
        self.assertEqual(request.state, 'draft')
        self.assertFalse(request.kyc_activity_ids)

    def test_second_team_is_not_truncated_to_five_people(self):
        group = self.env['res.groups'].create({'name': 'All second reviewers'})
        users = self.env['res.users']
        for index in range(7):
            users |= self.env['res.users'].create({'name': 'Second reviewer %s' % index, 'login': 'second_team_%s' % index,
                'company_id': self.company.id, 'company_ids': [fields.Command.set(self.company.ids)],
                'group_ids': [fields.Command.set((group | self.env.ref('esglobal_kyc.esg_kyc_approver')).ids)]})
        self.company.write({'esg_kyc_second_approver_id': False, 'esg_kyc_second_approver_group_id': group.id})
        request = self._make_request(amount=5000)
        request.with_user(self.submitter).action_submit()
        request.with_user(self.approver).action_approve()
        self.assertEqual(request.kyc_activity_ids.user_id, users)

    def test_explicit_second_person_takes_priority_over_team(self):
        group = self.env['res.groups'].create({'name': 'Other second reviewers'})
        self.approver.write({'group_ids': [fields.Command.link(group.id)]})
        self.company.esg_kyc_second_approver_group_id = group
        request = self._make_request(amount=5000)
        request.with_user(self.submitter).action_submit()
        request.with_user(self.approver).action_approve()
        with self.assertRaises(UserError):
            request.with_user(self.approver).action_approve()
        request.with_user(self.second_user).action_approve()
        self.assertTrue(request.cleared)

    def test_client_cannot_forge_kyc_activity_link(self):
        request = self._make_request()
        with self.assertRaises(UserError):
            self.env['mail.activity'].with_context(esg_kyc_flow=True).create({
                'res_model_id': self.env['ir.model']._get_id('res.partner'),
                'res_id': self.customer.id, 'user_id': self.approver.id,
                'activity_type_id': self.env.ref('esglobal_kyc.esg_kyc_activity_decision').id,
                'esg_kyc_request_id': request.id})

    def test_native_credit_warnings_use_final_kyc_limit(self):
        self.company.write({'account_use_credit_limit': True, 'esg_kyc_gate_enabled': True})
        request = self._make_request(amount=100)
        request.with_user(self.submitter).action_submit()
        request.with_user(self.approver).action_approve()
        product = self.env['product.product'].create({'name': 'Native credit test service', 'type': 'service'})
        order = self.env['sale.order'].create({'partner_id': self.customer.id,
            'company_id': self.company.id, 'team_id': False,
            'order_line': [fields.Command.create({'product_id': product.id, 'product_uom_qty': 1,
                'price_unit': 150, 'tax_ids': [fields.Command.clear()]})]})
        self.assertEqual(self.customer.with_company(self.company).credit_limit, 100)
        self.assertTrue(order.partner_credit_warning)
        self.company.account_use_credit_limit = False
        self.assertFalse(order.partner_credit_warning)

    def test_zero_approved_credit_keeps_native_zero_semantics(self):
        request = self._make_request(amount=0)
        request.with_user(self.submitter).action_submit()
        request.with_user(self.approver).action_approve(proposed_credit=0)
        self.assertEqual(self.customer.with_company(self.company).credit_limit, 0)
        warning = self.env['account.move']._build_credit_warning_message(request, current_amount=1000)
        self.assertFalse(warning)

    def test_self_only_reviewer_configuration_fails_before_submission(self):
        self.company.esg_kyc_primary_approver_id = self.submitter
        self.submitter.write({'group_ids': [fields.Command.link(self.env.ref('esglobal_kyc.esg_kyc_approver').id)]})
        request = self._make_request()
        with self.assertRaises(UserError):
            request.with_user(self.submitter).action_submit()
        self.assertEqual(request.state, 'draft')
        self.assertFalse(request.kyc_activity_ids)

    def test_native_invoice_warning_refreshes_after_limit_change(self):
        self.company.account_use_credit_limit = True
        self.customer.with_company(self.company).write({'credit_limit': 100})
        move = self.env['account.move'].create({'move_type': 'out_invoice',
            'partner_id': self.customer.id, 'company_id': self.company.id,
            'invoice_line_ids': [fields.Command.create({'name': 'Service', 'quantity': 1,
                'price_unit': 150, 'tax_ids': [fields.Command.clear()]})]})
        self.assertTrue(move.partner_credit_warning)
        self.customer.with_company(self.company).write({'credit_limit': 200})
        self.assertFalse(move.partner_credit_warning)

    def test_legacy_review_activity_moves_without_duplicate_notification(self):
        request = self._make_request()
        request.with_user(self.submitter).action_submit()
        activity = request.kyc_activity_ids
        activity.with_context(esg_kyc_flow=_KYC_FLOW_TOKEN, mail_activity_quick_update=True).write({
            'res_model_id': self.env['ir.model']._get_id('esglobal.kyc.request'),
            'res_id': request.id, 'esg_kyc_request_id': False})
        notifications = self.env['mail.notification'].search_count([])
        result = request._migrate_review_activities_to_contact()
        self.assertEqual(result['moved_to_contact'], 1)
        self.assertEqual(request.kyc_activity_ids, activity)
        self.assertIn(activity, self.customer.activity_ids)
        self.assertEqual(self.env['mail.notification'].search_count([]), notifications + (1 if self.approver.notification_type != 'inbox' else 0))
        self.assertEqual(request.state, 'submitted')

    def test_duplicate_legacy_review_task_is_archived(self):
        request = self._make_request()
        request.with_user(self.submitter).action_submit()
        legacy = request.with_context(mail_activity_quick_update=True).activity_schedule(
            'esglobal_kyc.esg_kyc_activity_decision', user_id=self.approver.id)
        result = request._migrate_review_activities_to_contact()
        self.assertEqual(result['obsolete_or_duplicate_archived'], 1)
        self.assertFalse(legacy.active)
        self.assertEqual(len(request.kyc_activity_ids), 1)

    def test_kyc_activity_cannot_be_reassigned_to_another_user(self):
        request = self._make_request()
        request.with_user(self.submitter).action_submit()
        with self.assertRaises(UserError):
            request.kyc_activity_ids.with_context(esg_kyc_flow=True).write({'user_id': self.second_user.id})
        self.assertEqual(request.kyc_activity_ids.user_id, self.approver)

    def test_kyc_activity_cannot_be_moved_to_another_contact(self):
        request = self._make_request()
        request.with_user(self.submitter).action_submit()
        other = self.env['res.partner'].create({'name': 'Unrelated customer'})
        with self.assertRaises(UserError):
            request.kyc_activity_ids.write({'res_id': other.id})
        self.assertEqual(request.kyc_activity_ids.res_id, self.customer.id)

    def test_older_pending_request_cannot_overwrite_latest_native_limit(self):
        older = self._make_request(amount=100)
        older.with_user(self.submitter).action_submit()
        latest = self._make_request(amount=200)
        latest.with_user(self.submitter).action_submit()
        latest.with_user(self.approver).action_approve()
        self.assertEqual(self.customer.with_company(self.company).credit_limit, 200)
        with self.assertRaises(UserError):
            older.with_user(self.approver).action_approve()
        self.assertEqual(self.customer.with_company(self.company).credit_limit, 200)
        self.assertEqual(older.state, 'submitted')

    def test_in_app_notification_works_for_email_preference_without_mail_changes(self):
        self.approver.notification_type = 'email'
        request = self._make_request()
        request.with_user(self.submitter).action_submit()
        notification = self.env['mail.notification'].search([
            ('res_partner_id', '=', self.approver.partner_id.id), ('notification_type', '=', 'inbox'),
            ('mail_message_id.model', '=', 'res.partner'), ('mail_message_id.res_id', '=', self.customer.id)])
        self.assertTrue(notification)
        self.assertEqual(self.approver.notification_type, 'email')
        before = self.env['mail.mail'].search_count([])
        message = request._post_customer_lead('Chatter-only notification check', notify_skip_followers=True)
        request._notify_review_inbox(message, self.approver)
        self.assertEqual(self.env['mail.mail'].search_count([]), before)

    def test_decision_buttons_follow_current_reviewer(self):
        request = self._make_request(amount=5000.0)
        request.with_user(self.submitter).action_submit()
        self.assertFalse(request.with_user(self.submitter).can_decide)
        self.assertTrue(request.with_user(self.approver).can_decide)
        self.assertFalse(request.with_user(self.second_user).can_decide)
        self.assertFalse(self.customer.with_user(self.submitter).with_company(self.company).esg_kyc_can_decide)
        self.assertTrue(self.customer.with_user(self.approver).with_company(self.company).esg_kyc_can_decide)
        request.with_user(self.approver).action_approve()
        self.assertFalse(request.with_user(self.approver).can_decide)
        self.assertTrue(request.with_user(self.second_user).can_decide)
        request.with_user(self.second_user).action_approve()
        self.assertFalse(request.with_user(self.second_user).can_decide)

    def test_multicompany_finance_reviewer_can_approve_in_active_company(self):
        other_company = self.env['res.company'].create({'name': 'Other KYC reviewer company'})
        self.approver.company_ids = self.company | other_company
        request = self._make_request()
        request.with_user(self.submitter).action_submit()
        # The approver belongs to both companies, while the UI is restricted
        # to the request company. Reading every assigned company must not hide
        # a decision that is valid for the active company.
        context = {'allowed_company_ids': self.company.ids}
        reviewer_request = request.with_user(self.approver).with_context(**context)
        reviewer_contact = self.customer.with_user(self.approver).with_context(**context)
        self.assertTrue(reviewer_request.can_decide)
        self.assertTrue(reviewer_contact.esg_kyc_can_decide)
        reviewer_request.action_approve()
        self.assertEqual(request.state, 'approved')

    def test_requester_with_approver_role_cannot_see_self_decision(self):
        self.company.esg_kyc_block_self_approval = True
        request = self._make_request()
        request.with_user(self.second_user).action_submit()
        self.assertFalse(request.with_user(self.second_user).can_decide)
        self.assertTrue(request.with_user(self.approver).can_decide)


    def test_lead_credit_summary_uses_native_company_limit(self):
        self.company.account_use_credit_limit = True
        self.customer.with_company(self.company).credit_limit = 12345
        lead = self.env['crm.lead'].create({'name': 'Credit summary test', 'partner_id': self.customer.id,
            'company_id': self.company.id, 'team_id': False, 'type': 'lead'})
        self.assertEqual(lead.esg_native_credit_limit, 12345)
        self.assertEqual(lead.esg_native_credit_exposure, 0)
        self.assertEqual(lead.esg_native_open_credit, 12345)
        self.assertTrue(lead.esg_native_credit_enabled)
        self.customer.with_company(self.company).credit_limit = 0
        self.assertEqual(lead.esg_native_credit_limit, 0)
        self.assertFalse(lead.esg_native_credit_enabled)

    def test_lead_credit_summary_excludes_unselected_company(self):
        company = self.env['res.company'].create({'name': 'Credit hidden company'})
        lead = self.env['crm.lead'].create({'name': 'Other-company credit', 'partner_id': self.customer.id,
            'company_id': company.id, 'team_id': False, 'type': 'lead'})
        self.customer.with_company(company).credit_limit = 9876
        restricted = lead.with_context(allowed_company_ids=self.company.ids)
        self.assertEqual(restricted.esg_native_credit_limit, 0)


    def test_lead_available_credit_uses_posted_receivable(self):
        self.company.account_use_credit_limit = True
        self.customer.with_company(self.company).credit_limit = 1000
        income = self.env['account.account'].create({'name': 'UAT Credit Summary Revenue',
            'code': 'UATCRREV', 'account_type': 'income', 'company_ids': [fields.Command.set(self.company.ids)]})
        receivable = self.env['account.account'].create({'name': 'UAT Credit Summary Receivable',
            'code': 'UATCRREC', 'account_type': 'asset_receivable', 'reconcile': True,
            'company_ids': [fields.Command.set(self.company.ids)]})
        self.customer.with_company(self.company).property_account_receivable_id = receivable
        move = self.env['account.move'].with_company(self.company).create({
            'move_type': 'out_invoice', 'partner_id': self.customer.id, 'company_id': self.company.id,
            'invoice_date': fields.Date.today(),
            'invoice_line_ids': [fields.Command.create({'name': 'Test service', 'account_id': income.id,
                'quantity': 1, 'price_unit': 300, 'tax_ids': [fields.Command.clear()]})]})
        move.action_post()
        self.customer.invalidate_recordset(['credit', 'credit_to_invoice'])
        lead = self.env['crm.lead'].create({'name': 'Posted credit summary', 'partner_id': self.customer.id,
            'company_id': self.company.id, 'team_id': False, 'type': 'lead'})
        self.assertEqual(lead.esg_native_credit_exposure, 300)
        self.assertEqual(lead.esg_native_open_credit, 700)
