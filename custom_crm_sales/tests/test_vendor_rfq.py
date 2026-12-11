from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestVendorRfq(TransactionCase):
    def setUp(self):
        super().setUp()
        self.env.company.esg_prequote_enabled = False
        if 'esg_kyc_gate_enabled' in self.env.company._fields:
            self.env.company.esg_kyc_gate_enabled = False
        self.manpower = self.env.ref('custom_crm_sales.service_type_manpower')
        self.partner = self.env['res.partner'].create({'name': 'Vendor RFQ test customer'})
        self.user = self.env['res.users'].create({
            'name': 'Vendor RFQ test user', 'login': 'vendor_rfq_test_user',
            'company_id': self.env.company.id, 'company_ids': [fields.Command.set(self.env.company.ids)],
            'group_ids': [fields.Command.set([self.env.ref('sales_team.group_sale_salesman_all_leads').id])],
        })
        self.contracted_vendor = self.env['res.partner'].create({
            'name': 'Al Masa Trading', 'supplier_rank': 1, 'email': 'sales@almasa.example.com',
        })
        self.rfq_vendor = self.env['res.partner'].create({
            'name': 'Al Futtaim Transport', 'supplier_rank': 1, 'email': 'quotes@alfuttaim.example.com',
        })
        self.component = self.env['product.product'].create({
            'name': 'Transport site <-> camp', 'type': 'service', 'sale_ok': False,
        })
        self.env['product.supplierinfo'].create({
            'partner_id': self.contracted_vendor.id, 'product_tmpl_id': self.component.product_tmpl_id.id,
            'price': 13.6,
        })
        self.product = self.env['product.product'].create({
            'name': 'Vendor RFQ test service', 'type': 'service', 'sale_ok': True, 'list_price': 100,
        })
        self.env['esg.service.bom.line'].create({
            'product_tmpl_id': self.product.product_tmpl_id.id, 'component_id': self.component.id,
            'quantity': 2, 'unit_cost': 10, 'unit_price': 15,
        })

    def lead(self, **values):
        data = {
            'name': 'Vendor RFQ test opportunity', 'type': 'opportunity', 'team_id': False,
            'partner_id': self.partner.id, 'esg_service_type_id': self.manpower.id,
            'user_id': self.user.id, 'esg_scope': 'Scope for vendor RFQ tests',
        }
        data.update(values)
        return self.env['crm.lead'].create(data)

    def boq_line_with_components(self):
        lead = self.lead()
        req = self.env['crm.manpower.requirement'].create({
            'lead_id': lead.id, 'product_id': self.product.id, 'manpower_category': 'Welder', 'quantity': 1,
        })
        return lead, lead.esg_boq_line_ids

    def test_request_quote_fills_contracted_vendor_without_email(self):
        lead = self.lead()
        rfq = self.env['esg.crm.vendor.rfq'].create({
            'lead_id': lead.id, 'component_id': self.component.id, 'quantity': 2,
        })
        self.assertTrue(rfq.name.startswith('VQ/'))
        with patch.object(type(self.env['esg.crm.vendor.rfq']), '_send_rfq_email') as mock_send:
            rfq.action_request_quote(vendor_ids=[self.contracted_vendor.id, self.rfq_vendor.id])
        line_contract = rfq.line_ids.filtered(lambda l: l.vendor_id == self.contracted_vendor)
        line_rfq = rfq.line_ids.filtered(lambda l: l.vendor_id == self.rfq_vendor)
        self.assertEqual(line_contract.source_type, 'contract')
        self.assertEqual(line_contract.status, 'price_list')
        self.assertEqual(line_contract.unit_price, 13.6)
        self.assertEqual(line_rfq.source_type, 'rfq')
        self.assertEqual(line_rfq.status, 'awaiting_reply')
        mock_send.assert_called_once()
        self.assertIn(self.rfq_vendor, mock_send.call_args[0][0])
        self.assertEqual(rfq.state, 'sent')

    def test_record_reply_requires_price_and_rfq_source(self):
        lead = self.lead()
        rfq = self.env['esg.crm.vendor.rfq'].create({'lead_id': lead.id, 'component_id': self.component.id, 'quantity': 1})
        line = self.env['esg.crm.vendor.rfq.line'].create({
            'rfq_id': rfq.id, 'vendor_id': self.rfq_vendor.id, 'source_type': 'rfq', 'status': 'awaiting_reply',
        })
        with self.assertRaises(UserError):
            line.action_record_reply()
        line.unit_price = 14.5
        line.action_record_reply()
        self.assertEqual(line.status, 'replied')

    def test_apply_selected_rate_writes_back_to_boq_components(self):
        lead, boq_line = self.boq_line_with_components()
        rfq = self.env['esg.crm.vendor.rfq'].create({
            'lead_id': lead.id, 'component_id': self.component.id, 'quantity': 2,
        })
        line = self.env['esg.crm.vendor.rfq.line'].create({
            'rfq_id': rfq.id, 'vendor_id': self.rfq_vendor.id, 'source_type': 'rfq',
            'status': 'replied', 'unit_price': 12.0, 'valid_until': fields.Date.today(),
        })
        rfq.selected_line_id = line
        rfq.action_apply_selected_rate()
        component = boq_line.component_line_ids.filtered(lambda c: c.component_id == self.component)
        self.assertEqual(component.unit_cost, 12.0)
        self.assertEqual(component.vendor_id, self.rfq_vendor)
        self.assertEqual(component.rfq_id, rfq)
        self.assertEqual(rfq.state, 'applied')

    def test_apply_selected_rate_requires_recorded_reply(self):
        lead, boq_line = self.boq_line_with_components()
        rfq = self.env['esg.crm.vendor.rfq'].create({'lead_id': lead.id, 'component_id': self.component.id, 'quantity': 1})
        line = self.env['esg.crm.vendor.rfq.line'].create({
            'rfq_id': rfq.id, 'vendor_id': self.rfq_vendor.id, 'source_type': 'rfq', 'status': 'awaiting_reply',
        })
        rfq.selected_line_id = line
        with self.assertRaises(UserError):
            rfq.action_apply_selected_rate()

    def test_apply_selected_rate_refuses_when_nothing_matches(self):
        # A quote for something that is neither a service line nor a component
        # on the deal used to be marked Applied while changing nothing.
        lead = self.lead()
        rfq = self.env['esg.crm.vendor.rfq'].create({'lead_id': lead.id, 'component_id': self.component.id, 'quantity': 1})
        line = self.env['esg.crm.vendor.rfq.line'].create({
            'rfq_id': rfq.id, 'vendor_id': self.rfq_vendor.id, 'source_type': 'rfq',
            'status': 'replied', 'unit_price': 12.0,
        })
        rfq.selected_line_id = line
        with self.assertRaises(UserError):
            rfq.action_apply_selected_rate()
        self.assertNotEqual(rfq.state, 'applied')

    def test_boq_component_split_rfq_creates_and_reuses_request(self):
        lead, boq_line = self.boq_line_with_components()
        component_line = boq_line.component_line_ids.filtered(lambda c: c.component_id == self.component)
        action = component_line.action_request_vendor_quote()
        self.assertTrue(component_line.rfq_requested)
        rfq_id = action['res_id']
        self.assertEqual(len(lead.esg_vendor_rfq_ids), 1)
        # Calling it again for the same component/opportunity reuses the open RFQ.
        action2 = component_line.action_request_vendor_quote()
        self.assertEqual(action2['res_id'], rfq_id)
        self.assertEqual(len(lead.esg_vendor_rfq_ids), 1)

    def test_create_purchase_order_requires_priced_selected_line(self):
        lead = self.lead()
        rfq = self.env['esg.crm.vendor.rfq'].create({'lead_id': lead.id, 'component_id': self.component.id, 'quantity': 1})
        with self.assertRaises(UserError):
            rfq.action_create_purchase_order()
        line = self.env['esg.crm.vendor.rfq.line'].create({
            'rfq_id': rfq.id, 'vendor_id': self.rfq_vendor.id, 'source_type': 'rfq', 'status': 'awaiting_reply',
        })
        rfq.selected_line_id = line
        with self.assertRaises(UserError):
            rfq.action_create_purchase_order()

    def test_create_purchase_order_creates_po_and_is_idempotent(self):
        lead = self.lead()
        rfq = self.env['esg.crm.vendor.rfq'].create({
            'lead_id': lead.id, 'component_id': self.component.id, 'quantity': 3,
            'product_uom_id': self.component.uom_id.id,
        })
        line = self.env['esg.crm.vendor.rfq.line'].create({
            'rfq_id': rfq.id, 'vendor_id': self.rfq_vendor.id, 'source_type': 'rfq',
            'status': 'replied', 'unit_price': 14.5, 'valid_until': fields.Date.today(),
        })
        rfq.selected_line_id = line
        action = rfq.action_create_purchase_order()
        po = self.env['purchase.order'].browse(action['res_id'])
        self.assertEqual(po.partner_id, self.rfq_vendor)
        self.assertEqual(len(po.order_line), 1)
        self.assertEqual(po.order_line.product_id, self.component)
        self.assertEqual(po.order_line.product_qty, 3)
        self.assertEqual(po.order_line.price_unit, 14.5)
        self.assertEqual(line.purchase_order_id, po)
        # Calling it again reopens the same PO instead of creating a second one.
        action2 = rfq.action_create_purchase_order()
        self.assertEqual(action2['res_id'], po.id)
        self.assertEqual(self.env['purchase.order'].search_count([('partner_id', '=', self.rfq_vendor.id)]), 1)

    def test_lead_action_new_vendor_rfq_opens_wizard_scoped_to_lead(self):
        lead = self.lead()
        action = lead.action_esg_new_vendor_rfq()
        self.assertEqual(action['res_model'], 'esg.crm.vendor.rfq')
        self.assertEqual(action['context']['default_lead_id'], lead.id)

    def test_best_price_flag_picks_cheapest_priced_line(self):
        lead = self.lead()
        rfq = self.env['esg.crm.vendor.rfq'].create({'lead_id': lead.id, 'component_id': self.component.id, 'quantity': 1})
        cheap = self.env['esg.crm.vendor.rfq.line'].create({
            'rfq_id': rfq.id, 'vendor_id': self.contracted_vendor.id, 'source_type': 'contract',
            'status': 'price_list', 'unit_price': 10.0,
        })
        expensive = self.env['esg.crm.vendor.rfq.line'].create({
            'rfq_id': rfq.id, 'vendor_id': self.rfq_vendor.id, 'source_type': 'rfq',
            'status': 'replied', 'unit_price': 20.0,
        })
        self.assertTrue(cheap.is_best_price)
        self.assertFalse(expensive.is_best_price)
