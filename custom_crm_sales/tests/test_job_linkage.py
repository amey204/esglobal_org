from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, tagged

PNG='iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aN1sAAAAASUVORK5CYII='

@tagged('post_install','-at_install')
class TestJobLinkage(TransactionCase):
    def setUp(self):
        super().setUp()
        self.company=self.env.company
        self.company.esg_prequote_enabled=False
        if 'esg_kyc_gate_enabled' in self.company._fields:self.company.esg_kyc_gate_enabled=False
        self.env['dynamic.approval.config'].search([('model_name','=','sale.order'),('company_id','=',self.company.id)]).write({'active':False})
        self.user=self.env['res.users'].create({'name':'Job Sales Owner','login':'job_sales_owner','company_id':self.company.id,'company_ids':[fields.Command.set(self.company.ids)],'group_ids':[fields.Command.set([self.env.ref('sales_team.group_sale_salesman_all_leads').id])]})
        self.customer=self.env['res.partner'].create({'name':'Job linkage test customer'})
        self.product=self.env['product.product'].create({'name':'Job service test','type':'service','list_price':100})
        self.vessel=self.env['esg.job.anchor'].create({'name':'Test Vessel','company_id':self.company.id,'kind':'vessel','reference':'TEST-IMO'})
        self.building=self.env['esg.job.anchor'].create({'name':'Test Building','company_id':self.company.id,'kind':'building','reference':'TEST-BLD'})

    def order(self, anchor='general', accepted=True, confirmed=True, **values):
        vals={'partner_id':self.customer.id,'company_id':self.company.id,'user_id':self.user.id,'team_id':False,'esg_job_anchor_kind':anchor,'esg_job_linkage':'new','esg_job_site':'Test yard','esg_job_scope':'Agreed maintenance scope','order_line':[fields.Command.create({'product_id':self.product.id,'product_uom_qty':1,'price_unit':100})]}
        if anchor=='vessel':vals.update(esg_job_anchor_id=self.vessel.id,esg_job_voyage='Voyage 02 / Port A')
        if anchor=='building':vals['esg_job_anchor_id']=self.building.id
        vals.update(values)
        order=self.env['sale.order'].create(vals)
        if accepted:order.write({'signature':PNG,'signed_by':'Synthetic customer signer','signed_on':fields.Datetime.now()})
        if confirmed:order.action_confirm()
        return order

    def link(self, order):
        order.with_user(self.user).action_esg_link_job()
        return order.esg_job_id

    def test_new_job_for_each_anchor_and_idempotency(self):
        for kind in ('vessel','building','general'):
            with self.subTest(anchor=kind):
                order=self.order(kind);job=self.link(order)
                self.assertTrue(job.name.startswith('JOB/'))
                self.assertEqual(job.anchor_kind,kind)
                self.assertTrue(order.esg_operations_released)
                self.assertEqual(self.link(order),job)
                self.assertEqual(job.order_ids,order)

    def test_not_confirmed_or_not_accepted_is_blocked(self):
        for order in (self.order(confirmed=False),self.order(accepted=False)):
            with self.assertRaises(UserError):self.link(order)
            self.assertFalse(order.esg_job_id)
            self.assertFalse(order.esg_operations_released)

    def test_customer_document_acceptance(self):
        order=self.order(accepted=False)
        file=self.env['ir.attachment'].create({'name':'Synthetic signed PO.pdf','datas':'dGVzdCBjb25maXJtYXRpb24=','res_model':'sale.order','res_id':order.id})
        order.esg_client_confirmation_ids=[fields.Command.link(file.id)]
        self.assertEqual(order.esg_job_acceptance,'document')
        self.link(order)
        with self.assertRaises(UserError):file.unlink()
        with self.assertRaises(UserError):file.write({'datas':'Y2hhbmdlZA=='})

    def test_foreign_attachment_rejected(self):
        order=self.order(accepted=False);another=self.order()
        file=self.env['ir.attachment'].create({'name':'Other order PO.pdf','datas':'dGVzdA==','res_model':'sale.order','res_id':another.id})
        with self.assertRaises(ValidationError),self.cr.savepoint():order.esg_client_confirmation_ids=[fields.Command.link(file.id)]

    def test_add_existing_job_same_scope(self):
        first=self.order('vessel');job=self.link(first)
        second=self.order('vessel',esg_job_linkage='existing',esg_existing_job_id=job.id)
        self.assertEqual(self.link(second),job)
        self.assertEqual(len(job.order_ids),2)

    def test_subjob_has_unique_number_and_parent(self):
        parent=self.link(self.order('building'))
        jobs=[]
        for scope in ('New floor scope','New HVAC scope'):
            order=self.order('building',esg_job_linkage='subjob',esg_existing_job_id=parent.id,esg_job_scope=scope)
            jobs.append(self.link(order))
        self.assertEqual(jobs[0].parent_id,parent)
        self.assertEqual(jobs[0].name,parent.name+'-01')
        self.assertEqual(jobs[1].name,parent.name+'-02')

    def test_existing_job_cannot_mix_customer_anchor_voyage_or_scope(self):
        job=self.link(self.order('vessel'))
        other=self.env['res.partner'].create({'name':'Other job customer'})
        variants=[{'partner_id':other.id},{'esg_job_voyage':'Different voyage'},{'esg_job_scope':'Different scope'},{'esg_job_anchor_kind':'general'}]
        for vals in variants:
            with self.subTest(change=vals):
                vals.update(esg_job_linkage='existing',esg_existing_job_id=job.id)
                order=self.order('vessel',**vals)
                with self.assertRaises(UserError):self.link(order)

    def test_forged_link_or_job_create_is_rejected(self):
        order=self.order();job=self.link(order)
        another=self.order()
        with self.assertRaises(UserError):another.write({'esg_job_id':job.id})
        with self.assertRaises(UserError),self.cr.savepoint():
            self.env['sale.order'].with_context(default_esg_job_id=job.id).create({'partner_id':self.customer.id})
        with self.assertRaises(UserError),self.cr.savepoint():
            self.env['esg.service.job'].create({'name':'FORGED','company_id':self.company.id,'partner_id':self.customer.id,'scope':'bad','anchor_kind':'general'})

    def test_cancel_keeps_job_but_removes_release(self):
        order=self.order();job=self.link(order)
        order._action_cancel()
        self.assertEqual(order.esg_job_id,job)
        self.assertFalse(order.esg_operations_released)
        with self.assertRaises(UserError):order.action_draft()

    def test_linked_identity_and_acceptance_are_retained(self):
        order=self.order();self.link(order)
        for vals in ({'esg_job_scope':'Changed scope'},{'signature':False},{'esg_job_anchor_kind':'vessel'}):
            with self.assertRaises(UserError):order.write(vals)

    def test_confirmation_activity_closes_after_link(self):
        order=self.order()
        kind=self.env.ref('custom_crm_sales.activity_job_linkage')
        self.assertEqual(len(order.activity_ids.filtered(lambda a:a.activity_type_id==kind)),1)
        self.link(order)
        self.assertFalse(order.activity_ids.filtered(lambda a:a.activity_type_id==kind))
        self.assertTrue(order.message_ids.filtered(lambda m:'linked to job' in str(m.body)))

    def test_own_salesperson_cannot_read_unrelated_job(self):
        job=self.link(self.order())
        own=self.env['res.users'].create({'name':'Other job salesperson','login':'job_other_own','company_id':self.company.id,'company_ids':[fields.Command.set(self.company.ids)],'group_ids':[fields.Command.set([self.env.ref('sales_team.group_sale_salesman').id])]})
        with self.assertRaises(AccessError):job.with_user(own).read(['scope'])

    def test_archived_anchor_blocks_new_job(self):
        order=self.order('building');self.building.active=False
        with self.assertRaises(UserError):self.link(order)

    def test_archived_parent_blocks_linkage(self):
        job=self.link(self.order())
        job.with_user(self.env.ref('base.user_admin')).action_archive()
        order=self.order(esg_job_linkage='existing',esg_existing_job_id=job.id)
        with self.assertRaises(UserError):self.link(order)

    def test_pending_internal_approval_blocks_release(self):
        order=self.order()
        order.dyn_approval_state='pending'
        with self.assertRaises(UserError):self.link(order)

    def test_quote_scope_cannot_be_relabelled_to_join_another_job(self):
        order=self.order(esg_scope='Actual approved quotation scope')
        with self.assertRaises(UserError):self.link(order)
        order.esg_job_scope='Actual approved quotation scope'
        self.link(order)

    def test_used_anchor_reference_cannot_change(self):
        self.link(self.order('vessel'))
        with self.assertRaises(UserError):self.vessel.reference='DIFFERENT-VESSEL'

    def test_company_rule_hides_job_from_unselected_company(self):
        job=self.link(self.order())
        other=self.env['res.company'].create({'name':'Job other company'})
        user=self.env['res.users'].create({'name':'Other company job salesperson','login':'job_other_company_user','company_id':other.id,'company_ids':[fields.Command.set(other.ids)],'group_ids':[fields.Command.set([self.env.ref('sales_team.group_sale_salesman_all_leads').id])]})
        with self.assertRaises(AccessError):job.with_user(user).with_context(allowed_company_ids=other.ids).read(['scope'])

    def test_cancel_unlinked_order_archives_only_job_linkage_task(self):
        order=self.order()
        unrelated=order.activity_schedule('mail.mail_activity_data_todo',user_id=self.user.id,summary='Unrelated customer follow-up')
        order._action_cancel()
        self.assertFalse(order.activity_ids.filtered(lambda a:a.activity_type_id==self.env.ref('custom_crm_sales.activity_job_linkage')))
        self.assertIn(unrelated,order.activity_ids)

    def test_job_linked_cancelled_order_cannot_be_deleted(self):
        order=self.order();self.link(order)
        order._action_cancel()
        with self.assertRaises(UserError):order.unlink()

    def test_new_anchor_kinds_work_like_building(self):
        for kind in ('crane','elevator','vehicle'):
            with self.subTest(anchor=kind):
                anchor=self.env['esg.job.anchor'].create({'name':'Test %s'%kind,'company_id':self.company.id,'kind':kind,'reference':'TEST-%s'%kind.upper()})
                order=self.order(kind,esg_job_anchor_id=anchor.id)
                job=self.link(order)
                self.assertEqual(job.anchor_kind,kind)
                self.assertEqual(job.anchor_id,anchor)
                self.assertTrue(order.esg_operations_released)

    def test_sales_order_only_service_type_skips_job_linkage_nudge(self):
        service_type=self.env.ref('custom_crm_sales.service_type_manpower')
        service_type.esg_end_document_type='sales_order'
        order=self.order(accepted=False,confirmed=False)
        order.esg_service_type_id=service_type.id
        order.action_confirm()
        self.assertFalse(order.activity_ids.filtered(lambda a:a.activity_type_id==self.env.ref('custom_crm_sales.activity_job_linkage')))
        self.assertFalse(order._esg_job_linkage_expected())
        service_type.esg_end_document_type='service_order'
