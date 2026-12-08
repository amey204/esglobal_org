from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestEnquiryPrequote(TransactionCase):
    def setUp(self):
        super().setUp()
        self.company = self.env.company
        if 'esg_kyc_gate_enabled' in self.company._fields:
            self.company.esg_kyc_gate_enabled = False
        self.company.esg_prequote_enabled = False
        group = self.env.ref('sales_team.group_sale_salesman_all_leads')
        self.users = self.env['res.users'].create([{
            'name': 'Prequote reviewer %s' % n, 'login': 'prequote_reviewer_%s' % n,
            'group_ids': [fields.Command.set([group.id])],
            'company_id': self.company.id, 'company_ids': [fields.Command.set(self.company.ids)],
        } for n in range(3)])
        self.partner = self.env['res.partner'].create({'name': 'Prequote test customer'})
        self.product = self.env['product.product'].create({
            'name': 'Prequote test service', 'type': 'service', 'sale_ok': True, 'list_price': 50,
        })

    def lead(self, **values):
        data = {'name': 'Enquiry prequote test', 'company_id': self.company.id,
            'user_id': self.users[2].id, 'type': 'opportunity', 'partner_id': self.partner.id,
            'team_id': False, 'service_type': 'manpower', 'esg_scope': 'Supply welders and helpers for shutdown'}
        data.update(values)
        return self.env['crm.lead'].create(data)

    def complete(self, lead):
        for check in lead.esg_prequote_check_ids.filtered(lambda c: c.state != 'done'):
            check.with_user(check.user_id).action_complete()

    def requirement(self, lead):
        return self.env['crm.manpower.requirement'].create({
            'lead_id': lead.id, 'product_id': self.product.id, 'manpower_category': 'Welder', 'quantity': 1,
        })

    def test_opportunity_enquiry_launch_and_idempotency(self):
        lead = self.lead()
        lead.action_esg_start_prequote()
        self.assertTrue(lead.esg_enquiry_number.startswith('ENQ/'))
        self.assertEqual(len(lead.esg_prequote_check_ids), 3)
        self.assertEqual(set(lead.esg_prequote_check_ids.user_id.ids), {self.users[2].id})
        checks = lead.esg_prequote_check_ids
        lead.action_esg_start_prequote()
        self.assertEqual(lead.esg_prequote_check_ids, checks)
        self.assertTrue(all(c.activity_id.active for c in checks))

    def test_enquiry_history_is_customer_scoped_read_only_and_includes_archived(self):
        company_partner = self.env['res.partner'].create({
            'name': 'Enquiry history customer', 'is_company': True,
        })
        contact = self.env['res.partner'].create({
            'name': 'Enquiry history contact', 'parent_id': company_partner.id,
        })
        earlier = self.lead(
            partner_id=contact.id, esg_enquiry_date=fields.Date.to_date('2026-01-10'),
        )
        archived = self.lead(
            partner_id=company_partner.id, esg_enquiry_date=fields.Date.to_date('2026-02-10'),
        )
        archived.action_archive()
        unrelated = self.lead(partner_id=self.env['res.partner'].create({'name': 'Different customer'}).id)
        current = self.lead(partner_id=contact.id)

        history = current.with_context(active_test=False).esg_enquiry_history_ids
        self.assertEqual(
            set(history.ids), {earlier.id, archived.id},
            'company=%s contact=%s contact_commercial=%s history=%s archived_active=%s archived_number=%s archived_search=%s' % (
                company_partner.id, contact.id, contact.commercial_partner_id.id, history.ids,
                archived.active, archived.esg_enquiry_number,
                self.env['crm.lead'].with_context(active_test=False).search([('id', '=', archived.id)]).ids,
            ),
        )
        self.assertNotIn(current, history)
        self.assertNotIn(unrelated, history)
        self.assertEqual(history[0], archived)

    def test_enquiry_history_is_opportunity_only_and_present_in_form(self):
        lead = self.lead(type='lead')
        self.assertFalse(lead.esg_enquiry_history_ids)
        from lxml import etree
        arch = self.env['crm.lead'].get_view(
            view_id=self.env.ref('crm.crm_lead_view_form').id, view_type='form'
        )['arch']
        tree = etree.fromstring(arch.encode())
        history_page = tree.xpath("//page[@name='esg_enquiry_history']")
        self.assertEqual(len(history_page), 1)
        tab_names = [page.get('name') for page in tree.xpath('//notebook/page')]
        self.assertLess(tab_names.index('esg_prequote'), tab_names.index('esg_enquiry_history'))
        self.assertEqual(history_page[0].xpath("./field[@name='esg_enquiry_history_ids']/list/field/@name"), [
            'active', 'esg_enquiry_number', 'name', 'esg_enquiry_date', 'esg_service_line',
            'esg_service_type_id', 'company_id', 'user_id', 'stage_id',
        ])

    def test_conversion_launches_only_when_enabled(self):
        lead = self.lead(type='lead')
        self.company.esg_prequote_enabled = True
        lead.write({'type': 'opportunity'})
        self.assertTrue(lead.esg_prequote_started)
        self.assertEqual(len(lead.esg_prequote_check_ids), 3)

    def test_direct_opportunity_launches(self):
        self.company.esg_prequote_enabled = True
        lead = self.lead(type='opportunity')
        self.assertTrue(lead.esg_prequote_started)

    def test_quote_creation_requires_all_prequote_checks_complete(self):
        # All pre-quote checks must be completed before a quotation can be created.
        lead = self.lead()
        self.requirement(lead)
        lead.action_esg_start_prequote()
        with self.assertRaises(UserError): lead.action_sale_quotations_new()
        lead.esg_prequote_check_ids[0].with_user(self.users[0]).action_complete()
        self.assertEqual(lead.esg_prequote_status, 'pending')
        with self.assertRaises(UserError): lead.action_sale_quotations_new()
        self.complete(lead)
        self.assertEqual(lead.esg_prequote_status, 'done')
        self.assertTrue(lead.action_sale_quotations_new())
        order = self.env['sale.order'].create({'partner_id': self.partner.id, 'opportunity_id': lead.id, 'company_id': self.company.id, 'team_id': False})
        self.assertEqual(order.esg_enquiry_number, lead.esg_enquiry_number)
        self.assertEqual(order.esg_scope, lead.esg_scope)

    def test_native_done_activity_updates_check(self):
        lead = self.lead()
        lead.action_esg_start_prequote()
        check = lead.esg_prequote_check_ids[0]
        check.activity_id.with_user(check.user_id).action_feedback(feedback='Availability verified')
        self.assertEqual(check.state, 'done')
        self.assertEqual(check.completed_by_id, check.user_id)
        self.assertFalse(check.activity_id.active)

    def test_any_user_with_access_can_complete_but_cannot_forge_results(self):
        # There is no dedicated approver/reviewer concept: any internal user with access to
        # the opportunity can complete a check, not only the person it is assigned to.
        lead = self.lead()
        lead.action_esg_start_prequote()
        check = lead.esg_prequote_check_ids[0]
        self.assertNotEqual(check.user_id, self.users[1], 'fixture should use a genuinely different user')
        check.with_user(self.users[1]).action_complete()
        self.assertEqual(check.state, 'done')
        self.assertEqual(check.completed_by_id, self.users[1])
        with self.assertRaises(UserError): check.with_user(check.user_id).write({'state': 'done'})
        with self.assertRaises(UserError): lead.with_context(esg_prequote_flow=True).write({'esg_prequote_started': False})

    def test_user_without_crm_access_still_cannot_complete(self):
        lead = self.lead()
        lead.action_esg_start_prequote()
        check = lead.esg_prequote_check_ids[0]
        outsider = self.env['res.users'].create({'name': 'No CRM access', 'login': 'prequote_no_access'})
        with self.assertRaises(AccessError): check.with_user(outsider).action_complete()

    def test_requirements_change_invalidates_completed_checks(self):
        lead = self.lead()
        self.requirement(lead)
        lead.action_esg_start_prequote()
        self.complete(lead)
        number = lead.esg_enquiry_number
        old = lead.esg_prequote_check_ids
        lead.esg_scope = 'Changed service scope'
        self.assertEqual(lead.esg_prequote_status, 'changed')
        with self.assertRaises(UserError): lead.action_new_quotation()
        lead.action_esg_start_prequote()
        self.assertEqual(lead.esg_enquiry_number, number)
        self.assertFalse(any(old.mapped('active')))
        self.assertEqual(lead.esg_prequote_status, 'pending')
        self.assertEqual(len(lead.esg_prequote_history_ids), 3)
        self.complete(lead)
        self.assertTrue(lead.action_new_quotation())

    def test_lines_added_after_launch_do_not_lock_the_checklist(self):
        """The normal order: register, add the requirement lines, then work the checks.

        The first completed check used to flip the rest to "requirements
        changed", because the scope snapshot dated from before the lines.
        """
        lead = self.lead()
        lead.action_esg_start_prequote()
        self.requirement(lead)
        lead.esg_scope = 'Scope written after the enquiry was registered'
        first = lead.esg_prequote_check_ids[0]
        first.with_user(self.users[0]).action_complete()
        self.assertEqual(lead.esg_prequote_status, 'pending')
        self.complete(lead)
        self.assertEqual(lead.esg_prequote_status, 'done')
        lead.esg_scope = 'A change after results exist still counts'
        self.assertEqual(lead.esg_prequote_status, 'changed')

    def test_manpower_edit_invalidates(self):
        lead = self.lead()
        line = self.env['crm.manpower.requirement'].create({'lead_id': lead.id, 'manpower_category': 'Welder', 'quantity': 2})
        lead.action_esg_start_prequote()
        self.complete(lead)
        line.quantity = 3
        self.assertEqual(lead.esg_prequote_status, 'changed')

    def test_missing_owner_fails_without_partial_launch(self):
        # Every role now defaults to the opportunity's salesperson; with none assigned,
        # there is no one to route the checks to.
        lead = self.lead(user_id=False)
        with self.assertRaises(UserError): lead.action_esg_start_prequote()
        self.assertFalse(lead.esg_prequote_started)
        self.assertFalse(lead.esg_prequote_check_ids)

    def test_fm_plan_and_service_switch(self):
        lead = self.lead(service_type='facility_management')
        lead.action_esg_start_prequote()
        self.assertEqual(len(lead.esg_prequote_check_ids), 2)
        lead.service_type = 'manpower'
        self.assertEqual(lead.esg_prequote_status, 'changed')
        lead.esg_prequote_plan_id = False
        lead.action_esg_start_prequote()
        self.assertEqual(len(lead.esg_prequote_check_ids), 3)

    def test_existing_opportunity_cannot_quote_without_starting_checks(self):
        lead = self.lead(type='opportunity')
        self.requirement(lead)
        self.company.esg_prequote_enabled = True
        self.assertFalse(lead.esg_prequote_started)
        with self.assertRaises(UserError): lead.action_new_quotation()
        lead.action_esg_start_prequote()
        self.complete(lead)
        self.assertTrue(lead.action_new_quotation())

    def test_activity_move_or_archive_does_not_bypass(self):
        lead = self.lead()
        self.requirement(lead)
        lead.action_esg_start_prequote()
        activity = lead.esg_prequote_check_ids[0].activity_id
        with self.assertRaises(UserError): activity.write({'user_id': self.users[2].id})
        activity.action_archive()
        self.assertEqual(lead.esg_prequote_check_ids[0].state, 'pending')
        self.assertEqual(lead.esg_prequote_status, 'pending')
        with self.assertRaises(UserError): lead.action_new_quotation()
        lead.action_esg_restart_prequote()
        self.assertEqual(len(lead.esg_prequote_check_ids.activity_id.filtered('active')), 3)
        self.complete(lead)
        self.assertTrue(lead.action_new_quotation())


    def test_launch_anchors_shared_lead_to_selected_company(self):
        lead = self.lead(company_id=False)
        lead.action_esg_start_prequote()
        self.assertEqual(lead.company_id, self.company)
        self.assertEqual(lead.esg_prequote_status, 'pending')


    def test_lead_cannot_launch_prequote(self):
        lead = self.lead(type='lead')
        with self.assertRaises(UserError):
            lead.action_esg_start_prequote()
        self.assertFalse(lead.esg_enquiry_number)
        self.assertFalse(lead.esg_prequote_check_ids)

    def test_quote_creation_requires_starting_and_completing_prequote(self):
        lead=self.lead()
        self.requirement(lead)
        self.assertFalse(self.company.esg_prequote_enabled)
        self.assertFalse(lead.esg_prequote_started)
        with self.assertRaises(UserError): lead.action_new_quotation()
        with self.assertRaises(UserError): lead.action_sale_quotations_new()
        with self.assertRaises(UserError), self.cr.savepoint():
            self.env['sale.order'].create({'partner_id':self.partner.id,'opportunity_id':lead.id,'team_id':False})
        lead.action_esg_start_prequote()
        with self.assertRaises(UserError): lead.action_new_quotation()
        self.complete(lead)
        self.assertTrue(lead.action_new_quotation())
        self.assertTrue(lead.action_sale_quotations_new())
        self.env['sale.order'].create({'partner_id':self.partner.id,'opportunity_id':lead.id,'team_id':False})
        order=self.env['sale.order'].create({'partner_id':self.partner.id,'team_id':False})
        order.opportunity_id=lead
        self.assertEqual(order.opportunity_id,lead)

    def test_quote_creation_requires_a_product_in_the_requirement_line(self):
        lead = self.lead()
        self.assertFalse(lead.manpower_requirement_ids)
        with self.assertRaises(UserError): lead.action_new_quotation()
        with self.assertRaises(UserError): lead.action_sale_quotations_new()
        self.requirement(lead)
        with self.assertRaises(UserError): lead.action_new_quotation()
        lead.action_esg_start_prequote()
        self.complete(lead)
        self.assertTrue(lead.action_new_quotation())

    def test_linked_lead_cannot_bypass_opportunity_check_gate(self):
        lead=self.lead(type='lead')
        with self.assertRaises(UserError):lead.action_new_quotation()
        with self.assertRaises(UserError),self.cr.savepoint():
            self.env['sale.order'].create({'partner_id':self.partner.id,'opportunity_id':lead.id,'team_id':False})

    def test_number_automatic_without_launch_or_reviewers(self):
        lead=self.lead()
        self.assertTrue(lead.esg_enquiry_number.startswith('ENQ/'))
        self.assertFalse(lead.esg_prequote_started)
        self.assertFalse(lead.esg_prequote_check_ids)
        number=lead.esg_enquiry_number
        lead.name='Updated opportunity title'
        lead._esg_ensure_enquiry_number()
        self.assertEqual(lead.esg_enquiry_number,number)

    def test_conversion_allocates_number_once_with_automatic_launch_off(self):
        lead=self.lead(type='lead')
        self.assertFalse(lead.esg_enquiry_number)
        lead.type='opportunity'
        self.assertTrue(lead.esg_enquiry_number)
        number=lead.esg_enquiry_number
        lead.type='opportunity'
        self.assertEqual(lead.esg_enquiry_number,number)
        self.assertFalse(lead.esg_prequote_started)

    def test_copy_gets_a_fresh_enquiry_number(self):
        lead=self.lead()
        copy=lead.copy({'name':'Copied opportunity'})
        self.assertTrue(copy.esg_enquiry_number)
        self.assertNotEqual(copy.esg_enquiry_number,lead.esg_enquiry_number)

    def test_context_cannot_forge_enquiry_number(self):
        with self.assertRaises(UserError):
            self.env['crm.lead'].with_context(default_esg_enquiry_number='FAKE').create({'name':'Forged enquiry','type':'opportunity'})

    def test_artifact_header_fields_and_checklist_view(self):
        from lxml import etree
        arch=self.env['crm.lead'].get_view(view_id=self.env.ref('crm.crm_lead_view_form').id,view_type='form')['arch']
        tree=etree.fromstring(arch.encode())
        header=tree.xpath("//group[@name='esg_enquiry_registration']")[0]
        self.assertEqual(header.xpath('./group[1]//field/@name'),['esg_enquiry_number','service_type','esg_service_line','esg_service_type_id','esg_enquiry_date'])
        self.assertEqual(header.xpath('./group[2]//field/@name'),['expected_start_date','duration','duration_unit','contract_period'])
        self.assertTrue(tree.xpath("//page[@name='extra']//field[@name='esg_quote_template_id']"))
        self.assertTrue(tree.xpath("//page[@name='extra']//field[@name='enquiry_reference']"))
        self.assertTrue(tree.xpath("//page[@name='esg_prequote']//field[@name='esg_prequote_check_ids']/kanban"))
        self.assertFalse(tree.xpath('//xpath'))
        self.assertEqual(len(tree.xpath("//page[@name='lead']//field[@name='source_id']")),1)
