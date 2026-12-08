from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, tagged

@tagged('post_install', '-at_install')
class TestServiceCatalog(TransactionCase):
    def setUp(self):
        super().setUp()
        self.env.company.esg_prequote_enabled = False
        if 'esg_kyc_gate_enabled' in self.env.company._fields:
            self.env.company.esg_kyc_gate_enabled = False
        self.manpower = self.env.ref('custom_crm_sales.service_line_manpower')
        self.facility_management = self.env.ref('custom_crm_sales.service_line_facility_management')
        self.camp_services = self.env.ref('custom_crm_sales.service_line_camp_services')
        self.general_services = self.env.ref('custom_crm_sales.service_line_general_services')

    def lead(self, **values):
        data = {'name': 'Service catalog test', 'type': 'opportunity', 'team_id': False}
        data.update(values)
        return self.env['crm.lead'].create(data)

    def test_legacy_codes_are_preserved(self):
        for code in ('manpower','hr_outsourcing','payroll','interim','recruitment','other','facility_management','camp_services','general_services'):
            lead = self.lead(service_type=code)
            self.assertEqual(lead.service_type, code)
            self.assertEqual(lead.esg_service_type_id.workflow_code, code)
            self.assertEqual(lead.esg_service_line, lead.esg_service_type_id.service_line)

    def test_master_type_sets_line_and_legacy_workflow(self):
        item = self.env.ref('custom_crm_sales.service_type_fm_soft')
        lead = self.lead(esg_service_type_id=item.id)
        self.assertEqual(lead.esg_service_line, self.facility_management)
        self.assertEqual(lead.service_type, 'facility_management')
        self.assertEqual(lead.esg_service_type_id, item)

    def test_cross_line_type_is_rejected(self):
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.lead(esg_service_line=self.manpower.id, esg_service_type_id=self.env.ref('custom_crm_sales.service_type_fm_soft').id)

    def test_line_change_clears_old_type_and_requires_selection(self):
        lead = self.lead()
        lead.write({'esg_service_line': self.camp_services.id})
        self.assertFalse(lead.esg_service_type_id)
        self.assertEqual(lead.service_type, 'camp_services')
        with self.assertRaises(UserError): lead.action_esg_start_prequote()
        lead.esg_service_type_id = self.env.ref('custom_crm_sales.service_type_camp_catering')
        lead._esg_assert_service_selected()

    def test_archive_retains_existing_selection_but_blocks_new_use(self):
        item = self.env.ref('custom_crm_sales.service_type_general_services')
        lead = self.lead(esg_service_type_id=item.id)
        item.active = False
        lead.name = 'Existing archived classification retained'
        self.assertEqual(lead.esg_service_type_id, item)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.lead(esg_service_type_id=item.id)

    def test_used_classification_cannot_move(self):
        item = self.env.ref('custom_crm_sales.service_type_camp_transport')
        self.lead(esg_service_type_id=item.id)
        with self.assertRaises(UserError):
            item.write({'service_line': self.general_services.id, 'workflow_code': 'general_services'})
        item.name = 'Camp Transport (renamed)'

    def test_custom_type_and_snapshot(self):
        item = self.env['esg.crm.service.type'].create({'name': 'Specialized cleaning', 'service_line': self.facility_management.id, 'workflow_code':'facility_management'})
        partner = self.env['res.partner'].create({'name': 'Service snapshot customer'})
        lead = self.lead(esg_service_type_id=item.id, partner_id=partner.id)
        reviewer=self.env['res.users'].create({'name':'Snapshot reviewer','login':'catalog_snapshot_reviewer','company_id':self.env.company.id,'company_ids':[fields.Command.set(self.env.company.ids)],'group_ids':[fields.Command.set([self.env.ref('sales_team.group_sale_salesman_all_leads').id])]})
        lead.write({'user_id':reviewer.id,'esg_scope':'Specialized service scope'})
        product = self.env['product.product'].create({'name':'Specialized cleaning service','type':'service','sale_ok':True,'esg_service_type_ids':[fields.Command.set(item.ids)]})
        self.env['esg.crm.service.requirement'].create({'lead_id':lead.id,'product_id':product.id,'quantity':1})
        lead.action_esg_start_prequote()
        for check in lead.esg_prequote_check_ids:check.with_user(reviewer).action_complete()
        order = self.env['sale.order'].create({'partner_id':partner.id,'opportunity_id':lead.id,'team_id':False})
        self.assertEqual(order.esg_service_type_id,item)
        self.assertEqual(order.esg_service_line, self.facility_management)
        lead.esg_service_type_id = self.env.ref('custom_crm_sales.service_type_fm_soft')
        self.assertEqual(order.esg_service_type_id,item)

    def test_sales_read_only_master(self):
        group=self.env.ref('sales_team.group_sale_salesman')
        user=self.env['res.users'].create({'name':'Catalog salesperson','login':'catalog_sales_test','group_ids':[fields.Command.set([group.id])]})
        item=self.env.ref('custom_crm_sales.service_type_manpower').with_user(user)
        self.assertEqual(item.name,'Manpower Services')
        with self.assertRaises(AccessError):item.write({'name':'Unauthorized rename'})
        with self.assertRaises(AccessError):item.unlink()

    def test_service_type_change_invalidates_completed_checks(self):
        user=self.env['res.users'].create({'name':'Catalog reviewer','login':'catalog_reviewer_test','company_id':self.env.company.id,'company_ids':[fields.Command.set(self.env.company.ids)],'group_ids':[fields.Command.set([self.env.ref('sales_team.group_sale_salesman_all_leads').id])]})
        lead=self.lead(service_type='general_services',esg_scope='General service scope',user_id=user.id)
        product = self.env['product.product'].create({'name':'General service','type':'service','sale_ok':True,'esg_service_type_ids':[fields.Command.set(lead.esg_service_type_id.ids)]})
        requirement = self.env['esg.crm.service.requirement'].create({'lead_id':lead.id,'product_id':product.id,'quantity':1})
        lead.action_esg_start_prequote()
        for check in lead.esg_prequote_check_ids:check.with_user(user).action_complete()
        self.assertEqual(lead.esg_prequote_status,'done')
        new_type = self.env.ref('custom_crm_sales.service_type_general_other')
        lead.esg_service_type_id = new_type
        self.assertEqual(lead.esg_prequote_status,'changed')
        # Re-classify the existing requirement line under the new Service Type so it isn't
        # also blocked by the (separate) "requirements need review" classification gate.
        product.esg_service_type_ids = [fields.Command.set(new_type.ids)]
        requirement.service_type_id = new_type.id
        with self.assertRaises(UserError): lead.action_new_quotation()
        lead.action_esg_start_prequote()
        for check in lead.esg_prequote_check_ids: check.with_user(user).action_complete()
        self.assertEqual(lead.esg_prequote_status, 'done')
        self.assertTrue(lead.action_new_quotation())

    def test_form_defaults_and_line_onchange(self):
        defaults=self.env['crm.lead'].default_get(['service_type','esg_service_line','esg_service_type_id'])
        self.assertEqual(defaults['esg_service_line'],self.manpower.id)
        self.assertEqual(defaults['esg_service_type_id'],self.env.ref('custom_crm_sales.service_type_manpower').id)
        lead=self.env['crm.lead'].new(defaults)
        lead.esg_service_line=self.facility_management
        lead._onchange_esg_service_line()
        self.assertFalse(lead.esg_service_type_id)
        self.assertEqual(lead.service_type,'facility_management')
        lead.esg_service_type_id=self.env.ref('custom_crm_sales.service_type_fm_pest')
        lead._onchange_esg_service_type()
        self.assertEqual(lead.esg_service_line,self.facility_management)
        self.assertEqual(lead.service_type,'facility_management')

    def test_clear_type_retains_line_for_validation(self):
        lead=self.lead(service_type='camp_services')
        lead.esg_service_type_id=False
        self.assertEqual(lead.esg_service_line,self.camp_services)
        self.assertEqual(lead.service_type,'camp_services')
        with self.assertRaises(UserError):lead._esg_assert_service_selected()
