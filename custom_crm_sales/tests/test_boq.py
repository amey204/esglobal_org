from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, tagged

from .common import EsgSeededDataCase


@tagged('post_install', '-at_install')
class TestBoq(EsgSeededDataCase):
    def setUp(self):
        super().setUp()
        self.env.company.esg_prequote_enabled = False
        if 'esg_kyc_gate_enabled' in self.env.company._fields:
            self.env.company.esg_kyc_gate_enabled = False
        self.manpower = self.env.ref('custom_crm_sales.service_type_manpower')
        self.product = self.env['product.product'].create({
            'name': 'BOQ test service', 'type': 'service', 'sale_ok': True, 'list_price': 100,
        })
        # A separate product used only to satisfy the "has a product in the requirement line"
        # gate on quotation creation - kept distinct from self.product so it never collides
        # with the BOQ auto-sync (self.product already gets a manually-created BOQ line in
        # most tests via self.boq_line()).
        self.requirement_product = self.env['product.product'].create({
            'name': 'BOQ test requirement filler', 'type': 'service', 'sale_ok': True, 'list_price': 10,
        })
        self.partner = self.env['res.partner'].create({'name': 'BOQ test customer'})
        self.user = self.env['res.users'].create({
            'name': 'BOQ prequote reviewer', 'login': 'boq_prequote_reviewer',
            'company_id': self.env.company.id, 'company_ids': [fields.Command.set(self.env.company.ids)],
            'group_ids': [fields.Command.set([self.env.ref('sales_team.group_sale_salesman_all_leads').id])],
        })
        self.wage = self.env['product.product'].create({
            'name': 'Welder wage', 'default_code': 'MI-WLD', 'type': 'service',
            'sale_ok': False, 'standard_price': 20, 'list_price': 35,
        })
        self.visa = self.env['product.product'].create({
            'name': 'Visa cost', 'default_code': 'MI-VISA', 'type': 'service',
            'sale_ok': False, 'standard_price': 150, 'list_price': 200,
        })
        self.env['esg.service.bom.line'].create({
            'product_tmpl_id': self.product.product_tmpl_id.id, 'component_id': self.wage.id,
            'quantity': 2, 'unit_cost': 20, 'unit_price': 35,
        })
        self.env['esg.service.bom.line'].create({
            'product_tmpl_id': self.product.product_tmpl_id.id, 'component_id': self.visa.id,
            'quantity': 1, 'unit_cost': 150, 'unit_price': 200,
        })

    def lead(self, **values):
        data = {
            'name': 'BOQ test opportunity', 'type': 'opportunity', 'team_id': False,
            'partner_id': self.partner.id, 'esg_service_type_id': self.manpower.id,
            'user_id': self.user.id, 'esg_scope': 'Scope for BOQ tests',
        }
        data.update(values)
        return self.env['crm.lead'].create(data)

    def complete_checks(self, lead):
        lead.action_esg_start_prequote()
        for check in lead.esg_prequote_check_ids:
            check.with_user(self.user).action_complete()

    def boq_line(self, lead, **values):
        data = {'lead_id': lead.id, 'product_id': self.product.id, 'quantity': 1, 'unit_cost': 0, 'unit_price': 0}
        data.update(values)
        return self.env['esg.boq.line'].create(data)

    def test_product_bom_totals(self):
        self.assertEqual(self.product.product_tmpl_id.esg_bom_cost_total, 190)
        self.assertEqual(self.product.product_tmpl_id.esg_bom_price_total, 270)
        self.assertAlmostEqual(self.product.product_tmpl_id.esg_bom_margin_percent, (270 - 190) / 270 * 100, places=2)

    def test_manpower_requirement_product_autosyncs_boq_line(self):
        lead = self.lead()
        self.assertFalse(lead.esg_boq_line_ids)
        self.env['crm.manpower.requirement'].create({
            'lead_id': lead.id, 'product_id': self.product.id, 'manpower_category': 'Welder', 'quantity': 4,
        })
        self.assertEqual(len(lead.esg_boq_line_ids), 1)
        boq_line = lead.esg_boq_line_ids
        self.assertEqual(boq_line.product_id, self.product)
        self.assertEqual(len(boq_line.component_line_ids), 2)
        # A second manpower row for the SAME product must not duplicate the BOQ line.
        self.env['crm.manpower.requirement'].create({
            'lead_id': lead.id, 'product_id': self.product.id, 'manpower_category': 'Welder (batch 2)', 'quantity': 2,
        })
        self.assertEqual(len(lead.esg_boq_line_ids), 1)

    def test_load_bom_from_product_expands_components(self):
        line = self.boq_line(self.lead())
        line.action_load_bom_from_product()
        self.assertEqual(len(line.component_line_ids), 2)
        self.assertEqual(line.component_cost_total, 190)
        self.assertEqual(line.component_price_total, 270)

    def test_apply_components_to_rate(self):
        line = self.boq_line(self.lead())
        line.action_load_bom_from_product()
        line.action_apply_components_to_rate()
        self.assertEqual(line.unit_cost, 190)
        self.assertEqual(line.unit_price, 270)
        self.assertEqual(line.cost_total, 190 * line.quantity)

    def test_apply_markup_to_components(self):
        line = self.boq_line(self.lead())
        line.action_load_bom_from_product()
        line.markup_percent = 50
        line.action_apply_markup_to_components()
        for component in line.component_line_ids:
            self.assertAlmostEqual(component.unit_price, component.unit_cost * 1.5, places=2)

    def test_clear_components_builds_ad_hoc(self):
        line = self.boq_line(self.lead())
        line.action_load_bom_from_product()
        self.assertTrue(line.component_line_ids)
        line.action_clear_components()
        self.assertFalse(line.component_line_ids)

    def test_below_minimum_margin_is_flagged(self):
        self.manpower.margin_min_percent = 40
        lead = self.lead()
        line = self.boq_line(lead, unit_cost=80, unit_price=100)  # 20% margin, below 40% minimum
        self.assertTrue(line.below_margin_min)
        self.assertEqual(line.status, 'below_min')
        self.assertTrue(lead.esg_below_margin_min)

    def test_above_minimum_margin_is_not_flagged(self):
        self.manpower.margin_min_percent = 10
        lead = self.lead()
        line = self.boq_line(lead, unit_cost=50, unit_price=100)  # 50% margin
        self.assertFalse(line.below_margin_min)
        self.assertEqual(line.status, 'ok')
        self.assertFalse(lead.esg_below_margin_min)

    def test_save_as_product_rate_requires_sales_manager(self):
        line = self.boq_line(self.lead())
        line.action_load_bom_from_product()
        salesman = self.env['res.users'].create({
            'name': 'BOQ salesman', 'login': 'boq_salesman',
            'group_ids': [fields.Command.set([self.env.ref('sales_team.group_sale_salesman_all_leads').id])],
        })
        with self.assertRaises(AccessError):
            line.with_user(salesman).action_save_as_product_rate()

    def test_save_as_product_rate_updates_product(self):
        line = self.boq_line(self.lead(), unit_cost=175, unit_price=260)
        line.action_load_bom_from_product()
        line.action_save_as_product_rate()
        # The line keeps the 260 and 175 typed on it -- a rate entered on a deal
        # is an override. The PRODUCT is a different question: with a BOM behind
        # it its rate is built from that BOM, so what the product ends up with
        # is the breakdown just saved onto it, not this deal's figure. The
        # earlier expectation of 260 had a deal setting the product master.
        self.assertEqual(line.unit_price, 260)
        self.assertEqual(line.unit_cost, 175)
        self.assertEqual(self.product.product_tmpl_id.list_price, line.component_price_total)
        # Only the selling side is built from the BOM. The product's standard
        # cost is not derived from it, so the deal's cost seeds it.
        self.assertEqual(self.product.product_tmpl_id.standard_price, 175)
        self.assertEqual(len(self.product.product_tmpl_id.esg_bom_line_ids), 2)

    def test_quotation_context_copies_boq_snapshot(self):
        lead = self.lead()
        self.boq_line(lead, unit_cost=80, unit_price=120, is_bundle=False)
        ctx = lead._prepare_opportunity_quotation_context()
        self.assertEqual(len(ctx['default_esg_boq_line_ids']), 1)
        snapshot_vals = ctx['default_esg_boq_line_ids'][0][2]
        self.assertEqual(snapshot_vals['unit_cost'], 80)
        self.assertEqual(snapshot_vals['unit_price'], 120)
        self.assertFalse(snapshot_vals['is_bundle'])

    def test_quotation_boq_snapshot_persists_on_order(self):
        lead = self.lead()
        self.env['crm.manpower.requirement'].create({'lead_id': lead.id, 'product_id': self.product.id, 'manpower_category': 'Welder', 'quantity': 1})
        lead.esg_boq_line_ids.write({'unit_cost': 80, 'unit_price': 120})
        self.complete_checks(lead)
        order = self.env['sale.order'].with_context(
            **lead._prepare_opportunity_quotation_context()
        ).create({'partner_id': self.partner.id, 'opportunity_id': lead.id, 'team_id': False})
        self.assertEqual(len(order.esg_boq_line_ids), 1)
        # The assertion carries the line's state because the figure it has been
        # failing with, 70200, is 585 x 120 -- the shape of a quantity that
        # multiplies a price which is already a total. Which of the two it is
        # cannot be read off the total alone.
        ql = order.esg_boq_line_ids
        # A service BOM is the cost of ONE unit of that service, so the line
        # quantity multiplies the 120 entered on the line. The quantity itself
        # is billable hours, derived from the working-days configuration, so it
        # differs between a demo database and a real one -- writing the figure
        # it happened to have here (260) made this test pass on demo data and
        # fail on ES Global's own. What is being asserted is the relationship.
        self.assertEqual(
            order.esg_boq_total_price, ql.quantity * 120,
            'qty=%s unit_price=%s unit_cost=%s charged=%s rule=%s min_charge=%s '
            'min_qty=%s components=%s markup=%s opp_qty=%s opp_price=%s' % (
                ql.quantity, ql.unit_price, ql.unit_cost, ql.esg_charged_quantity,
                ql.esg_charge_rule, ql.esg_minimum_charge, ql.esg_minimum_quantity,
                len(ql.component_line_ids), ql.markup_percent,
                lead.esg_boq_line_ids.quantity, lead.esg_boq_line_ids.unit_price))

    def test_quotation_boq_carries_over_component_breakdown(self):
        lead = self.lead()
        self.env['crm.manpower.requirement'].create({'lead_id': lead.id, 'product_id': self.product.id, 'manpower_category': 'Welder', 'quantity': 1})
        line = lead.esg_boq_line_ids
        line.markup_percent = 30
        self.complete_checks(lead)
        order = self.env['sale.order'].with_context(
            **lead._prepare_opportunity_quotation_context()
        ).create({'partner_id': self.partner.id, 'opportunity_id': lead.id, 'team_id': False})
        order_line = order.esg_boq_line_ids
        self.assertEqual(order_line.markup_percent, 30)
        self.assertEqual(len(order_line.component_line_ids), 2)
        self.assertEqual(order_line.component_cost_total, 190)
        self.assertEqual(order_line.component_price_total, 270)

    def test_quotation_boq_backfills_components_when_lines_exist_but_empty(self):
        """Reproduces the real failure seen in production: the web client's "New Quotation"
        flow can carry the top-level BOQ line (product/quantity/cost, via the context default
        in _prepare_opportunity_quotation_context) through fine while silently dropping its
        NESTED component_line_ids. Simulate that exact shape - a BOQ line already present on
        the order, matching the opportunity's product, but with no components of its own -
        and confirm sale.order.create()'s backfill fills them in from the opportunity anyway."""
        lead = self.lead()
        self.env['crm.manpower.requirement'].create({'lead_id': lead.id, 'product_id': self.product.id, 'manpower_category': 'Welder', 'quantity': 1})
        self.complete_checks(lead)
        self.assertEqual(len(lead.esg_boq_line_ids.component_line_ids), 2)
        order = self.env['sale.order'].create({
            'partner_id': self.partner.id, 'opportunity_id': lead.id, 'team_id': False,
            'esg_boq_line_ids': [(0, 0, {
                'product_id': self.product.id, 'quantity': 1, 'unit_cost': 190, 'unit_price': 270,
            })],
        })
        self.assertEqual(len(order.esg_boq_line_ids), 1)
        self.assertEqual(len(order.esg_boq_line_ids.component_line_ids), 2)
        self.assertEqual(order.esg_boq_line_ids.component_cost_total, 190)
        self.assertEqual(order.esg_boq_line_ids.component_price_total, 270)

    def test_quotation_boq_line_actions_work_same_as_opportunity(self):
        """The quotation's own BOQ & Margin Calculator is fully interactive, matching the
        manager artifact: Load BOM, Apply Markup, Apply to Rate, Save as Product Rate."""
        lead = self.lead()
        self.env['crm.manpower.requirement'].create({'lead_id': lead.id, 'product_id': self.product.id, 'manpower_category': 'Welder', 'quantity': 1})
        self.complete_checks(lead)
        order = self.env['sale.order'].create({
            'partner_id': self.partner.id, 'opportunity_id': lead.id, 'team_id': False,
        })
        order_line = self.env['esg.quotation.boq.line'].create({
            'order_id': order.id, 'product_id': self.product.id, 'quantity': 1,
        })
        order_line.action_load_bom_from_product()
        self.assertEqual(len(order_line.component_line_ids), 2)
        self.assertEqual(order_line.component_cost_total, 190)
        order_line.action_apply_components_to_rate()
        self.assertEqual(order_line.unit_cost, 190)
        self.assertEqual(order_line.unit_price, 270)
        order_line.markup_percent = 50
        order_line.action_apply_markup_to_components()
        for component in order_line.component_line_ids:
            self.assertAlmostEqual(component.unit_price, component.unit_cost * 1.5, places=2)
        order_line.action_save_as_product_rate()
        self.assertEqual(self.product.product_tmpl_id.list_price, order_line.unit_price)
        order_line.action_clear_components()
        self.assertFalse(order_line.component_line_ids)

    def test_quotation_boq_can_add_a_new_product_directly(self):
        """At quotation level, any other saleable service product can be added to the BOQ
        directly, same as the opportunity's BOQ ("Start here" in the artifact), on top of
        whatever the opportunity's own BOQ already carried over automatically."""
        lead = self.lead()
        self.env['crm.manpower.requirement'].create({'lead_id': lead.id, 'product_id': self.product.id, 'manpower_category': 'Welder', 'quantity': 1})
        self.complete_checks(lead)
        order = self.env['sale.order'].create({
            'partner_id': self.partner.id, 'opportunity_id': lead.id, 'team_id': False,
        })
        # The opportunity's BOQ line (and its component breakdown) is copied over automatically.
        self.assertEqual(len(order.esg_boq_line_ids), 1)
        self.assertEqual(order.esg_boq_line_ids.product_id, self.product)
        self.assertEqual(len(order.esg_boq_line_ids.component_line_ids), 2)
        other_product = self.env['product.product'].create({
            'name': 'Another BOQ test service', 'type': 'service', 'sale_ok': True, 'list_price': 50,
        })
        self.env['esg.quotation.boq.line'].create({
            'order_id': order.id, 'product_id': other_product.id, 'quantity': 1,
        })
        self.assertEqual(len(order.esg_boq_line_ids), 2)
        self.assertEqual(set(order.esg_boq_line_ids.mapped('product_id')), {self.product, other_product})

    def test_deleting_manpower_requirement_removes_boq_line(self):
        lead = self.lead()
        req = self.env['crm.manpower.requirement'].create({
            'lead_id': lead.id, 'product_id': self.product.id, 'manpower_category': 'Welder', 'quantity': 2,
        })
        self.assertEqual(len(lead.esg_boq_line_ids), 1)
        req.unlink()
        self.assertFalse(lead.esg_boq_line_ids)

    def test_boq_line_kept_while_another_requirement_still_uses_the_product(self):
        lead = self.lead()
        req1 = self.env['crm.manpower.requirement'].create({
            'lead_id': lead.id, 'product_id': self.product.id, 'manpower_category': 'Welder', 'quantity': 2,
        })
        req2 = self.env['crm.manpower.requirement'].create({
            'lead_id': lead.id, 'product_id': self.product.id, 'manpower_category': 'Welder (batch 2)', 'quantity': 1,
        })
        self.assertEqual(len(lead.esg_boq_line_ids), 1)
        req1.unlink()
        self.assertEqual(len(lead.esg_boq_line_ids), 1, 'BOQ line must stay while req2 still needs the product')
        req2.unlink()
        self.assertFalse(lead.esg_boq_line_ids)

    def test_switching_requirement_product_removes_old_boq_line(self):
        lead = self.lead()
        other = self.env['product.product'].create({'name': 'Other BOQ product', 'type': 'service', 'sale_ok': True})
        req = self.env['crm.manpower.requirement'].create({
            'lead_id': lead.id, 'product_id': self.product.id, 'manpower_category': 'Welder', 'quantity': 2,
        })
        req.product_id = other.id
        self.assertEqual(lead.esg_boq_line_ids.mapped('product_id'), other)

    def test_positive_quantity_required_on_component(self):
        line = self.boq_line(self.lead())
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.env['esg.boq.component.line'].create({
                'boq_line_id': line.id, 'component_id': self.wage.id, 'quantity': 0,
            })


