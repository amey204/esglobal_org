# -*- coding: utf-8 -*-
"""The KYC condition on sales-order confirmation.

ES Global's requirement is specific: when the customer accepts the quotation
Odoo creates the sales order by default, and the team must have verified all
KYC documents *before that order can be confirmed*. Checking the customer when
the quotation is created is not the same promise - the clearance can lapse in
between, the gate can be switched on after the quotation already exists, and a
portal acceptance reaches `sale` without passing through create() at all.

These tests pin the condition at the point the requirement names.
"""
from datetime import timedelta

from odoo import fields
from odoo.addons.esglobal_kyc.models.esglobal_kyc_request import _KYC_FLOW_TOKEN
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestKycConfirmationGate(TransactionCase):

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
        self.company.esg_prequote_enabled = False
        env['dynamic.approval.config'].search([
            ('model_name', '=', 'sale.order'), ('company_id', '=', self.company.id),
        ]).write({'active': False})
        self.customer = env['res.partner'].create({'name': 'Confirm Gate Customer', 'is_company': True})
        self.type = env.ref('esglobal_kyc.esg_kyc_type_free_zone')
        self.doc_licence = env.ref('esglobal_kyc.esg_kyc_doc_trade_licence')
        self.approver = env['res.users'].create({
            'name': 'Confirm Gate Approver', 'login': 'confirm_gate_approver',
            'group_ids': [(6, 0, [env.ref('esglobal_kyc.esg_kyc_approver').id])],
        })
        self.company.esg_kyc_primary_approver_id = self.approver
        self.submitter = env['res.users'].create({
            'name': 'Confirm Gate Submitter', 'login': 'confirm_gate_submitter',
            'group_ids': [(6, 0, [env.ref('base.group_user').id,
                                  env.ref('esglobal_kyc.esg_kyc_user').id])],
            'company_id': self.company.id, 'company_ids': [(6, 0, self.company.ids)],
        })
        self.product = env['product.product'].create({
            'name': 'Confirm gate service', 'type': 'service', 'list_price': 500.0})

    # -- helpers ---------------------------------------------------------

    def _clear(self, partner):
        request = self.env['esglobal.kyc.request'].create({
            'partner_id': partner.id, 'company_id': self.company.id,
            'kyc_type_id': self.type.id, 'requested_credit': 100.0,
        })
        self.env['esglobal.kyc.document'].create({
            'request_id': request.id, 'document_type_id': self.doc_licence.id,
            'expiry_date': fields.Date.today() + timedelta(days=365),
            'attachment_ids': [fields.Command.set(self.env['ir.attachment'].create({
                'name': 'l.pdf', 'datas': 'dGVzdA=='}).ids)],
        })
        request._prepare_document_checklist()
        for document in request.document_ids.filtered(
                lambda d: not d.is_composite and not d.attachment_ids):
            document.write({
                'attachment_ids': [fields.Command.set(self.env['ir.attachment'].create({
                    'name': 'kyc.pdf', 'datas': 'dGVzdA=='}).ids)],
                'expiry_date': fields.Date.today() + timedelta(days=365)
                if document.has_expiry else False})
        request.with_user(self.submitter).action_submit()
        request.with_user(self.approver).action_approve()
        self.assertTrue(request.cleared)
        return request

    def _order(self, partner):
        return self.env['sale.order'].create({
            'partner_id': partner.id, 'company_id': self.company.id, 'team_id': False,
            'order_line': [fields.Command.create({
                'product_id': self.product.id, 'product_uom_qty': 1, 'price_unit': 500.0})],
        })

    # -- the gate itself ---------------------------------------------------

    def test_cleared_customer_confirms_normally(self):
        self._clear(self.customer)
        order = self._order(self.customer)
        order.action_confirm()
        self.assertEqual(order.state, 'sale')

    def test_unverified_customer_can_get_a_quotation_but_not_confirm_it(self):
        """The salesperson must be able to send a quote for portal acceptance;
        KYC remains a hard requirement for backend confirmation."""
        order = self._order(self.customer)
        self.assertIn(order.state, ('draft', 'sent'))
        with self.assertRaises(UserError):
            order.action_confirm()
        self.assertNotEqual(order.state, 'sale')

    def test_portal_signature_keeps_unverified_quote_in_kyc_pending(self):
        """A saved customer signature must not promote an uncleared quote to
        `sale`; the backend stage indicates that KYC is now the hold point."""
        order = self._order(self.customer)
        order.write({
            'signature': 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGBgAAAABQABpfZFQAAAAABJRU5ErkJggg==',
            'signed_by': 'Customer Signatory',
            'signed_on': fields.Datetime.now(),
        })

        order.with_context(sale_include_signature=True).action_confirm()

        self.assertNotEqual(order.state, 'sale')
        self.assertEqual(order.esg_kyc_order_stage, 'pending')
        self.assertTrue(order.signature)
        self.assertTrue(order.signed_by)
        self.assertTrue(order.signed_on)

    def test_signed_portal_quote_confirms_after_kyc_clears(self):
        self._clear(self.customer)
        order = self._order(self.customer)
        order.write({
            'signature': 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGBgAAAABQABpfZFQAAAAABJRU5ErkJggg==',
            'signed_by': 'Customer Signatory',
            'signed_on': fields.Datetime.now(),
        })

        order.with_context(sale_include_signature=True).action_confirm()

        self.assertEqual(order.state, 'sale')
        self.assertFalse(order.esg_kyc_order_stage)

    def test_gate_switched_on_after_the_quotation_exists(self):
        """The grandfathering case: the quotation predates the gate."""
        self.company.esg_kyc_gate_enabled = False
        order = self._order(self.customer)
        self.company.esg_kyc_gate_enabled = True
        with self.assertRaises(UserError):
            order.action_confirm()
        self.assertNotEqual(order.state, 'sale')

    def test_clearance_withdrawn_between_quotation_and_confirmation(self):
        """A quotation raised against a cleared customer must not confirm once
        that clearance has been reopened or rejected."""
        request = self._clear(self.customer)
        order = self._order(self.customer)
        request.with_context(esg_kyc_flow=_KYC_FLOW_TOKEN).write({'state': 'draft'})
        self.customer.invalidate_recordset()
        order.invalidate_recordset()
        with self.assertRaises(UserError):
            order.action_confirm()
        self.assertNotEqual(order.state, 'sale')

    def test_expired_clearance_does_not_confirm(self):
        request = self._clear(self.customer)
        # The quotation is raised while the clearance is still valid; it is the
        # confirmation that must notice the expiry.
        order = self._order(self.customer)
        request.with_context(esg_kyc_flow=_KYC_FLOW_TOKEN).write({'state': 'expired'})
        self.customer.invalidate_recordset()
        order.invalidate_recordset()
        self.assertFalse(self.customer._esg_kyc_cleared_for(self.company))
        with self.assertRaises(UserError):
            order.action_confirm()
        self.assertNotEqual(order.state, 'sale')

    def test_confirmation_is_blocked_for_every_route_into_sale(self):
        """Direct/internal confirmation remains guarded after clearance changes."""
        self._clear(self.customer)
        order = self._order(self.customer)
        self.assertTrue(hasattr(order, '_esg_kyc_check_confirmation'))
        latest = self.customer._esg_kyc_company_requests(self.company).sorted('id')[-1]
        latest.with_context(esg_kyc_flow=_KYC_FLOW_TOKEN).write({'state': 'draft'})
        self.customer.invalidate_recordset()
        with self.assertRaises(UserError):
            order._esg_kyc_check_confirmation()

    def test_gate_disabled_lets_an_unverified_customer_through(self):
        """With the gate off the condition must not fire - that switch is how a
        company opts in, and turning it on is the deliberate act."""
        self.company.esg_kyc_gate_enabled = False
        order = self._order(self.customer)
        order.action_confirm()
        self.assertEqual(order.state, 'sale')
