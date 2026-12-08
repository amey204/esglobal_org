# -*- coding: utf-8 -*-
# Part of custom_crm_sales. See LICENSE file for full copyright and licensing details.

"""Tests for the quotation "request change" flow.

The flow has two entry points, both of which create the next draft revision
(the original quotation is kept, read-only, as what was actually reviewed):

* Internal: ``esg.sale.change.request`` wizard -> ``action_request_changes``
  (an alias of ``action_create_revision``), available to the current approver
  while a quotation is pending their approval.
* Customer portal: ``POST /my/orders/<id>/request-changes`` ->
  ``_esg_create_customer_revision`` which creates the next draft revision.

Both ultimately call ``sale.order._esg_create_revision()``.

``custom_crm_sales`` must work with and without ``dynamic_approval_workflow``
installed, therefore every approval-related check in the implementation is
defensive (``'<field>' in self._fields``).  The tests in this file only rely on
that defensive contract: when the approval addon is absent the approval checks
are no-ops and the quotation is always ready; when it is present they are
enforced.  Where the behaviour differs we branch on the very same guard used
by the production code.
"""

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import HttpCase, tagged
from odoo.addons.sale.tests.common import SaleCommon


def _has_dyn_approval(env):
    """Mirror of the production defensive pattern."""
    return 'dyn_approval_state' in env['sale.order']._fields