class TestProductMarginCalculator(EsgSeededDataCase):
    """Product-level BOM & margin calculator: cost build-up, pricing method, policy/validity."""

    def setUp(self):
        super().setUp()
        self.manpower = self.env.ref('custom_crm_sales.service_type_manpower')
        self.vendor = self.env['res.partner'].create({'name': 'Visa Vendor LLC'})
        self.own_item = self.env['product.product'].create({
            'name': 'Welder wage', 'type': 'service', 'sale_ok': False,
            'standard_price': 20, 'list_price': 35,
        })
        self.vendor_item = self.env['product.product'].create({
            'name': 'Visa cost', 'type': 'service', 'sale_ok': False,
            'standard_price': 150, 'list_price': 200,
        })
        self.env['product.supplierinfo'].create({
            'partner_id': self.vendor.id, 'product_tmpl_id': self.vendor_item.product_tmpl_id.id, 'price': 150,
        })
        self.service = self.env['product.product'].create({
            'name': 'Margin calc test service', 'type': 'service', 'sale_ok': True, 'list_price': 100,
        })
        # The figures below are a no-overhead, no-markup baseline, and each test
        # adds the one step it is about. Both percentages can carry a default
        # from company configuration, which is zero on a demo database and need
        # not be on a real one -- so leaving them unstated made these tests
        # assert arithmetic that only held on demo data.
        self.service.product_tmpl_id.write({
            'esg_overhead_percent': 0.0, 'esg_markup_percent': 0.0})
        self.env['esg.service.bom.line'].create({
            'product_tmpl_id': self.service.product_tmpl_id.id, 'component_id': self.own_item.id,
            'quantity': 2, 'unit_cost': 20, 'unit_price': 35,
        })
        self.vendor_bom_line = self.env['esg.service.bom.line'].create({
            'product_tmpl_id': self.service.product_tmpl_id.id, 'component_id': self.vendor_item.id,
            'quantity': 1, 'unit_cost': 150, 'unit_price': 200,
        })

    def test_cost_buildup_splits_own_and_vendor(self):
        # Source is what splits own cost from third-party cost, and it does not
        # follow from having a supplier: the same component can be our own crew
        # on one service and a subcontractor on another. It is set here rather
        # than in the fixture because marking it third-party changes how the
        # component is priced, and the other tests in this file share that
        # fixture and are not about sourcing.
        self.vendor_bom_line.write({
            'esg_source_type': 'vendor', 'esg_vendor_id': self.vendor.id})
        tmpl = self.service.product_tmpl_id
        self.assertEqual(tmpl.esg_bom_own_cost_total, 40)
        self.assertEqual(tmpl.esg_bom_vendor_cost_total, 150)

    def test_overhead_percent_applies_to_total_cost(self):
        tmpl = self.service.product_tmpl_id
        tmpl.esg_overhead_percent = 10
        self.assertAlmostEqual(tmpl.esg_total_cost_with_overhead, 190 * 1.1, places=2)

    def test_pricing_method_markup_computes_client_rate(self):
        tmpl = self.service.product_tmpl_id
        # The lines sell for 2 x 35 + 200 = 270, and the markup applies to that,
        # not to the 190 they cost. Pricing off cost meant a markup set on every
        # component moved the client rate not at all.
        tmpl.write({'esg_pricing_method': 'markup', 'esg_markup_percent': 25})
        self.assertAlmostEqual(tmpl.esg_client_rate, 270 * 1.25, places=2)
        self.assertAlmostEqual(tmpl.esg_client_margin_percent, 43.70, places=2)

    def test_pricing_method_target_rate_computes_margin(self):
        tmpl = self.service.product_tmpl_id
        tmpl.write({'esg_pricing_method': 'target', 'esg_target_rate': 250})
        self.assertEqual(tmpl.esg_client_rate, 250)
        self.assertAlmostEqual(tmpl.esg_client_margin_percent, (250 - 190) / 250 * 100, places=2)

    def test_margin_policy_uses_tagged_service_type_minimum(self):
        # 50%, because the rate is built from what the lines sell for: at a 10%
        # markup this service already earns 36% over its cost, so a 30% floor
        # would be cleared and the test would assert nothing.
        self.manpower.margin_min_percent = 50
        tmpl = self.service.product_tmpl_id
        tmpl.esg_service_type_ids = [fields.Command.set(self.manpower.ids)]
        tmpl.write({'esg_pricing_method': 'markup', 'esg_markup_percent': 10})  # 36%, under the floor
        # Assert what governs, not the number: the minimum in force is the one
        # on the tagged service type, and this rate falls under it.
        self.assertEqual(tmpl.esg_margin_policy_min, self.manpower.margin_min_percent)
        self.assertLess(tmpl.esg_client_margin_percent, tmpl.esg_margin_policy_min)
        self.assertFalse(tmpl.esg_margin_policy_ok)
        tmpl.esg_markup_percent = 100  # comfortably above policy
        self.assertTrue(tmpl.esg_margin_policy_ok)

    def test_rate_validity_flags_expired_vendor_price(self):
        self.vendor_bom_line.write({
            'esg_source_type': 'vendor', 'esg_vendor_id': self.vendor.id})
        tmpl = self.service.product_tmpl_id
        self.assertTrue(tmpl.esg_rate_validity_ok)
        self.env['product.supplierinfo'].search([
            ('product_tmpl_id', '=', self.vendor_item.product_tmpl_id.id),
        ]).date_end = fields.Date.today() - timedelta(days=1)
        self.assertFalse(tmpl.esg_rate_validity_ok)
