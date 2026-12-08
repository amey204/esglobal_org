# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestCrmLeadGate1(TransactionCase):
    def setUp(self):
        super().setUp()
        self.company = self.env.company
        self.company.write({
            'esg_kyc_gate_enabled': False,  # don't block lead/opportunity creation itself
            'esg_kyc_threshold_basis': 'requested',
            'esg_kyc_authority_limit': 1000.0,
            'esg_kyc_no_expiry_policy': 'indefinite',
        })
        self.company.esg_prequote_enabled = False
        self.customer = self.env['res.partner'].create({'name': 'Gate1 Customer', 'is_company': True})
        self.type = self.env.ref('esglobal_kyc.esg_kyc_type_free_zone')
        self.doc_licence = self.env.ref('esglobal_kyc.esg_kyc_doc_trade_licence')
        self.approver = self.env['res.users'].create({
            'name': 'Gate1 Approver', 'login': 'gate1_approver',
            'group_ids': [(6, 0, [self.env.ref('esglobal_kyc.esg_kyc_approver').id])],
        })
        self.company.esg_kyc_primary_approver_id = self.approver
        self.submitter = self.env['res.users'].create({
            'name': 'Gate1 Submitter', 'login': 'gate1_submitter',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id, self.env.ref('esglobal_kyc.esg_kyc_user').id])],
            'company_id': self.company.id, 'company_ids': [(6, 0, self.company.ids)],
        })

    def _clear_customer(self):
        request = self.env['esglobal.kyc.request'].create({
            'partner_id': self.customer.id, 'company_id': self.company.id,
            'kyc_type_id': self.type.id, 'requested_credit': 100.0,
        })
        self.env['esglobal.kyc.document'].create({
            'request_id': request.id, 'document_type_id': self.doc_licence.id,
            'expiry_date': fields.Date.today() + timedelta(days=365),
            'attachment_ids': [fields.Command.set(self.env['ir.attachment'].create({
                'name': 'l.pdf', 'datas': 'dGVzdA=='}).ids)],
        })
        request._prepare_document_checklist()
        for document in request.document_ids.filtered(lambda d: not d.is_composite and not d.attachment_ids):
            document.write({'attachment_ids': [fields.Command.set(self.env['ir.attachment'].create({
                'name': 'kyc.pdf', 'datas': 'dGVzdA=='}).ids)],
                'expiry_date': fields.Date.today() + timedelta(days=365) if document.has_expiry else False})
        request.with_user(self.submitter).action_submit()
        request.with_user(self.approver).action_approve()
        self.assertTrue(request.cleared)

    def _lead(self, partner=None):
        return self.env['crm.lead'].create({
            'name': 'Gate1 Lead', 'type': 'opportunity', 'team_id': False,
            'partner_id': partner.id if partner else False, 'company_id': self.company.id,
        })

    def test_unverified_customer_is_to_verify(self):
        lead = self._lead(self.customer)
        self.assertFalse(lead.esg_kyc_verified)
        self.assertEqual(lead.esg_gate1_stage, 'to_verify')

    def test_verified_customer_without_capacity_is_capacity_check(self):
        self._clear_customer()
        lead = self._lead(self.customer)
        self.assertTrue(lead.esg_kyc_verified)
        self.assertFalse(lead.capacity_available)
        self.assertEqual(lead.esg_gate1_stage, 'capacity_check')

    def test_verified_customer_with_capacity_is_ready_to_approve(self):
        self._clear_customer()
        lead = self._lead(self.customer)
        lead.capacity_available = True
        self.assertEqual(lead.esg_gate1_stage, 'ready_to_approve')

    def test_confirm_capacity_action_advances_stage(self):
        self._clear_customer()
        lead = self._lead(self.customer)
        self.assertEqual(lead.esg_gate1_stage, 'capacity_check')
        lead.action_esg_confirm_capacity()
        self.assertTrue(lead.capacity_available)
        self.assertEqual(lead.esg_gate1_stage, 'ready_to_approve')

    def test_confirm_capacity_blocked_before_verification(self):
        lead = self._lead(self.customer)
        self.assertEqual(lead.esg_gate1_stage, 'to_verify')
        with self.assertRaises(UserError):
            lead.action_esg_confirm_capacity()

    def test_rejected_approval_state_overrides_other_signals(self):
        self._clear_customer()
        lead = self._lead(self.customer)
        lead.capacity_available = True
        if 'dyn_approval_state' in lead._fields:
            lead.dyn_approval_state = 'rejected'
            self.assertEqual(lead.esg_gate1_stage, 'rejected')

    def test_approved_approval_state_overrides_other_signals(self):
        self._clear_customer()
        lead = self._lead(self.customer)
        lead.capacity_available = True
        if 'dyn_approval_state' in lead._fields:
            lead.dyn_approval_state = 'approved'
            self.assertEqual(lead.esg_gate1_stage, 'approved')


