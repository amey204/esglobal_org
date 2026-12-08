from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestCompanyWise(TransactionCase):
    """Company-driven behavior matches the manager artifact's per-company switcher: each
    company has its own Service Lines and its own document-number code, both configured on
    res.company / esg.crm.service.line - never a hardcoded company-to-value mapping in code.
    """

    def setUp(self):
        super().setUp()
        self.company_a = self.env.company
        self.company_a.esg_prequote_enabled = False
        if 'esg_kyc_gate_enabled' in self.company_a._fields:
            self.company_a.esg_kyc_gate_enabled = False
        self.company_b = self.env['res.company'].create({'name': 'Company-wise test company B'})
        self.env['dynamic.approval.config'].search(
            [('model_name', '=', 'sale.order'), ('company_id', 'in', (self.company_a | self.company_b).ids)]
        ).write({'active': False})
        self.user = self.env['res.users'].create({
            'name': 'Company-wise test user', 'login': 'company_wise_test_user',
            'company_id': self.company_a.id,
            'company_ids': [fields.Command.set((self.company_a | self.company_b).ids)],
            'group_ids': [fields.Command.set([self.env.ref('sales_team.group_sale_salesman_all_leads').id])],
        })
        self.partner = self.env['res.partner'].create({'name': 'Company-wise test customer'})

    def lead(self, company, **values):
        data = {
            'name': 'Company-wise test opportunity', 'type': 'opportunity', 'team_id': False,
            'partner_id': self.partner.id, 'company_id': company.id, 'user_id': self.user.id,
            'service_type': 'manpower', 'esg_scope': 'Scope for company-wise tests',
        }
        data.update(values)
        return self.env['crm.lead'].create(data)

    def test_enquiry_number_plain_when_company_code_blank(self):
        self.assertFalse(self.company_a.esg_company_code)
        lead = self.lead(self.company_a)
        lead.action_esg_start_prequote()
        self.assertRegex(lead.esg_enquiry_number, r'^ENQ/\d{4}/\d+$')

    def test_enquiry_number_includes_company_code_when_configured(self):
        self.company_b.esg_company_code = 'ESGTEST'
        self.company_b.esg_prequote_enabled = False
        lead = self.lead(self.company_b)
        lead.action_esg_start_prequote()
        self.assertRegex(lead.esg_enquiry_number, r'^ENQ/ESGTEST/\d{4}/\d+$')

    def test_prefix_document_number_helper_is_generic(self):
        self.company_a.esg_company_code = 'ABC'
        self.assertEqual(self.company_a._esg_prefix_document_number('JOB/2026/00042'), 'JOB/ABC/2026/00042')
        self.assertFalse(self.company_a._esg_prefix_document_number(False))
        self.company_a.esg_company_code = False
        self.assertEqual(self.company_a._esg_prefix_document_number('JOB/2026/00042'), 'JOB/2026/00042')

    def test_service_line_restricted_to_its_own_companies(self):
        restricted_line = self.env['esg.crm.service.line'].create({
            'name': 'Company-wise restricted line', 'company_ids': [fields.Command.set(self.company_b.ids)],
        })
        lead_a = self.lead(self.company_a)
        with self.assertRaises(ValidationError):
            lead_a.esg_service_line = restricted_line.id
        lead_b = self.lead(self.company_b)
        lead_b.esg_service_line = restricted_line.id
        self.assertEqual(lead_b.esg_service_line, restricted_line)

    def test_service_line_with_no_company_restriction_is_universal(self):
        universal_line = self.env['esg.crm.service.line'].create({'name': 'Company-wise universal line'})
        for company in (self.company_a, self.company_b):
            lead = self.lead(company)
            lead.esg_service_line = universal_line.id
            self.assertEqual(lead.esg_service_line, universal_line)

    def test_changing_lead_company_into_a_restricted_line_is_blocked(self):
        restricted_line = self.env['esg.crm.service.line'].create({
            'name': 'Company-wise restricted line 2', 'company_ids': [fields.Command.set(self.company_a.ids)],
        })
        lead = self.lead(self.company_a)
        lead.esg_service_line = restricted_line.id
        with self.assertRaises(ValidationError):
            lead.company_id = self.company_b.id
