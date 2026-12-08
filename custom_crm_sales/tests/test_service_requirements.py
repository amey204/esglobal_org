from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, tagged

@tagged('post_install', '-at_install')
class TestServiceRequirements(TransactionCase):
    def setUp(self):
        super().setUp()
        self.env.company.esg_prequote_enabled=False
        if 'esg_kyc_gate_enabled' in self.env.company._fields:
            self.env.company.esg_kyc_gate_enabled=False
        self.fm=self.env.ref('custom_crm_sales.service_type_facility_management')
        self.camp=self.env.ref('custom_crm_sales.service_type_camp_services')
        self.general=self.env.ref('custom_crm_sales.service_type_general_services')
        self.product=self.env['product.product'].create({'name':'Service requirement test product','type':'service','sale_ok':True,'list_price':100,'esg_service_type_ids':[fields.Command.set(self.fm.ids)]})
        self.partner=self.env['res.partner'].create({'name':'Service requirements customer'})
        self.user=self.env['res.users'].create({'name':'Service requirement reviewer','login':'service_requirement_reviewer','company_id':self.env.company.id,'company_ids':[fields.Command.set(self.env.company.ids)],'group_ids':[fields.Command.set([self.env.ref('sales_team.group_sale_salesman_all_leads').id])]})

    def lead(self, item=None):
        return self.env['crm.lead'].create({'name':'Service requirement opportunity','type':'opportunity','team_id':False,'company_id':self.env.company.id,'partner_id':self.partner.id,'user_id':self.user.id,'esg_service_type_id':(item or self.fm).id,'esg_scope':'Scope for service requirements'})

    def complete_checks(self, lead):
        lead.action_esg_start_prequote()
        for check in lead.esg_prequote_check_ids:
            check.with_user(self.user).action_complete()

    def row(self, lead, **values):
        data={'lead_id':lead.id,'product_id':self.product.id,'quantity':2,'sla':'Respond within 4 hours','ppm_plan':'Quarterly'}
        data.update(values)
        return self.env['esg.crm.service.requirement'].create(data)

    def test_quote_creation_requires_a_product_in_the_requirement_line(self):
        lead=self.lead()
        self.assertFalse(lead.esg_service_requirement_ids)
        with self.assertRaises(UserError): lead.action_new_quotation()
        self.row(lead)
        with self.assertRaises(UserError): lead.action_new_quotation()
        self.complete_checks(lead)
        self.assertTrue(lead.action_new_quotation())

    def test_product_defaults_and_native_sale_quantity(self):
        lead=self.lead();row=self.row(lead)
        self.assertEqual(row.name,self.product.name)
        self.assertEqual(row.product_uom_id,self.product.uom_id)
        self.assertEqual(row.service_type_id,self.fm)
        self.complete_checks(lead)
        order=self.env['sale.order'].create({'partner_id':self.partner.id,'opportunity_id':lead.id,'team_id':False})
        line=order.order_line.filtered(lambda l: not l.display_type)
        self.assertEqual(len(line),1)
        self.assertEqual(line.product_uom_qty,2)
        self.assertFalse(line.esg_is_manpower)
        self.assertIn('Quarterly',line.name)
        self.assertIn('Respond within 4 hours',order.esg_service_requirements_summary)
        row.sla='Changed after quote'
        self.assertNotIn('Changed after quote',order.esg_service_requirements_summary)

    def test_product_selection_autosyncs_boq_line(self):
        component=self.env['product.product'].create({'name':'Autosync component','type':'service','sale_ok':True,'standard_price':40,'list_price':60})
        self.product.product_tmpl_id.esg_bom_line_ids=[fields.Command.create({'component_id':component.id,'quantity':3,'unit_cost':40,'unit_price':60})]
        lead=self.lead()
        self.assertFalse(lead.esg_boq_line_ids)
        row=self.row(lead)
        self.assertEqual(len(lead.esg_boq_line_ids),1)
        boq_line=lead.esg_boq_line_ids
        self.assertEqual(boq_line.product_id,self.product)
        self.assertEqual(len(boq_line.component_line_ids),1)
        self.assertEqual(boq_line.component_line_ids.component_id,component)
        # A second row with the same product must not duplicate the BOQ line.
        self.row(lead,name='Second row, same product')
        self.assertEqual(len(lead.esg_boq_line_ids),1)
        # Switching a row's product (write() path) adds a BOQ line for the new product.
        other=self.env['product.product'].create({'name':'Autosync second product','type':'service','sale_ok':True,'esg_service_type_ids':[fields.Command.set(self.fm.ids)]})
        row.product_id=other.id
        self.assertEqual(set(lead.esg_boq_line_ids.mapped('product_id')),{self.product,other})
        # Editing an already-synced BOQ line is never overwritten by re-saving the requirement.
        boq_line.unit_price=999
        row.quantity=5
        self.assertEqual(boq_line.unit_price,999)

    def test_wrong_service_product_rejected(self):
        lead=self.lead(self.camp)
        with self.assertRaises(ValidationError),self.cr.savepoint():self.row(lead)

    def test_non_service_product_rejected(self):
        product=self.env['product.product'].create({'name':'Physical test item','type':'consu','esg_service_type_ids':[fields.Command.set(self.fm.ids)]})
        with self.assertRaises(ValidationError),self.cr.savepoint():self.row(self.lead(),product_id=product.id)

    def test_positive_quantity_required(self):
        with self.assertRaises(ValidationError),self.cr.savepoint():self.row(self.lead(),quantity=0)

    def test_scope_only_row_becomes_note(self):
        lead=self.lead(self.general)
        row=self.row(lead,product_id=False,name='Yard cleaning scope',description='Debris removal',quantity=1)
        vals=row._prepare_sale_line()
        self.assertEqual(vals['display_type'],'line_note')
        self.assertIn('Yard cleaning',vals['name'])

    def test_switch_keeps_rows_and_blocks_wrong_service(self):
        lead=self.lead();row=self.row(lead)
        lead.esg_service_type_id=self.camp
        self.assertTrue(row.exists())
        self.assertTrue(lead.esg_requirements_need_review)
        with self.assertRaises(UserError):lead.action_esg_start_prequote()
        with self.assertRaises(UserError):lead.action_new_quotation()
        row.unlink()
        self.assertFalse(lead.esg_requirements_need_review)

    def test_requirement_change_invalidates_completed_checks(self):
        lead=self.lead();row=self.row(lead)
        self.complete_checks(lead)
        self.assertEqual(lead.esg_prequote_status,'done')
        row.ppm_plan='Monthly'
        self.assertEqual(lead.esg_prequote_status,'changed')
        with self.assertRaises(UserError): lead.action_new_quotation()
        self.complete_checks(lead)
        self.assertEqual(lead.esg_prequote_status,'done')
        self.assertTrue(lead.action_new_quotation())

    def test_product_reclassification_requires_review(self):
        lead=self.lead();self.row(lead)
        self.product.esg_service_type_ids=[fields.Command.set(self.camp.ids)]
        self.assertTrue(lead.esg_requirements_need_review)
        with self.assertRaises(UserError):lead.action_new_quotation()

    def test_non_manpower_does_not_copy_old_personnel(self):
        lead=self.lead()
        self.env['crm.manpower.requirement'].create({'lead_id':lead.id,'manpower_category':'Legacy welder','quantity':3})
        self.row(lead)
        ctx=lead._prepare_opportunity_quotation_context()
        self.assertEqual(ctx['default_esg_manpower_requirement_ids'],[])
        self.assertEqual(len(ctx['default_order_line']),1)
        self.assertEqual(ctx['default_order_line'][0][2]['product_uom_qty'],2)

    def test_own_lead_rule_protects_child_read_write_delete(self):
        lead=self.lead();row=self.row(lead)
        own=self.env['res.users'].create({'name':'Other own-record salesperson','login':'service_other_own','group_ids':[fields.Command.set([self.env.ref('sales_team.group_sale_salesman').id])]})
        for action in (lambda: row.with_user(own).read(['name']),lambda:row.with_user(own).write({'quantity':9}),lambda:row.with_user(own).unlink()):
            with self.assertRaises(AccessError):action()

    def test_camp_quantity_and_period_are_explicit(self):
        self.product.esg_service_type_ids=[fields.Command.set(self.camp.ids)]
        lead=self.lead(self.camp)
        row=self.row(lead,quantity=120,service_period='1 Nov – 31 Jan')
        vals=row._prepare_sale_line()
        self.assertEqual(vals['product_uom_qty'],120)
        self.assertIn('1 Nov',vals['name'])
        self.assertNotIn('esg_is_manpower',vals)

    def test_existing_manpower_formula_retained(self):
        lead=self.lead(self.env.ref('custom_crm_sales.service_type_manpower'))
        product=self.env['product.product'].create({'name':'Legacy welder trade','type':'service'})
        row=self.env['crm.manpower.requirement'].create({'lead_id':lead.id,'product_id':product.id,'manpower_category':'Welder','quantity':2,'minimum_billable_hours':10})
        self.assertEqual(row._prepare_quotation_line_values()['product_uom_qty'],520)

    def test_company_restriction_rechecked_after_parent_change(self):
        lead=self.lead()
        self.product.company_id=self.env.company
        self.row(lead)
        other=self.env['res.company'].create({'name':'Service requirement other company'})
        self.user.company_ids=[fields.Command.link(other.id)]
        lead.company_id=other
        with self.assertRaises(UserError):lead._esg_assert_requirements_current()

    def test_service_master_product_mapping_is_bidirectional(self):
        self.general.product_template_ids=[fields.Command.link(self.product.product_tmpl_id.id)]
        self.assertIn(self.general,self.product.esg_service_type_ids)
        lead=self.lead(self.general)
        self.row(lead)

    def test_all_artifact_service_types_copy_to_native_order_lines(self):
        items=self.env['esg.crm.service.type'].search([])
        self.assertGreaterEqual(len(items),18)
        for item in items:
            with self.subTest(service_line=item.service_line,service_type=item.name):
                product=self.env['product.product'].create({'name':'Matrix '+item.name,'type':'service','sale_ok':True,'list_price':25,'esg_service_type_ids':[fields.Command.set(item.ids)]})
                lead=self.lead(item)
                if item.service_line.code=='manpower':
                    for qty in (2,3):
                        self.env['crm.manpower.requirement'].create({'lead_id':lead.id,'product_id':product.id,'manpower_category':product.name,'description':'Matrix personnel scope','product_uom_id':product.uom_id.id,'quantity':qty,'minimum_billable_hours':10,'billing_basis':'hour'})
                    expected=[520,780]
                else:
                    for qty in (2,3):
                        vals={'lead_id':lead.id,'product_id':product.id,'quantity':qty,'description':'Matrix service scope'}
                        if item.service_line.code=='facility_management':vals.update(sla='Respond 4 hours',ppm_plan='Quarterly')
                        if item.service_line.code=='camp_services':vals['service_period']='November service period'
                        self.env['esg.crm.service.requirement'].create(vals)
                    expected=[2,3]
                lead._esg_assert_requirements_current()
                self.complete_checks(lead)
                context=lead._prepare_opportunity_quotation_context()
                order=self.env['sale.order'].with_context(context).create({'partner_id':self.partner.id,'opportunity_id':lead.id,'team_id':False})
                lines=order.order_line.filtered(lambda line:not line.display_type)
                self.assertEqual(len(lines),2)
                self.assertEqual(sorted(lines.mapped('product_uom_qty')),expected)
                self.assertEqual(lines.product_id,product)
                self.assertEqual(lines.product_uom_id,product.uom_id)
                self.assertEqual(order.esg_service_line,item.service_line)
                self.assertEqual(order.esg_service_type_id,item)
                self.assertEqual(order.esg_service_type,item.workflow_code)
                self.assertTrue(all(line.price_unit>0 for line in lines))
                if item.service_line.code=='facility_management':
                    self.assertTrue(all('Respond 4 hours' in line.name and 'Quarterly' in line.name for line in lines))
                if item.service_line.code=='camp_services':
                    self.assertTrue(all('November service period' in line.name for line in lines))
                self.assertEqual(bool(lines.filtered('esg_is_manpower')),item.service_line.code=='manpower')
                self.assertTrue(product.filtered_domain([('esg_service_type_ids','in',item.ids)]))
                another=items.filtered(lambda other:other!=item)[:1]
                self.assertFalse(product.filtered_domain([('esg_service_type_ids','in',another.ids)]))
