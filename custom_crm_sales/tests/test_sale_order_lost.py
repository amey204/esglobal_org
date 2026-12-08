from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestSaleOrderLostStage(TransactionCase):
    """When a customer declines a quotation from the portal, the linked
    opportunity must move to that COMPANY's own "Client rejects" pipeline
    stage - looked up dynamically by name + team, never a hardcoded stage id,
    since every company clones its own copy of the pipeline."""

    def setUp(self):
        super().setUp()
        self.company_a = self.env['res.company'].create({'name': 'ESG Lost Stage Co A'})
        self.company_b = self.env['res.company'].create({'name': 'ESG Lost Stage Co B'})
        self.team_a = self.env['crm.team'].create({'name': 'Sales A', 'company_id': self.company_a.id})
        self.team_b = self.env['crm.team'].create({'name': 'Sales B', 'company_id': self.company_b.id})
        # Same stage NAME in both companies' pipelines, but distinct records -
        # exactly like the real per-company cloned pipeline.
        self.stage_other_a = self.env['crm.stage'].create({
            'name': 'Quotation issued', 'sequence': 11, 'team_ids': [fields.Command.link(self.team_a.id)],
        })
        self.stage_rejects_a = self.env['crm.stage'].create({
            'name': 'Client rejects', 'sequence': 14, 'team_ids': [fields.Command.link(self.team_a.id)],
        })
        self.stage_rejects_b = self.env['crm.stage'].create({
            'name': 'Client rejects', 'sequence': 14, 'team_ids': [fields.Command.link(self.team_b.id)],
        })
        self.partner = self.env['res.partner'].create({'name': 'Lost stage test customer'})
        self.product = self.env['product.product'].create({
            'name': 'Lost stage test service', 'type': 'service', 'sale_ok': True, 'list_price': 100,
        })

    def lead(self, company, team, **values):
        data = {
            'name': 'Lost stage test opportunity', 'type': 'opportunity',
            'company_id': company.id, 'team_id': team.id, 'partner_id': self.partner.id,
        }
        data.update(values)
        return self.env['crm.lead'].create(data)

    def order(self, lead, company):
        # Linking opportunity_id at create/write time goes through the (unrelated)
        # pre-quote completion gate - irrelevant to this stage-lookup test, so set
        # it directly rather than pulling in that whole subsystem's setup.
        order = self.env['sale.order'].create({
            'partner_id': self.partner.id, 'company_id': company.id, 'team_id': False,
            'order_line': [fields.Command.create({'product_id': self.product.id, 'product_uom_qty': 1})],
        })
        self.env.cr.execute('UPDATE sale_order SET opportunity_id = %s WHERE id = %s', [lead.id, order.id])
        order.invalidate_recordset(['opportunity_id'])
        return order

    def test_decline_moves_opportunity_to_this_companys_own_reject_stage(self):
        lead = self.lead(self.company_a, self.team_a, stage_id=self.stage_other_a.id)
        order = self.order(lead, self.company_a)
        order._esg_mark_opportunity_lost_from_portal_decline()
        self.assertEqual(lead.stage_id, self.stage_rejects_a,
                          'Must land on company A\'s OWN "Client rejects" stage record, not any other company\'s.')

    def test_different_companies_resolve_to_their_own_distinct_stage_record(self):
        lead_a = self.lead(self.company_a, self.team_a)
        order_a = self.order(lead_a, self.company_a)
        lead_b = self.lead(self.company_b, self.team_b)
        order_b = self.order(lead_b, self.company_b)
        order_a._esg_mark_opportunity_lost_from_portal_decline()
        order_b._esg_mark_opportunity_lost_from_portal_decline()
        self.assertEqual(lead_a.stage_id, self.stage_rejects_a)
        self.assertEqual(lead_b.stage_id, self.stage_rejects_b)
        self.assertNotEqual(lead_a.stage_id, lead_b.stage_id, 'Each company must resolve to its OWN stage record.')

    def test_no_op_without_a_matching_opportunity(self):
        order = self.env['sale.order'].create({
            'partner_id': self.partner.id, 'company_id': self.company_a.id, 'team_id': False,
            'order_line': [fields.Command.create({'product_id': self.product.id, 'product_uom_qty': 1})],
        })
        order._esg_mark_opportunity_lost_from_portal_decline()  # must not raise

    def test_no_op_when_team_has_no_matching_stage_name(self):
        team_no_reject_stage = self.env['crm.team'].create({'name': 'Sales C', 'company_id': self.company_a.id})
        lead = self.lead(self.company_a, team_no_reject_stage, stage_id=self.stage_other_a.id)
        order = self.order(lead, self.company_a)
        order._esg_mark_opportunity_lost_from_portal_decline()
        self.assertEqual(lead.stage_id, self.stage_other_a, 'No matching stage for this team - must stay put, not error or pick another company\'s stage.')