@tagged('post_install', '-at_install')
class TestCrmLeadGate1Decision(TestCrmLeadGate1):
    """The decision itself, which is what Gate 1 was missing.

    Switched on explicitly here: the requirement is opt-in, because turning it on
    starts refusing conversions that carry no decision.

    Note the inherited `_lead()` helper creates an OPPORTUNITY. Gate 1 happens
    before that, so these tests make their own leads.
    """

    def setUp(self):
        super().setUp()
        self.company.esg_gate1_decision_required = True
        self.manager = self.env['res.users'].create({
            'name': 'Gate 1 unit head', 'login': 'gate1_unit_head',
            'company_id': self.company.id,
            'company_ids': [(6, 0, self.company.ids)],
            'group_ids': [(6, 0, [self.env.ref('sales_team.group_sale_manager').id])],
        })

    def _raw_lead(self, capacity=True):
        """A lead, not an opportunity - Gate 1 decides before conversion."""
        lead = self.env['crm.lead'].create({
            'name': 'Gate1 decision lead', 'type': 'lead', 'team_id': False,
            'partner_id': self.customer.id, 'company_id': self.company.id,
        })
        if capacity:
            lead.capacity_available = True
        return lead

    def test_decision_defaults_to_pending_and_blocks_conversion(self):
        lead = self._raw_lead()
        self.assertEqual(lead.esg_gate1_decision, 'pending')
        with self.assertRaises(UserError):
            lead.write({'type': 'opportunity'})

    def test_reject_needs_a_reason(self):
        lead = self._raw_lead()
        lead.esg_gate1_decision = 'reject'
        self.assertTrue(lead.esg_gate1_blocked_reason)
        with self.assertRaises(UserError):
            lead.with_user(self.manager).action_esg_gate1_confirm()

    def test_bypass_needs_a_reason(self):
        lead = self._raw_lead()
        lead.esg_gate1_decision = 'bypass'
        with self.assertRaises(UserError):
            lead.with_user(self.manager).action_esg_gate1_confirm()

    def test_approve_requires_capacity(self):
        lead = self._raw_lead(capacity=False)
        lead.esg_gate1_decision = 'approve'
        self.assertTrue(lead.esg_gate1_blocked_reason)

    def test_only_a_manager_may_confirm(self):
        lead = self._raw_lead()
        lead.write({'esg_gate1_decision': 'bypass',
                    'esg_gate1_reason': 'Long-standing client, KYC pack to follow'})
        with self.assertRaises((AccessError, UserError)):
            lead.with_user(self.submitter).action_esg_gate1_confirm()

    def test_rejected_lead_cannot_be_converted(self):
        lead = self._raw_lead()
        lead.write({'esg_gate1_decision': 'reject', 'esg_gate1_reason': 'No budget this year'})
        lead.with_user(self.manager).action_esg_gate1_confirm()
        self.assertEqual(lead.esg_gate1_stage, 'rejected')
        with self.assertRaises(UserError):
            lead.write({'type': 'opportunity'})

    def test_approved_lead_converts(self):
        self.company.esg_kyc_gate_enabled = False
        lead = self._raw_lead()
        lead.esg_gate1_decision = 'bypass'
        lead.esg_gate1_reason = 'Verified offline'
        lead.with_user(self.manager).action_esg_gate1_confirm()
        lead.write({'type': 'opportunity'})
        self.assertEqual(lead.type, 'opportunity')

    def test_bypass_lets_the_lead_convert_but_never_an_order_confirm(self):
        """The containment that makes the bypass acceptable.

        The KYC gate has to be ON for this to mean anything: with it off there
        is nothing for the order to refuse.
        """
        lead = self._raw_lead()
        lead.write({'esg_gate1_decision': 'bypass',
                    'esg_gate1_reason': 'Port call tomorrow, KYC pack promised'})
        lead.with_user(self.manager).action_esg_gate1_confirm()
        self.assertTrue(lead._esg_gate1_kyc_bypassed())
        lead.write({'type': 'opportunity'})
        self.assertEqual(lead.type, 'opportunity')
        # The quotation is raised while the gate is off, then the gate goes on -
        # the same shape as a company switching KYC on mid-flight.
        order = self.env['sale.order'].create({
            'partner_id': self.customer.id, 'company_id': self.company.id, 'team_id': False})
        self.company.esg_kyc_gate_enabled = True
        self.customer.invalidate_recordset()
        self.assertFalse(self.customer._esg_kyc_cleared_for(self.company))
        # The order still refuses: the confirmation guard never consults the bypass.
        with self.assertRaises(UserError):
            order._esg_kyc_check_confirmation()

    def test_decision_is_stamped_and_logged(self):
        lead = self._raw_lead()
        lead.write({'esg_gate1_decision': 'bypass', 'esg_gate1_reason': 'Agreed with the GM'})
        lead.with_user(self.manager).action_esg_gate1_confirm()
        self.assertEqual(lead.esg_gate1_decided_by_id, self.manager)
        self.assertTrue(lead.esg_gate1_decided_on)
        self.assertTrue(lead.message_ids.filtered(lambda m: 'BYPASS' in (m.body or '')))

    def _bypass_from_list(self, lead):
        wizard = self.env['esg.gate1.decide'].with_user(self.manager).with_context(
            allowed_company_ids=self.company.ids).create({
                'lead_ids': [(6, 0, lead.ids)],
                'decision': 'bypass',
                'reason': 'KYC pack requested with the signed enquiry',
            })
        return wizard.action_confirm()

    def test_bypass_without_customer_creates_one_and_converts(self):
        """The enquiry names the company, so the bypass converts it.

        It used to stay a lead and ask for Verify Customer, then Convert.
        """
        self.company.esg_kyc_gate_enabled = False
        lead = self.env['crm.lead'].create({
            'name': 'Labour camp catering, 850 pax', 'type': 'lead', 'team_id': False,
            'company_id': self.company.id, 'capacity_available': True,
            'partner_name': 'Gate1 New Steel LLC', 'contact_name': 'Gate1 Contact',
        })
        self._bypass_from_list(lead)
        self.assertEqual(lead.type, 'opportunity')
        self.assertTrue(lead.partner_id)
        self.assertIn('Gate1 New Steel LLC', lead.partner_id.commercial_partner_id.name)

    def test_bypass_links_existing_contact_by_email(self):
        """An exact email match is linked rather than duplicated."""
        self.company.esg_kyc_gate_enabled = False
        self.customer.email = 'buyer@gate1-existing.example'
        lead = self.env['crm.lead'].create({
            'name': 'Repeat client enquiry', 'type': 'lead', 'team_id': False,
            'company_id': self.company.id, 'capacity_available': True,
            'partner_name': 'Someone Else Entirely',
            'email_from': 'Buyer@gate1-existing.example',
        })
        partners_before = self.env['res.partner'].search_count([])
        self._bypass_from_list(lead)
        self.assertEqual(lead.type, 'opportunity')
        self.assertEqual(lead.partner_id, self.customer)
        self.assertEqual(self.env['res.partner'].search_count([]), partners_before)

    def test_bypass_with_nothing_to_make_a_customer_from_stays_a_lead(self):
        self.company.esg_kyc_gate_enabled = False
        lead = self.env['crm.lead'].create({
            'name': 'Anonymous web form', 'type': 'lead', 'team_id': False,
            'company_id': self.company.id, 'capacity_available': True,
        })
        self._bypass_from_list(lead)
        self.assertEqual(lead.type, 'lead')
        self.assertEqual(lead.esg_gate1_decision, 'bypass')

    def test_convert_is_locked_until_approve_or_bypass(self):
        """Convert must not be the way round Gate 1."""
        lead = self._raw_lead()
        self.assertTrue(lead.esg_gate1_convert_locked)
        lead.write({'esg_gate1_decision': 'bypass', 'esg_gate1_reason': 'KYC pack promised'})
        lead.with_user(self.manager).action_esg_gate1_confirm()
        self.assertFalse(lead.esg_gate1_convert_locked)

    def test_rejected_lead_stays_locked(self):
        lead = self._raw_lead()
        lead.write({'esg_gate1_decision': 'reject', 'esg_gate1_reason': 'Out of area'})
        lead.with_user(self.manager).action_esg_gate1_confirm()
        self.assertTrue(lead.esg_gate1_convert_locked)

    def test_convert_unlocked_when_company_does_not_require_gate1(self):
        self.company.esg_gate1_decision_required = False
        self.assertFalse(self._raw_lead().esg_gate1_convert_locked)