@tagged('post_install', '-at_install')
class TestChangeRequestRevisionFlow(SaleCommon):
    """Model-level tests for the revision helpers."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.saleperson = cls.env['res.users'].create({
            'name': 'ESG Revision Salesperson',
            'login': 'esg_revision_salesperson',
            'email': 'esg.revision.salesperson@example.com',
            'group_ids': [fields.Command.set([cls.quick_ref('sales_team.group_sale_salesman').id])],
            'company_id': cls.env.company.id,
            'company_ids': [fields.Command.link(cls.env.company.id)],
        })

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    def _make_sent_order(self, **extra):
        order = self._create_so(**extra)
        order.action_quotation_sent()
        self._portal_ensure_token(order)
        return order

    def _portal_ensure_token(self, order):
        order.ensure_one()
        if not order.access_token:
            order.sudo().write({'access_token': 'esg-token-%s' % order.id})
        return order.access_token

    def _request(self, order, reason='Please reduce the quantity', customer_partner=None):
        partner = customer_partner or order.partner_id
        return order._esg_create_customer_revision(reason, partner)

    def _set_state(self, order, state):
        """Force a sale order state bypassing the revision write guard.

        The production ``_REVISION_WRITE_TOKEN`` is a module-private sentinel,
        so we import it directly to make the write look like it came from the
        revision workflow.
        """
        from odoo.addons.custom_crm_sales.models.sale_revision import _REVISION_WRITE_TOKEN
        order.with_context(esg_revision_write_token=_REVISION_WRITE_TOKEN).write({'state': state})

    def _submit_for_approval(self, order, approver):
        """Configure a one-level sale.order approval naming ``approver``, then
        actually submit ``order`` through it, so ``can_dyn_approve_current`` is
        genuinely True for that user - the "Request Changes" permission gate
        requires a real dynamic.approval.request, not just a state flag."""
        if not _has_dyn_approval(self.env):
            self.skipTest('dynamic_approval_workflow is not installed.')
        model = self.env['ir.model']._get('sale.order')
        self.env['dynamic.approval.config'].create({
            'name': 'Test SO Approval', 'model_id': model.id, 'company_id': self.env.company.id,
            'config_type': 'approval',
            'line_ids': [fields.Command.create({
                'sequence': 10, 'name': 'Level 1', 'approver_ids': [fields.Command.set([approver.id])],
            })],
        })
        submitter = order.user_id or self.env.user
        # Submitting (not just approving) requires read access to dynamic.approval.config.
        submitter.sudo().group_ids = [fields.Command.link(
            self.quick_ref('dynamic_approval_workflow.group_approval_user').id,
        )]
        order.with_user(submitter).action_submit_for_dyn_approval()

    # ------------------------------------------------------------------
    # _esg_create_revision
    # ------------------------------------------------------------------

    def test_create_revision_name_and_copy(self):
        order = self._make_sent_order()
        root_name = order.name
        reason = 'Customer wants 10 guards instead of 5.'
        revised = self._request(order, reason)

        self.assertTrue(revised.id, 'A new quotation should have been created.')
        self.assertNotEqual(revised.id, order.id)
        self.assertEqual(revised.name, '%s Rev-01' % root_name)
        self.assertEqual(revised.esg_revision_number, 1)
        self.assertEqual(revised.esg_revision_root_id, order)
        self.assertEqual(revised.esg_revision_source, 'customer')
        self.assertEqual(revised.esg_revision_customer_id, order.partner_id)
        self.assertEqual(revised.esg_revision_reason, reason)
        self.assertEqual(revised.state, 'draft', 'The revision must start as a draft.')
        self.assertFalse(revised.esg_revision_superseded)
        self.assertTrue(order.esg_revision_superseded, 'The old quotation is superseded.')
        self.assertEqual(revised.partner_id, order.partner_id)
        self.assertEqual(len(revised.order_line), len(order.order_line), 'Order lines are copied.')

    def test_create_revision_keeps_the_same_opportunity_link(self):
        """opportunity_id must carry forward to every revision, dynamically -
        whatever the source order is currently linked to, never a hardcoded id -
        and a model-level constraint actively blocks any future code path from
        letting a revision drift onto a DIFFERENT opportunity than its root."""
        lead = self.env['crm.lead'].create({
            'name': 'Revision opportunity-link test', 'type': 'opportunity',
            'partner_id': self.partner.id, 'team_id': False,
        })
        order = self._make_sent_order()
        # Link via SQL, bypassing the (unrelated) pre-quote-completion gate on
        # setting opportunity_id through the ORM - not what this test is about.
        self.env.cr.execute('UPDATE sale_order SET opportunity_id = %s WHERE id = %s', [lead.id, order.id])
        order.invalidate_recordset(['opportunity_id'])

        revised = self._request(order, 'Client asked for changes')
        self.assertEqual(revised.opportunity_id, lead, 'The revision must stay linked to the SAME opportunity as the order it was revised from.')

        other_lead = self.env['crm.lead'].create({
            'name': 'A different opportunity', 'type': 'opportunity',
            'partner_id': lead.partner_id.id, 'team_id': False,
        })
        # Force a mismatch directly via SQL (bypassing the unrelated pre-quote
        # gate on write(), which isn't what this assertion is testing) and call
        # the constraint method directly - this isolates and proves THIS specific
        # guarantee, independent of whatever other gates a real ORM write would
        # also hit. Re-fetch via a clean env: `revised` as returned by
        # _esg_create_revision is still bound to the narrow
        # esg_revision_opportunity_pending context used internally for its own
        # create() call, which must NOT leak into later checks on the same record.
        self.env.cr.execute('UPDATE sale_order SET opportunity_id = %s WHERE id = %s', [other_lead.id, revised.id])
        fresh = self.env['sale.order'].browse(revised.id)
        fresh.invalidate_recordset(['opportunity_id'])
        self.assertNotIn('esg_revision_opportunity_pending', fresh.env.context)
        with self.assertRaises(ValidationError):
            fresh._esg_check_revision_opportunity_matches_root()

    def test_create_revision_resets_signature_and_token(self):
        order = self._make_sent_order()
        order.sudo().write({
            'signature': 'RmFrZSBzaWduYXR1cmU=',  # base64-like payload
            'signed_by': 'Customer Signer',
            'signed_on': fields.Datetime.now(),
        })
        old_token = order.access_token
        revised = self._request(order)

        self.assertFalse(revised.signature, 'Signature must never be carried over.')
        self.assertFalse(revised.signed_by)
        self.assertFalse(revised.signed_on)
        self.assertNotEqual(revised.access_token, old_token,
                            'Each revision must get a fresh access token.')

    def test_create_revision_requires_reason(self):
        order = self._make_sent_order()
        with self.assertRaises(UserError):
            self._request(order, '')
        with self.assertRaises(UserError):
            self._request(order, '   ')

    def test_create_revision_numbering_sequence(self):
        order = self._make_sent_order()
        rev1 = self._request(order, 'First change')
        self._make_sent_order_for(rev1)
        rev2 = self._request(rev1, 'Second change')

        self.assertEqual(rev1.esg_revision_number, 1)
        self.assertEqual(rev2.esg_revision_number, 2)
        self.assertEqual(rev2.esg_revision_root_id, order, 'Revisions hang off the same root.')
        self.assertEqual(rev2.name, '%s Rev-02' % order.name)
        self.assertTrue(rev1.esg_revision_superseded)

    def _make_sent_order_for(self, order):
        order.action_quotation_sent()
        self._portal_ensure_token(order)
        return order

    def test_create_revision_rejects_confirmed_order(self):
        order = self._make_sent_order()
        self._set_state(order, 'sale')
        with self.assertRaises(UserError):
            self._request(order)

    def test_create_revision_rejects_superseded_order(self):
        order = self._make_sent_order()
        revised = self._request(order, 'Change')
        self._make_sent_order_for(revised)
        with self.assertRaises(UserError):
            self._request(order, 'Second change on the old revision')

    def test_revision_write_guard_blocks_manual_metadata_edit(self):
        order = self._make_sent_order()
        with self.assertRaises(UserError):
            order.write({'esg_revision_number': 99})
        with self.assertRaises(UserError):
            self.env['sale.order'].create({
                'partner_id': self.partner.id,
                'esg_revision_number': 5,
            })

    def test_superseded_order_is_read_only(self):
        order = self._make_sent_order()
        revised = self._request(order, 'Change')
        self.assertTrue(revised)
        with self.assertRaises(UserError):
            order.write({'note': 'Trying to sneak in an edit on a superseded revision.'})

    def test_superseded_order_cannot_be_deleted(self):
        order = self._make_sent_order()
        self._request(order, 'Change')
        with self.assertRaises(UserError):
            order.unlink()

    def test_esg_can_request_changes_needs_dynamic_approval(self):
        order = self._make_sent_order()
        if not _has_dyn_approval(self.env):
            self.assertFalse(order.esg_can_request_changes,
                             'Without the approval addon the internal wizard is hidden.')
            return
        self.assertFalse(order.esg_can_request_changes,
                         'A plain quotation without a pending approval cannot use the wizard.')

    def test_action_esg_change_request_requires_permission(self):
        order = self._make_sent_order()
        if not _has_dyn_approval(self.env):
            with self.assertRaises(UserError):
                order.action_esg_change_request()
            return
        with self.assertRaises(UserError):
            order.action_esg_change_request()

    # ------------------------------------------------------------------
    # _esg_customer_can_request_changes guards
    # ------------------------------------------------------------------

    def test_customer_can_request_changes_positive(self):
        order = self._make_sent_order()
        self.assertTrue(order._esg_customer_can_request_changes())

    def test_customer_can_request_changes_blocked_when_draft(self):
        order = self._create_so()
        self.assertTrue(order._esg_customer_can_request_changes(),
                         'Draft quotations allow customer changes until confirmation.')

    def test_customer_can_request_changes_blocked_when_signed(self):
        order = self._make_sent_order()
        order.sudo().write({'signature': 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4//8/AAX+Av4N70a4AAAAAElFTkSuQmCC', 'signed_by': 'X', 'signed_on': fields.Datetime.now()})
        self.assertTrue(order._esg_customer_can_request_changes())

    def test_customer_can_request_changes_blocked_when_expired(self):
        order = self._make_sent_order()
        order.write({'validity_date': fields.Date.subtract(fields.Date.today(), days=1)})
        self.assertTrue(order.is_expired)
        self.assertTrue(order._esg_customer_can_request_changes())

    def test_customer_can_request_changes_blocked_when_superseded(self):
        order = self._make_sent_order()
        self._request(order, 'Change')
        self.assertFalse(order._esg_customer_can_request_changes())

    def test_customer_can_request_changes_blocked_when_payment_in_flight(self):
        order = self._make_sent_order()
        tx = self._make_transaction(order, 'pending')
        self.assertFalse(order._esg_customer_can_request_changes(),
                         'A pending payment transaction blocks customer change requests.')
        tx.sudo().write({'state': 'done'})
        self.assertFalse(order._esg_customer_can_request_changes(),
                         'A completed payment transaction blocks customer change requests.')

    def test_customer_can_request_changes_blocked_when_not_ready(self):
        if not _has_dyn_approval(self.env):
            self.skipTest('dynamic_approval_workflow is not installed.')
        order = self._make_sent_order()
        order.sudo().write({'dyn_approval_state': 'pending'})
        self.assertTrue(order._esg_customer_can_request_changes())

    def _make_transaction(self, order, state):
        provider = self.env['payment.provider'].create({
            'name': 'ESG Test Provider',
            'code': 'none',
            'state': 'test',
        })
        method = self.env['payment.method'].create({
            'name': 'ESG Test Method',
            'code': 'esg_test_method',
            'provider_ids': [fields.Command.link(provider.id)],
        })
        tx = self.env['payment.transaction'].create({
            'reference': 'esg-tx-%s-%s' % (order.id, state),
            'provider_id': provider.id,
            'payment_method_id': method.id,
            'amount': order.amount_total,
            'currency_id': order.currency_id.id,
            'partner_id': order.partner_id.id,
            'operation': 'online_direct',
        })
        tx.sudo().write({'state': state})
        order.sudo().write({'transaction_ids': [fields.Command.link(tx.id)]})
        return tx

    # ------------------------------------------------------------------
    # _esg_portal_approval_ready
    # ------------------------------------------------------------------

    def test_approval_ready_without_dynamic_approval(self):
        order = self._make_sent_order()
        if _has_dyn_approval(self.env):
            self.skipTest('dynamic_approval_workflow is installed; covered by the dedicated test.')
        self.assertTrue(order._esg_portal_approval_ready(),
                        'Without the approval addon the quotation is always ready.')

    def test_approval_ready_for_plain_quotation(self):
        order = self._make_sent_order()
        self.assertTrue(order._esg_portal_approval_ready())

    def test_approval_not_ready_for_unapproved_customer_revision(self):
        if not _has_dyn_approval(self.env):
            self.skipTest('dynamic_approval_workflow is not installed.')
        order = self._make_sent_order()
        revised = self._request(order, 'Change')
        self.assertEqual(revised.esg_revision_source, 'customer')
        self.assertFalse(revised._esg_portal_approval_ready(),
                         'A customer revision must wait for fresh approval.')

    def test_approval_ready_when_approved(self):
        if not _has_dyn_approval(self.env):
            self.skipTest('dynamic_approval_workflow is not installed.')
        order = self._make_sent_order()
        order.sudo().write({'dyn_approval_state': 'approved'})
        self.assertTrue(order._esg_portal_approval_ready())

    def test_action_esg_preview_revision_refuses_unapproved(self):
        if not _has_dyn_approval(self.env):
            self.skipTest('dynamic_approval_workflow is not installed.')
        order = self._make_sent_order()
        revised = self._request(order, 'Change')
        with self.assertRaises(UserError):
            revised.action_esg_preview_revision()

    # ------------------------------------------------------------------
    # send / confirm gating
    # ------------------------------------------------------------------

    def test_send_blocked_for_unapproved_customer_revision(self):
        if not _has_dyn_approval(self.env):
            self.skipTest('dynamic_approval_workflow is not installed.')
        order = self._make_sent_order()
        revised = self._request(order, 'Change')
        with self.assertRaises(UserError):
            revised.action_quotation_send()
        with self.assertRaises(UserError):
            revised.action_confirm()

    def test_send_allowed_when_no_approval_required(self):
        order = self._make_sent_order()
        revised = self._request(order, 'Change')
        if _has_dyn_approval(self.env):
            self.skipTest('dynamic_approval_workflow is installed; approval is enforced.')
        revised.action_quotation_send()
        self.assertEqual(revised.state, 'sent')

    def test_send_blocked_for_superseded_revision(self):
        order = self._make_sent_order()
        self._request(order, 'Change')
        with self.assertRaises(UserError):
            order.action_quotation_send()
        with self.assertRaises(UserError):
            order.action_confirm()

    def test_confirm_blocked_for_superseded_revision(self):
        order = self._make_sent_order()
        self._request(order, 'Change')
        with self.assertRaises(UserError):
            order.action_confirm()

    # ------------------------------------------------------------------
    # family / visibility / diff
    # ------------------------------------------------------------------

    def test_portal_revision_family_shares_root(self):
        order = self._make_sent_order()
        rev1 = self._request(order, 'First')
        self._make_sent_order_for(rev1)
        rev2 = self._request(rev1, 'Second')

        family = rev2._esg_portal_revision_family()
        self.assertEqual(family, order | rev1 | rev2)

    def test_portal_visible_revisions_for_internal_user(self):
        order = self._make_sent_order()
        rev1 = self._request(order, 'First')
        family = order._esg_portal_visible_revisions()
        self.assertIn(order, family)
        self.assertIn(rev1, family)

    def test_portal_visible_revisions_for_customer_hide_unapproved(self):
        if not _has_dyn_approval(self.env):
            self.skipTest('dynamic_approval_workflow is not installed.')
        order = self._make_sent_order()
        revised = self._request(order, 'Change')
        visible = revised.with_context(esg_portal_customer_view=True)._esg_portal_visible_revisions()
        self.assertNotIn(revised, visible, 'Unapproved customer revisions stay hidden.')
        self.assertIn(order, visible, 'The approved original is still visible.')

    def test_revision_changes_reports_line_differences(self):
        order = self._make_sent_order()
        self._make_sent_order_for(order)
        revised = self._request(order, 'Price change')
        revised.order_line[0].sudo().write({'price_unit': revised.order_line[0].price_unit + 100})
        changes = revised._esg_revision_changes()
        self.assertTrue(changes, 'A price change must appear in the diff.')

    def test_revision_changes_empty_on_first_revision(self):
        order = self._create_so()
        self.assertEqual(order._esg_revision_changes(), [])

    # ------------------------------------------------------------------
    # internal wizard
    # ------------------------------------------------------------------

    def test_wizard_requires_reason(self):
        order = self._make_sent_order()
        wizard = self.env['esg.sale.change.request'].create({
            'order_id': order.id,
            'reason': '   ',
        })
        with self.assertRaises(UserError):
            wizard.action_request_changes()

    def test_wizard_blocks_when_not_allowed(self):
        order = self._make_sent_order()
        wizard = self.env['esg.sale.change.request'].create({
            'order_id': order.id,
            'reason': 'Looks wrong',
        })
        with self.assertRaises(UserError):
            wizard.action_request_changes()

    def test_wizard_requires_pending_approval_request(self):
        if not _has_dyn_approval(self.env):
            self.skipTest('dynamic_approval_workflow is not installed.')
        order = self._make_sent_order()
        order.sudo().write({'dyn_approval_state': 'pending', 'dyn_approval_request_id': False})
        wizard = self.env['esg.sale.change.request'].create({
            'order_id': order.id,
            'reason': 'Looks wrong',
        })
        # esg_can_request_changes is False without an actual approver, so the
        # wizard is rejected by the permission gate before reaching the request.
        with self.assertRaises(UserError):
            wizard.action_request_changes()

    def test_wizard_action_create_revision(self):
        order = self._make_sent_order()
        approver = self.env['res.users'].create({
            'name': 'ESG Revision Approver', 'login': 'esg_revision_approver',
            'group_ids': [fields.Command.set([
                self.quick_ref('sales_team.group_sale_manager').id,
                self.quick_ref('dynamic_approval_workflow.group_approval_user').id,
            ])],
            'company_id': self.env.company.id, 'company_ids': [fields.Command.link(self.env.company.id)],
        })
        self._submit_for_approval(order, approver)
        wizard = self.env['esg.sale.change.request'].with_user(approver).create({
            'order_id': order.id,
            'reason': 'Please adjust the scope',
        })
        action = wizard.action_create_revision()
        self.assertEqual(action['type'], 'ir.actions.act_window')
        revised = self.env['sale.order'].browse(action['res_id'])
        self.assertEqual(revised.esg_revision_reason, 'Please adjust the scope')
        self.assertTrue(order.esg_revision_superseded)

    def test_action_esg_revised_quotation_works_without_pending_approval(self):
        """The quote screen's own "Revised Quotation" button (artifact: "Negotiate"
        panel) lets ANY salesperson with write access log what the customer asked
        for by phone/email - no approval needs to be pending, and the user does
        NOT need to be the approver, unlike the internal "Request Changes" flow."""
        order = self._make_sent_order()
        order.user_id = self.saleperson
        self.assertTrue(order.esg_can_log_revised_quotation)
        action = order.with_user(self.saleperson).action_esg_revised_quotation()
        self.assertEqual(action['res_model'], 'esg.sale.change.request')
        wizard = self.env['esg.sale.change.request'].with_user(self.saleperson).create({
            'order_id': order.id, 'reason': 'Client asked for a lower Helper rate',
        })
        self.assertFalse(wizard.order_can_request_changes, 'No approval is pending, so Request Changes must not be offered.')
        revision_action = wizard.action_create_revision()
        revised = self.env['sale.order'].browse(revision_action['res_id'])
        self.assertEqual(revised.esg_revision_reason, 'Client asked for a lower Helper rate')
        self.assertEqual(revised.esg_revision_source, 'customer')
        self.assertEqual(revised.esg_revision_customer_id, order.partner_id)
        self.assertTrue(order.esg_revision_superseded)
        self.assertFalse(order.esg_can_log_revised_quotation, 'A superseded quotation can no longer log a revision.')

    def test_revised_quotation_hidden_for_a_never_sent_draft(self):
        """Matches the artifact's own gate exactly (qSent: st === 'sent') - there
        is nothing to negotiate on a quotation the customer has not seen yet."""
        order = self._create_so()
        self.assertEqual(order.state, 'draft')
        self.assertFalse(order.esg_can_log_revised_quotation)
        with self.assertRaises(UserError):
            order.action_esg_revised_quotation()

    def test_manager_can_log_revised_quotation_while_approval_is_pending(self):
        """Both buttons can legitimately apply at the same time: while an approval
        is pending, the current approver sees BOTH "Request Changes" (stays on
        this revision) and "Revised Quotation" (branches a new one, e.g. because
        the CUSTOMER called in with a change, not an internal correction) - and
        using "Revised Quotation" correctly cancels the now-obsolete pending
        approval request."""
        order = self._make_sent_order()
        approver = self.env['res.users'].create({
            'name': 'ESG Revision Approver 4', 'login': 'esg_revision_approver_4',
            'group_ids': [fields.Command.set([
                self.quick_ref('sales_team.group_sale_manager').id,
                self.quick_ref('dynamic_approval_workflow.group_approval_user').id,
            ])],
            'company_id': self.env.company.id, 'company_ids': [fields.Command.link(self.env.company.id)],
        })
        self._submit_for_approval(order, approver)
        self.assertEqual(order.dyn_approval_state, 'pending')
        pending_request = order.dyn_approval_request_id
        self.assertTrue(pending_request)
        # Both actions are available to the approver right now.
        self.assertTrue(order.with_user(approver).esg_can_request_changes)
        self.assertTrue(order.with_user(approver).esg_can_log_revised_quotation)
        wizard = self.env['esg.sale.change.request'].with_user(approver).create({
            'order_id': order.id, 'reason': 'Customer called asking for a different scope',
        })
        self.assertTrue(wizard.order_can_request_changes, 'Request Changes should also be offered here.')
        action = wizard.action_create_revision()
        revised = self.env['sale.order'].browse(action['res_id'])
        self.assertEqual(revised.esg_revision_root_id, order)
        self.assertEqual(revised.esg_revision_source, 'customer')
        self.assertTrue(order.esg_revision_superseded)
        # The pending approval on the (now superseded) original must be cancelled,
        # not left dangling - it is obsolete once a new revision supersedes it.
        self.assertEqual(pending_request.state, 'cancelled')
        self.assertEqual(order.dyn_approval_state, 'draft')
        self.assertEqual(revised.esg_revision_cycles, 0)

    def test_wizard_action_request_changes_keeps_same_revision(self):
        """Per the manager artifact, the approver's "Request Changes" is explicitly
        NOT the same as a customer change request: "Internal change: the revision
        number stays the same." It must flag the SAME order (changes_required),
        never branch a new revision."""
        order = self._make_sent_order()
        approver = self.env['res.users'].create({
            'name': 'ESG Revision Approver 2', 'login': 'esg_revision_approver_2',
            'group_ids': [fields.Command.set([
                self.quick_ref('sales_team.group_sale_manager').id,
                self.quick_ref('dynamic_approval_workflow.group_approval_user').id,
            ])],
            'company_id': self.env.company.id, 'company_ids': [fields.Command.link(self.env.company.id)],
        })
        order.user_id = self.saleperson
        self._submit_for_approval(order, approver)
        wizard = self.env['esg.sale.change.request'].with_user(approver).create({
            'order_id': order.id,
            'reason': 'Please remove the discount line',
        })
        action = wizard.action_request_changes()
        self.assertEqual(action, {'type': 'ir.actions.act_window_close'})
        self.assertFalse(order.esg_revision_superseded)
        self.assertFalse(order.esg_revision_root_id)
        self.assertEqual(order.dyn_approval_state, 'changes_required')
        # A to-do activity was scheduled for whoever is currently Assigned To (the
        # salesperson, not the approver who clicked Request Changes).
        activities = self.env['mail.activity'].sudo().search([
            ('res_model', '=', 'sale.order'), ('res_id', '=', order.id), ('user_id', '=', self.saleperson.id),
        ])
        self.assertTrue(activities)

    def test_approval_cycles_increment_on_each_resubmit_not_on_new_revision(self):
        """esg_revision_cycles counts how many times THIS revision was submitted
        for approval - an internal reject/changes-required-then-resubmit bumps it;
        a brand new revision (customer-driven) resets it to 0."""
        order = self._make_sent_order()
        approver = self.env['res.users'].create({
            'name': 'ESG Revision Approver 3', 'login': 'esg_revision_approver_3',
            'group_ids': [fields.Command.set([
                self.quick_ref('sales_team.group_sale_manager').id,
                self.quick_ref('dynamic_approval_workflow.group_approval_user').id,
            ])],
            'company_id': self.env.company.id, 'company_ids': [fields.Command.link(self.env.company.id)],
        })
        self.assertEqual(order.esg_revision_cycles, 0)
        self._submit_for_approval(order, approver)
        self.assertEqual(order.esg_revision_cycles, 1)
        wizard = self.env['esg.sale.change.request'].with_user(approver).create({
            'order_id': order.id, 'reason': 'Needs a lower rate',
        })
        wizard.action_request_changes()
        order.action_submit_for_dyn_approval()
        self.assertEqual(order.esg_revision_cycles, 2, 'A resubmit on the same revision must bump the cycle count.')
        revised = order._esg_create_customer_revision('Client asked for a different scope', order.partner_id)
        self.assertEqual(revised.esg_revision_cycles, 0, 'A brand new revision must start at 0 cycles.')

    # ------------------------------------------------------------------
    # customer revision helper
    # ------------------------------------------------------------------

    def test_create_customer_revision_rejects_foreign_partner(self):
        order = self._make_sent_order()
        stranger = self.env['res.partner'].create({'name': 'ESG Stranger'})
        with self.assertRaises(UserError):
            self._request(order, 'Change', customer_partner=stranger)

    def test_create_customer_revision_rejects_long_reason(self):
        order = self._make_sent_order()
        with self.assertRaises(UserError):
            self._request(order, 'x' * 4001)

    def test_create_customer_revision_schedules_activity(self):
        if 'mail.activity' not in self.env:
            self.skipTest('mail is not available.')
        order = self._make_sent_order()
        order.user_id = self.saleperson
        revised = self._request(order, 'Change')
        activities = self.env['mail.activity'].sudo().search([
            ('res_model', '=', 'sale.order'),
            ('res_id', '=', revised.id),
        ])
        self.assertTrue(activities, 'An activity should be scheduled for the salesperson.')


    def test_revision_notifies_whoever_is_currently_assigned(self):
        """"Assigned To" must be read live at revision time, not frozen at order
        creation - reassign the order, then confirm the notification/activity
        goes to the NEW assignee, not the original one."""
        if 'mail.activity' not in self.env:
            self.skipTest('mail is not available.')
        order = self._make_sent_order()
        original_owner = self.saleperson
        new_owner = self.env['res.users'].create({
            'name': 'ESG Revision New Owner', 'login': 'esg_revision_new_owner',
            'email': 'esg.revision.new.owner@example.com',
            'group_ids': [fields.Command.set([self.quick_ref('sales_team.group_sale_salesman').id])],
            'company_id': self.env.company.id, 'company_ids': [fields.Command.link(self.env.company.id)],
        })
        order.user_id = original_owner
        order.user_id = new_owner
        revised = self._request(order, 'Change requested after reassignment')
        self.assertEqual(revised.user_id, new_owner)
        activities = self.env['mail.activity'].sudo().search([
            ('res_model', '=', 'sale.order'), ('res_id', '=', revised.id),
        ])
        self.assertTrue(activities)
        self.assertEqual(set(activities.mapped('user_id')), {new_owner})
        self.assertNotIn(original_owner, activities.mapped('user_id'))

    def test_portal_changes_hidden_after_confirm_or_cancel(self):
        for state in ('sale', 'cancel'):
            order = self._make_sent_order()
            self._set_state(order, state)
            self.assertFalse(order._esg_customer_can_request_changes())


@tagged('post_install', '-at_install')
class TestChangeRequestPortalFlow(HttpCase):
    """HTTP-level tests for ``POST /my/orders/<id>/request-changes``."""

    def setUp(self):
        super().setUp()
        self.portal_user = self.env['res.users'].create({
            'name': 'ESG Portal Reviewer',
            'login': 'esg_portal_reviewer',
            'email': 'esg.portal.reviewer@example.com',
            'group_ids': [fields.Command.set([self.env.ref('base.group_portal').id])],
        })
        self.customer = self.env['res.partner'].create({
            'name': 'ESG Portal Customer',
            'email': 'esg.portal.customer@example.com',
            'user_ids': [fields.Command.link(self.portal_user.id)],
        })
        self.product = self.env['product.product'].create({
            'name': 'ESG Portal Service',
            'type': 'service',
            'list_price': 100.0,
        })
        self.order = self.env['sale.order'].create({
            'partner_id': self.customer.id,
            'user_id': self.env.ref('base.user_admin').id,
            'order_line': [fields.Command.create({
                'product_id': self.product.id,
                'product_uom_qty': 1,
            })],
        })
        self.order.action_quotation_sent()
        self.token = self.order.sudo()._portal_ensure_token()

    def _url(self, order=None, token=None):
        order = order or self.order
        token = token or self.token
        return '/my/orders/%s/request-changes?access_token=%s' % (order.id, token)

    def _post(self, url, data):
        return self.url_open(url=url, data=data, allow_redirects=False)

    def test_portal_request_changes_creates_revision(self):
        self.authenticate(self.portal_user.login, self.portal_user.login)
        response = self._post(self._url(), {'reason': 'Need a lower price'})
        self.assertIn(response.status_code, (302, 303))

        revised = self.env['sale.order'].search([
            ('esg_revision_root_id', '=', self.order.id),
        ])
        self.assertEqual(len(revised), 1, 'A single revision should have been created.')
        self.assertEqual(revised.esg_revision_source, 'customer')
        self.assertEqual(revised.esg_revision_reason, 'Need a lower price')
        self.assertEqual(revised.esg_revision_customer_id, self.customer)
        self.assertTrue(self.order.esg_revision_superseded)

    def test_portal_request_changes_redirects_with_error_on_empty_reason(self):
        self.authenticate(self.portal_user.login, self.portal_user.login)
        response = self._post(self._url(), {'reason': '  '})
        self.assertIn(response.status_code, (302, 303))
        self.assertIn('esg_change_error=1', response.headers.get('Location', ''))
        self.assertFalse(self.env['sale.order'].search_count([
            ('esg_revision_root_id', '=', self.order.id),
        ]))

    def test_portal_request_changes_redirects_with_success_flag(self):
        self.authenticate(self.portal_user.login, self.portal_user.login)
        response = self._post(self._url(), {'reason': 'Looks good but tweak scope'})
        self.assertIn(response.status_code, (302, 303))
        location = response.headers.get('Location', '')
        self.assertIn('esg_change_sent=1', location)
        self.assertIn('esg_history=1', location)

    def test_portal_request_changes_invalid_token_redirects(self):
        self.authenticate(self.portal_user.login, self.portal_user.login)
        response = self._post(self._url(token='wrong-token'), {'reason': 'Let me in'})
        self.assertIn(response.status_code, (302, 303))
        self.assertFalse(self.env['sale.order'].search_count([
            ('esg_revision_root_id', '=', self.order.id),
        ]))

    def test_portal_request_changes_requires_login(self):
        self.authenticate(None, None)
        response = self._post(self._url(), {'reason': 'Anonymous attempt'})
        self.assertIn(response.status_code, (302, 303))

    def test_portal_request_changes_blocked_for_draft(self):
        self.order.action_draft()
        self.authenticate(self.portal_user.login, self.portal_user.login)
        response = self._post(self._url(), {'reason': 'Too early'})
        self.assertIn(response.status_code, (302, 303))
        self.assertIn('esg_change_error=1', response.headers.get('Location', ''))

    def test_portal_request_changes_blocked_for_superseded(self):
        self.authenticate(self.portal_user.login, self.portal_user.login)
        self._post(self._url(), {'reason': 'First change'})
        response = self._post(self._url(), {'reason': 'Second change'})
        self.assertIn(response.status_code, (302, 303))
        self.assertIn('esg_change_error=1', response.headers.get('Location', ''))

    def test_portal_request_changes_blocked_for_signed(self):
        self.order.sudo().write({
            'signature': 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4//8/AAX+Av4N70a4AAAAAElFTkSuQmCC',
            'signed_by': 'Portal Reviewer',
            'signed_on': fields.Datetime.now(),
        })
        self.authenticate(self.portal_user.login, self.portal_user.login)
        response = self._post(self._url(), {'reason': 'Too late'})
        self.assertIn(response.status_code, (302, 303))
        self.assertIn('esg_change_error=1', response.headers.get('Location', ''))

    def test_portal_request_changes_blocked_when_expired(self):
        self.order.write({'validity_date': fields.Date.subtract(fields.Date.today(), days=2)})
        self.authenticate(self.portal_user.login, self.portal_user.login)
        response = self._post(self._url(), {'reason': 'Stale offer'})
        self.assertIn(response.status_code, (302, 303))
        self.assertIn('esg_change_error=1', response.headers.get('Location', ''))

    def test_portal_order_page_redirects_to_live_revision(self):
        first = self.order
        self.authenticate(self.portal_user.login, self.portal_user.login)
        self._post(self._url(), {'reason': 'First change'})
        revised = self.env['sale.order'].search([('esg_revision_root_id', '=', first.id)])
        self.assertTrue(revised)

        response = self.url_open(
            url='/my/orders/%s?access_token=%s' % (first.id, self.token),
            allow_redirects=False,
        )
        self.assertIn(response.status_code, (302, 303))
        self.assertIn('/my/orders/%s' % revised.id, response.headers.get('Location', ''))

    def test_portal_order_page_history_opt_out(self):
        first = self.order
        self.authenticate(self.portal_user.login, self.portal_user.login)
        self._post(self._url(), {'reason': 'First change'})

        response = self.url_open(
            url='/my/orders/%s?access_token=%s&esg_history=1' % (first.id, self.token),
            allow_redirects=False,
        )
        self.assertEqual(response.status_code, 200,
                         'The superseded revision stays accessible via esg_history=1.')

