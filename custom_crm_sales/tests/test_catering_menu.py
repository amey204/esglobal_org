# -*- coding: utf-8 -*-
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestCateringMenu(TransactionCase):
    """The requirement sheet and the menu travel from the opportunity to the quotation."""

    def setUp(self):
        super().setUp()
        # These tests are about what travels to the quotation, not about
        # whether the opportunity is ready to quote -- that guard has its own
        # tests in test_enquiry_prequote.
        guard = patch.object(type(self.env['crm.lead']), '_esg_assert_prequote_ready',
                             lambda leads: None)
        guard.start()
        self.addCleanup(guard.stop)
        self.company = self.env.company
        self.company.esg_portal_offer_template = 'catering'
        self.partner = self.env['res.partner'].create({'name': 'Canteen client'})
        self.lead = self.env['crm.lead'].create({
            'name': 'Factory canteen', 'type': 'opportunity', 'team_id': False,
            'company_id': self.company.id, 'partner_id': self.partner.id,
            'esg_cat_headcount': 320, 'esg_cat_min_headcount': 300,
            'esg_cat_lunch': True, 'esg_cat_dinner': True,
            'esg_cat_kitchen': 'central', 'esg_cat_drops_per_day': 2,
            'esg_cat_menu_line_ids': [
                (0, 0, {'day': 1, 'meal': 'lunch', 'dish': 'Chicken biryani'}),
                (0, 0, {'day': 1, 'meal': 'lunch', 'dish': 'Dal tadka', 'is_veg': True}),
                (0, 0, {'day': 1, 'meal': 'dinner', 'dish': 'Fish curry', 'feedback': 'rejected'}),
            ],
        })

    def test_lead_is_catering_by_company(self):
        self.assertTrue(self.lead.esg_is_catering)
        self.assertEqual(self.lead.esg_cat_meals_per_day, 2)

    def test_quotation_carries_the_requirement_and_menu(self):
        order = self.env['sale.order'].create({
            'partner_id': self.partner.id, 'opportunity_id': self.lead.id})
        self.assertEqual(order.esg_cat_headcount, 320)
        self.assertEqual(order.esg_cat_min_headcount, 300)
        self.assertEqual(order.esg_cat_kitchen, 'central')
        self.assertEqual(len(order.esg_cat_menu_line_ids), 3)

    def test_rejected_dishes_are_never_offered(self):
        order = self.env['sale.order'].create({
            'partner_id': self.partner.id, 'opportunity_id': self.lead.id})
        days = order._esg_cat_menu_days()
        self.assertEqual(days, [(1, [('Lunch', ['Chicken biryani', 'Dal tadka (V)'])])])

    def test_other_companies_do_not_get_the_catering_steps(self):
        self.company.esg_portal_offer_template = 'standard'
        self.assertFalse(self.lead.esg_is_catering)

    def test_quotation_carries_the_terms_lists(self):
        self.lead.write({
            'esg_cat_mandate_cutoff': '16:00 the day before',
            'esg_cat_mix_ids': [(0, 0, {'group': 'south_asian', 'share': 60}),
                                (0, 0, {'group': 'filipino', 'share': 40})],
            'esg_cat_site_ids': [(0, 0, {'name': 'Camp A', 'headcount': 200, 'lunch': True})],
            'esg_cat_extra_ids': [(0, 0, {'name': 'Packed lunch', 'rate': 9.5})],
        })
        self.assertEqual(self.lead.esg_cat_mix_total, 100)
        self.assertEqual(self.lead.esg_cat_mix_ids[0].heads, 192)
        order = self.env['sale.order'].create({
            'partner_id': self.partner.id, 'opportunity_id': self.lead.id})
        self.assertEqual(order.esg_cat_mandate_cutoff, '16:00 the day before')
        self.assertEqual(len(order.esg_cat_mix_ids), 2)
        self.assertEqual(order.esg_cat_site_ids.name, 'Camp A')
        self.assertEqual(order.esg_cat_extra_ids.rate, 9.5)
        self.assertEqual(len(self.lead.esg_cat_mix_ids), 2, 'the opportunity keeps its own')

    def test_margin_at_the_minimum_headcount(self):
        """Fixed costs do not shrink with heads, so the margin does."""
        product = self.env['product.product'].create({'name': 'Lunch (test)', 'type': 'service'})
        self.env['esg.boq.line'].create({
            'lead_id': self.lead.id, 'product_id': product.id, 'quantity': 1.0,
            'unit_cost': 79200.0, 'unit_price': 103680.0})
        self.lead.esg_cat_fixed_cost = 13560.0
        self.assertAlmostEqual(self.lead.esg_cat_margin_quoted, 23.6, places=1)
        self.assertAlmostEqual(self.lead.esg_cat_margin_minimum, 22.7, places=1)
        self.assertEqual(self.lead.esg_cat_breakeven_heads, 115)
