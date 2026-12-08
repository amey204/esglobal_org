# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import fields
from odoo.addons.esglobal_kyc.models.esglobal_kyc_request import _KYC_FLOW_TOKEN
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestEsglobalKycGates(TransactionCase):

    def setUp(self):
        super().setUp()
        env = self.env
        self.company = env.company
        self.company.write({
            'esg_kyc_gate_enabled': True,
            'esg_kyc_threshold_basis': 'requested',
            'esg_kyc_authority_limit': 1000.0,
            'esg_kyc_no_expiry_policy': 'indefinite',
        })
        self.customer = env['res.partner'].create({
            'name': 'Gate Test Customer', 'is_company': True,
        })
        self.uncleared = env['res.partner'].create({
            'name': 'Unverified Customer', 'is_company': True,
        })
        self.type = env.ref('esglobal_kyc.esg_kyc_type_free_zone')
        self.doc_licence = env.ref('esglobal_kyc.esg_kyc_doc_trade_licence')
        self.salesperson = env['res.users'].create({
            'name': 'Gate Sales', 'login': 'gate_sales',
            'group_ids': [(6, 0, [env.ref('base.group_user').id,
                                  env.ref('sales_team.group_sale_salesman').id])],
        })
        self.approver = env['res.users'].create({
            'name': 'Gate Approver', 'login': 'gate_approver',
            'group_ids': [(6, 0, [env.ref('esglobal_kyc.esg_kyc_approver').id])],
        })

        self.company.esg_kyc_primary_approver_id = self.approver
        self.submitter = env['res.users'].create({
            'name': 'Gate Submitter', 'login': 'gate_submitter',
            'group_ids': [(6, 0, [env.ref('base.group_user').id, env.ref('esglobal_kyc.esg_kyc_user').id])],
            'company_id': self.company.id, 'company_ids': [(6, 0, self.company.ids)],
        })

    def _prepare_partner_request(self, partner):
        request = self.env['esglobal.kyc.request'].create({
            'partner_id': partner.id,
            'company_id': self.company.id,
            'kyc_type_id': self.type.id,
            'requested_credit': 100.0,
        })
        self.env['esglobal.kyc.document'].create({
            'request_id': request.id,
            'document_type_id': self.doc_licence.id,
            'expiry_date': fields.Date.today() + timedelta(days=365),
            'attachment_ids': [fields.Command.set(self.env['ir.attachment'].create({
                'name': 'l.pdf', 'datas': 'dGVzdA=='}).ids)],
        })
        request._prepare_document_checklist()
        for document in request.document_ids.filtered(lambda d: not d.is_composite and not d.attachment_ids):
            document.write({'attachment_ids': [fields.Command.set(self.env['ir.attachment'].create({
                'name': 'kyc.pdf', 'datas': 'dGVzdA=='}).ids)],
                'expiry_date': fields.Date.today() + timedelta(days=365) if document.has_expiry else False})
        return request

    def _clear_partner(self, partner):
        request = self._prepare_partner_request(partner)
        request.with_user(self.submitter).action_submit()
        request.with_user(self.approver).action_approve()
        self.assertTrue(request.cleared)
        return request

    def _lead(self, partner=None, lead_type='lead'):
        return self.env['crm.lead'].create({
            'name': 'Gate Lead',
            'type': lead_type,
            'partner_id': partner.id if partner else False,
            'company_id': self.company.id,
            'team_id': False,
        })

    def test_gate_off_by_default(self):
        self.company.esg_kyc_gate_enabled = False
        lead = self._lead(self.uncleared, 'opportunity')
        self.assertTrue(lead)

    def test_opportunity_create_blocked_unverified(self):
        with self.assertRaises(UserError):
            self._lead(self.uncleared, 'opportunity')

    def test_opportunity_create_allowed_when_cleared(self):
        self._clear_partner(self.customer)
        self.assertTrue(self._lead(self.customer, 'opportunity'))

    def test_direct_type_change_blocked(self):
        lead = self._lead(self.uncleared, 'lead')
        with self.assertRaises(UserError):
            lead.write({'type': 'opportunity'})

    def test_partner_assignment_on_opportunity_blocked(self):
        self._clear_partner(self.customer)
        lead = self._lead(self.customer, 'opportunity')
        with self.assertRaises(UserError):
            lead.write({'partner_id': self.uncleared.id})

    def test_conversion_wizard_blocked(self):
        lead = self._lead(self.uncleared, 'lead')
        wizard = self.env['crm.lead2opportunity.partner'].with_context(
            active_ids=lead.ids, active_model='crm.lead').create({
                'lead_id': lead.id,
                'action': 'exist',
                'partner_id': self.uncleared.id,
            })
        with self.assertRaises(UserError):
            wizard.action_apply()

    def test_mass_conversion_blocked(self):
        lead = self._lead(self.uncleared, 'lead')
        wizard = self.env['crm.lead2opportunity.partner.mass'].with_context(
            active_ids=lead.ids, active_model='crm.lead').create({
                'action': 'exist',
                'partner_id': self.uncleared.id,
            })
        with self.assertRaises(UserError):
            wizard.action_mass_convert()

    def test_quotation_wizard_checks_actual_partner(self):
        self._clear_partner(self.customer)
        lead = self._lead(self.customer, 'opportunity')
        wizard = self.env['crm.quotation.partner'].with_context(
            active_id=lead.id, active_model='crm.lead').create({
                'lead_id': lead.id,
                'action': 'exist',
                'partner_id': self.uncleared.id,
            })
        with self.assertRaises(UserError):
            wizard.action_apply()

    def test_sale_order_create_and_partner_write_blocked(self):
        with self.assertRaises(UserError):
            self.env['sale.order'].create({
                'partner_id': self.uncleared.id,
                'company_id': self.company.id,
            })
        self._clear_partner(self.customer)
        order = self.env['sale.order'].create({
            'partner_id': self.customer.id,
            'company_id': self.company.id, 'team_id': False,
        })
        with self.assertRaises(UserError):
            order.write({'partner_id': self.uncleared.id})

    def test_unrelated_actions_not_blocked(self):
        self._clear_partner(self.customer)
        lead = self._lead(self.customer, 'opportunity')
        # Marking Lost / editing unrelated fields must not trigger the KYC gate
        lead.write({'name': 'Renamed lead'})
        self.uncleared  # untouched partner reference kept for readability
        lead_lost = self._lead(False, 'lead')
        lead_lost.write({'partner_name': 'Prospect'})
        self.assertTrue(lead_lost)

    def test_evidence_privacy_and_lock(self):
        request = self._clear_partner(self.customer)
        document = request.document_ids
        attachment = document.attachment_ids
        other_company = self.env['res.company'].create({'name': 'Gate Company B'})
        outsider = self.env['res.users'].create({
            'name': 'Other Company User', 'login': 'gate_outsider',
            'company_id': other_company.id,
            'company_ids': [(6, 0, [other_company.id])],
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('esglobal_kyc.esg_kyc_user').id])],
        })
        with self.assertRaises(AccessError):
            document.with_user(outsider).read(['name'])
        portal = self.env['res.users'].create({
            'name': 'Portal User', 'login': 'gate_portal',
            'group_ids': [(6, 0, [self.env.ref('base.group_portal').id])],
        })
        with self.assertRaises(AccessError):
            document.with_user(portal).read(['name'])
        with self.assertRaises(AccessError):
            attachment.with_user(portal).read(['name'])
        # Approved evidence cannot be deleted/replaced
        with self.assertRaises(UserError):
            attachment.unlink()
        with self.assertRaises(UserError):
            document.write({'reference': 'tampered'})

    def test_revision_invalidates_clearance(self):
        request = self._clear_partner(self.customer)
        self.assertTrue(self.customer._esg_kyc_cleared_for(self.company))
        request.with_user(self.submitter).action_create_revision()
        self.assertFalse(request.cleared)
        self.assertFalse(self.customer._esg_kyc_cleared_for(self.company))


    def _new_lead_customer(self):
        lead = self._lead()
        partner = self.env['res.partner'].create({
            'name': 'New customer awaiting KYC', 'is_company': True,
            'esg_kyc_origin_lead_id': lead.id,
        })
        self.assertEqual(lead.partner_id, partner)
        return lead, partner

    def test_lead_customer_awaits_but_is_not_archived(self):
        lead, partner = self._new_lead_customer()
        # It stays usable as a record; the KYC gate, not an archive, is what stops
        # it being used on an opportunity or an order.
        self.assertTrue(partner.active)
        self.assertTrue(partner.esg_kyc_activation_pending)
        self.assertFalse(lead.esg_kyc_verified)
        self.assertEqual(lead.esg_kyc_status, 'none')
        self._clear_partner(partner)
        self.assertTrue(partner.active)
        self.assertFalse(partner.esg_kyc_activation_pending)
        self.assertTrue(lead.esg_kyc_verified)
        self.assertEqual(lead.esg_kyc_status, 'approved')

    def test_pending_flag_is_still_workflow_managed(self):
        lead, partner = self._new_lead_customer()
        with self.assertRaises(UserError):
            partner.with_context(esg_kyc_flow=True).write({'esg_kyc_activation_pending': False})
        self.assertFalse(lead.esg_kyc_verified)

    def test_hold_applies_only_where_the_company_runs_the_kyc_gate(self):
        """A company with the gate switched off must not have its customers held.

        The release only ever happens on a cleared KYC request, and with the gate
        off nobody raises one - so holding the customer archived it permanently
        with no route back through the flow.
        """
        self.company.esg_kyc_gate_enabled = False
        lead = self._lead(lead_type='lead')
        partner = self.env['res.partner'].create({
            'name': 'Customer created with the gate off', 'is_company': True,
            'esg_kyc_origin_lead_id': lead.id,
        })
        self.assertTrue(partner.active)
        self.assertFalse(partner.esg_kyc_activation_pending)

    def test_kyc_does_not_unarchive_unrelated_customer(self):
        self.customer.write({'active': False})
        self._clear_partner(self.customer)
        self.assertFalse(self.customer.active)
        self.assertFalse(self._lead(self.customer).esg_kyc_verified)

    def test_new_request_invalidates_lead_verified_summary(self):
        self._clear_partner(self.customer)
        lead = self._lead(self.customer)
        self.assertTrue(lead.esg_kyc_verified)
        self.env['esglobal.kyc.request'].create({
            'partner_id': self.customer.id, 'company_id': self.company.id,
            'kyc_type_id': self.type.id, 'requested_credit': 50,
        })
        self.assertFalse(lead.esg_kyc_verified)
        self.assertEqual(lead.esg_kyc_status, 'draft')
        with self.assertRaises(UserError):
            lead.write({'type': 'opportunity'})

    def test_archiving_customer_invalidates_lead_verification(self):
        self._clear_partner(self.customer)
        lead = self._lead(self.customer)
        self.assertTrue(lead.esg_kyc_verified)
        self.customer.write({'active': False})
        self.assertFalse(lead.esg_kyc_verified)

    def test_lead_summary_updates_credit_and_validity_in_same_transaction(self):
        lead = self._lead(self.customer)
        self.assertEqual(lead.esg_kyc_approved_credit, 0)
        request = self._clear_partner(self.customer)
        self.assertEqual(lead.esg_kyc_approved_credit, 100)
        self.assertEqual(lead.esg_kyc_valid_until, request.valid_until)

    def test_archived_commercial_parent_cannot_show_child_verified(self):
        self._clear_partner(self.customer)
        person = self.env['res.partner'].create({'name': 'Person', 'parent_id': self.customer.id})
        lead = self._lead(person)
        self.assertTrue(lead.esg_kyc_verified)
        self.customer.write({'active': False})
        self.assertFalse(lead.esg_kyc_verified)
        with self.assertRaises(UserError):
            lead.write({'type': 'opportunity'})

    def _configure_contact_approval(self):
        if 'dynamic.approval.config' not in self.env.registry:
            self.skipTest('Optional Contact approval engine is not installed')
        return self.env['dynamic.approval.config'].create({
            'name': 'Contact approval alongside KYC',
            'model_id': self.env['ir.model']._get_id('res.partner'),
            'company_id': self.company.id, 'config_type': 'approval',
            'record_domain': "[('name', '=', 'New customer awaiting KYC')]",
            'line_ids': [fields.Command.create({'name': 'Contact reviewer',
                'approver_ids': [fields.Command.set(self.approver.ids)]})],
        })

    def test_contact_approval_first_keeps_customer_archived_until_kyc(self):
        self._configure_contact_approval()
        lead, partner = self._new_lead_customer()
        partner._on_approval_approved(partner.dyn_approval_request_id)
        self.assertEqual(partner.dyn_approval_state, 'approved')
        self.assertFalse(partner.active)
        self._clear_partner(partner)
        self.assertTrue(partner.active)
        self.assertTrue(lead.esg_kyc_verified)

    def test_kyc_first_does_not_bypass_pending_contact_approval(self):
        self._configure_contact_approval()
        lead, partner = self._new_lead_customer()
        self.assertNotEqual(partner.dyn_approval_state, 'approved')
        self._clear_partner(partner)
        self.assertEqual(lead.esg_kyc_status, 'approved')
        self.assertFalse(partner.active)
        self.assertFalse(lead.esg_kyc_verified)
        partner._on_approval_approved(partner.dyn_approval_request_id)
        self.assertTrue(partner.active)
        self.assertTrue(lead.esg_kyc_verified)

    def test_conversion_button_preserves_existing_approval_visibility(self):
        from lxml import etree
        view = self.env['crm.lead'].get_view(view_id=self.env.ref('crm.crm_lead_view_form').id, view_type='form')
        arch = etree.fromstring(view['arch'])
        action_id = str(self.env.ref('crm.action_crm_lead2opportunity_partner').id)
        modifiers = arch.xpath('//button[@name="' + action_id + '"]/@invisible')
        self.assertTrue(modifiers)
        self.assertIn('not esg_kyc_verified', modifiers[0])
        if 'dyn_hide_crm_buttons' in self.env['crm.lead']._fields:
            self.assertIn('dyn_hide_crm_buttons', modifiers[0])

    def test_opportunity_create_without_customer_is_blocked(self):
        with self.assertRaises(UserError):
            self._lead(False, 'opportunity')

    def test_second_approval_and_rejection_keep_new_customer_archived(self):
        lead, partner = self._new_lead_customer()
        second = self.env['res.users'].create({
            'name': 'Second Finance reviewer', 'login': 'lead_kyc_second',
            'company_id': self.company.id, 'company_ids': [fields.Command.set(self.company.ids)],
            'group_ids': [fields.Command.set(self.env.ref('esglobal_kyc.esg_kyc_approver').ids)],
        })
        self.company.write({'esg_kyc_second_approver_id': second.id,
                            'esg_kyc_second_approval_mode': 'over_limit',
                            'esg_kyc_authority_limit': 0})
        request = self._prepare_partner_request(partner)
        request.with_user(self.submitter).action_submit()
        self.assertEqual(lead.esg_kyc_status, 'submitted')
        self.assertFalse(partner.active)
        request.with_user(self.approver).action_approve()
        self.assertEqual(lead.esg_kyc_status, 'pending_second')
        self.assertFalse(partner.active)
        self.assertFalse(lead.esg_kyc_verified)
        request.with_user(second).action_approve()
        self.assertTrue(partner.active)
        self.assertTrue(lead.esg_kyc_verified)

    def test_rejected_first_kyc_leaves_the_customer_unverified(self):
        lead, partner = self._new_lead_customer()
        request = self._prepare_partner_request(partner)
        request.with_user(self.submitter).action_submit()
        request.with_user(self.approver).action_reject('unreadable')
        self.assertEqual(lead.esg_kyc_status, 'rejected')
        self.assertTrue(partner.esg_kyc_activation_pending)
        self.assertFalse(lead.esg_kyc_verified)
