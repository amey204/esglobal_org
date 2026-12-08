# -*- coding: utf-8 -*-
"""BOQ costing: the editable margin, and the roll-up to Service Required."""
from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged

from .common import EsgSeededDataCase


@tagged('post_install', '-at_install')
class TestBoqCosting(EsgSeededDataCase):

    def setUp(self):
        super().setUp()
        self.company = self.env.company
        self.product = self.env['product.product'].create({
            'name': 'Welder (hour)', 'type': 'service'})
        self.lead = self.env['crm.lead'].create({
            'name': 'BOQ costing opportunity', 'type': 'opportunity',
            'team_id': False, 'company_id': self.company.id})

    def _boq(self, **kw):
        vals = {'lead_id': self.lead.id, 'product_id': self.product.id,
                'quantity': 10.0, 'unit_cost': 100.0, 'unit_price': 125.0}
        vals.update(kw)
        return self.env['esg.boq.line'].create(vals)

    # --- a bundle is costed from its components --------------------------
    def test_a_bundle_follows_its_components(self):
        """The rate on a bundle line is the roll-up, not what the product said.

        This drifted in practice: a line created by the requirement sync kept
        the product's rate while its own components added up to something
        else, and the opportunity totals then reported a margin nobody had
        quoted.
        """
        self.product.product_tmpl_id.esg_product_kind = 'bundle'
        part = self.env['product.product'].create({
            'name': 'Welding consumables', 'type': 'service'})
        line = self._boq()
        self.env['esg.boq.component.line'].create({
            'boq_line_id': line.id, 'component_id': part.id,
            'quantity': 2.0, 'unit_cost': 30.0, 'unit_price': 40.0})
        self.assertAlmostEqual(line.unit_cost, 60.0, places=2,
                               msg='2 x 30, not the 100 the line was created with')
        self.assertAlmostEqual(line.unit_price, 80.0, places=2)

    def test_a_standalone_item_keeps_the_rate_it_was_given(self):
        """No components, so there is nothing to derive it from."""
        self.product.product_tmpl_id.esg_product_kind = 'single'
        line = self._boq()
        line.unit_cost = 250.0
        self.assertAlmostEqual(line.unit_cost, 250.0, places=2)
        self.assertAlmostEqual(line.unit_price, 125.0, places=2)

    def test_a_bundle_with_no_components_keeps_the_product_rate(self):
        """Nothing to roll up yet is not a reason to price the line at zero."""
        self.product.product_tmpl_id.esg_product_kind = 'bundle'
        line = self._boq()
        self.assertAlmostEqual(line.unit_price, 125.0, places=2)

    def test_editing_a_component_keeps_the_service_overhead_and_rate(self):
        """A catering meal carries factory recovery on top of its components.

        Editing a component used to sync the line to the bare components:
        the overhead fell out of the cost and, with no component sell prices,
        the rate went to zero.
        """
        self.product.product_tmpl_id.esg_overhead_percent = 10.0
        part = self.env['product.product'].create({
            'name': 'Transport per meal', 'type': 'service'})
        line = self._boq()
        self.env['esg.boq.component.line'].create({
            'boq_line_id': line.id, 'lead_id': self.lead.id, 'component_id': part.id,
            'quantity': 2.0, 'unit_cost': 30.0})
        self.assertAlmostEqual(line.unit_cost, 66.0, places=2, msg='60 + 10% overhead')
        self.assertAlmostEqual(line.unit_price, 125.0, places=2,
                               msg='no component prices itself, so the rate stands')

    def test_cost_split_reconciles_to_the_lines(self):
        """Own plus third party is what the lines cost, overhead included."""
        self.product.product_tmpl_id.esg_overhead_percent = 10.0
        own = self.env['product.product'].create({'name': 'Kitchen labour', 'type': 'service'})
        bought = self.env['product.product'].create({'name': 'Hired vans', 'type': 'service'})
        line = self._boq()
        Component = self.env['esg.boq.component.line']
        Component.create({'boq_line_id': line.id, 'lead_id': self.lead.id,
                          'component_id': own.id, 'quantity': 1.0, 'unit_cost': 40.0})
        Component.create({'boq_line_id': line.id, 'lead_id': self.lead.id,
                          'component_id': bought.id, 'quantity': 1.0, 'unit_cost': 60.0,
                          'source_type': 'vendor'})
        self.assertAlmostEqual(line.cost_total, 1100.0, places=2, msg='10 x (100 + 10%)')
        self.assertAlmostEqual(self.lead.esg_boq_own_cost_total, 440.0, places=2)
        self.assertAlmostEqual(self.lead.esg_boq_vendor_cost_total, 660.0, places=2)
        self.assertAlmostEqual(
            self.lead.esg_boq_own_cost_total + self.lead.esg_boq_vendor_cost_total,
            self.lead.esg_boq_total_cost, places=2)

    # --- the margin has to be typeable -----------------------------------
    def test_margin_is_computed_from_the_rate(self):
        line = self._boq()
        self.assertAlmostEqual(line.margin_percent, 20.0, places=2,
                               msg='(125 - 100) / 125 = 20%')

    def test_typing_a_target_margin_works_the_rate_back(self):
        line = self._boq()
        line.margin_percent = 25.0
        self.assertAlmostEqual(line.unit_price, 133.33, places=2,
                               msg='100 / (1 - 0.25)')
        self.assertAlmostEqual(line.margin_percent, 25.0, places=2,
                               msg='and the margin still reads back as typed')

    def test_a_margin_of_100_percent_is_refused(self):
        """There is no finite rate at 100%; say so rather than ignore it."""
        line = self._boq()
        with self.assertRaises(ValidationError):
            line.margin_percent = 100.0

    def test_pass_through_keeps_its_rate(self):
        line = self._boq(esg_charge_rule='pass_through')
        line.margin_percent = 30.0
        self.assertAlmostEqual(line.price_total, line.cost_total, places=2,
                               msg='Recovered at actual: a margin cannot be forced on.')

    # --- source and vendor belong on the line -----------------------------
    def test_own_resource_carries_no_vendor(self):
        vendor = self.env['res.partner'].create({'name': 'Some Vendor', 'supplier_rank': 1})
        line = self._boq(esg_source_type='vendor', esg_vendor_id=vendor.id)
        line.esg_source_type = 'internal'
        line._onchange_esg_source_type()
        self.assertFalse(line.esg_vendor_id)

    # --- the BOQ must surface on the customer-facing line ------------------
    # --- the row is the control, per the artifact ------------------------
    def _requirement(self, product):
        service_type = self.env['esg.crm.service.type'].search([], limit=1)
        return self.env['esg.crm.service.requirement'].create({
            'lead_id': self.lead.id, 'name': 'Supply %s' % product.name,
            'product_id': product.id, 'quantity': 1.0,
            'service_type_id': service_type.id if service_type else False,
        })

    def test_a_row_opens_its_own_boq(self):
        """The artifact says "click a row above to open its BOM", so the row
        button must do the selecting - not a separate dropdown."""
        other = self.env['product.product'].create({
            'name': 'Grinder (hour)', 'type': 'service'})
        self._requirement(self.product)
        self._requirement(other)
        first = self._boq()
        second = self._boq(product_id=other.id)
        self.assertFalse(self.lead.esg_boq_selected_service_line_id)

        second.action_esg_open_boq()
        self.assertEqual(self.lead.esg_boq_selected_service_line_id, second)
        self.assertTrue(second.esg_is_selected)
        self.assertFalse(first.esg_is_selected)

        # clicking the other row moves the selection, with no dropdown involved
        first.action_esg_open_boq()
        self.assertEqual(self.lead.esg_boq_selected_service_line_id, first)
        self.assertFalse(second.esg_is_selected)

    def test_a_row_off_the_requirements_says_so_instead_of_failing(self):
        """A BOQ row whose service has left Service Required cannot be costed.
        It must explain itself rather than raise the constraint's wording."""
        orphan = self._boq()
        self.assertFalse(orphan.esg_can_be_costed)
        with self.assertRaises(UserError):
            orphan.action_esg_open_boq()

    def test_boq_cost_rolls_up_to_the_requirement(self):
        service_type = self.env['esg.crm.service.type'].search([], limit=1)
        requirement = self.env['esg.crm.service.requirement'].create({
            'lead_id': self.lead.id, 'name': 'Supply welders',
            'quantity': 1.0,
            'service_type_id': service_type.id if service_type else False,
        })
        self.assertEqual(requirement.esg_cost_total, 0.0)
        self._boq(esg_requirement_id=requirement.id)
        self.assertAlmostEqual(requirement.esg_cost_total, 1000.0, places=2)
        self.assertAlmostEqual(requirement.esg_price_total, 1250.0, places=2)
        # a second BOQ service must move the figure, which is the whole point
        self._boq(esg_requirement_id=requirement.id, quantity=5.0,
                  unit_cost=20.0, unit_price=30.0)
        self.assertAlmostEqual(requirement.esg_cost_total, 1100.0, places=2)
        self.assertAlmostEqual(requirement.esg_price_total, 1400.0, places=2)
        self.assertEqual(requirement.esg_boq_line_count, 2)


@tagged('post_install', '-at_install')
class TestQuotationBoqMargin(EsgSeededDataCase):
    """Quotation BOQ must use the same target-margin math as its opportunity."""

    def setUp(self):
        super().setUp()
        self.product = self.env['product.product'].create({
            'name': 'Quotation BOQ service', 'type': 'service',
        })
        self.order = self.env['sale.order'].create({
            'partner_id': self.env['res.partner'].create({'name': 'Quotation BOQ customer'}).id,
            'team_id': False,
        })

    def test_target_margin_updates_quotation_rate_and_reports_actual_margin(self):
        line = self.env['esg.quotation.boq.line'].create({
            'order_id': self.order.id,
            'product_id': self.product.id,
            'quantity': 10.0,
            'unit_cost': 100.0,
            'unit_price': 125.0,
        })
        self.assertAlmostEqual(line.margin_percent, 20.0, places=2)
        line.margin_percent = 25.0
        self.assertAlmostEqual(line.unit_price, 133.33, places=2)
        self.assertAlmostEqual(line.margin_percent, 25.0, places=2)

    def test_minimum_quantity_reports_the_achieved_target_margin(self):
        line = self.env['esg.quotation.boq.line'].create({
            'order_id': self.order.id,
            'product_id': self.product.id,
            'quantity': 2.0,
            'unit_cost': 100.0,
            'unit_price': 50.0,
            'esg_charge_rule': 'minimum_charge',
            'esg_minimum_quantity': 5.0,
        })
        line.margin_percent = 20.0
        self.assertAlmostEqual(line.unit_price, 50.0, places=2)
        self.assertAlmostEqual(line.price_total, 250.0, places=2)
        self.assertAlmostEqual(line.margin_percent, 20.0, places=2)


@tagged('post_install', '-at_install')
class TestProductBoqDrivesSalesPrice(EsgSeededDataCase):
    """The product's BOQ total is its Sales Price.

    The quotation prices from list_price, not from the BOQ, so leaving the two
    to be kept in step by hand means the wrong number can win silently.
    """

    def setUp(self):
        super().setUp()
        self.component = self.env['product.product'].create({
            'name': 'Visa, labour card', 'type': 'service'})
        self.service = self.env['product.template'].create({
            'name': 'ESGlobal HR Service Package', 'type': 'service',
            'list_price': 0.0})

    def _line(self, cost, qty=1.0):
        return self.env['esg.service.bom.line'].create({
            'product_tmpl_id': self.service.id,
            'component_id': self.component.id,
            'quantity': qty, 'unit_cost': cost,
        })

    def test_sales_price_follows_the_boq(self):
        self.service.esg_markup_percent = 25.0
        self._line(cost=1000.0, qty=5)
        self.assertAlmostEqual(self.service.esg_client_rate, 6250.0, places=2,
                               msg='5000 cost + 25% markup')
        self.assertAlmostEqual(self.service.list_price, 6250.0, places=2,
                               msg='and that is what the quotation will use')

    def test_transactional_defaults_use_service_bom_cost_and_rate(self):
        self.service.write({
            'esg_overhead_percent': 10.0,
            'esg_pricing_method': 'target',
            'esg_target_rate': 137.5,
        })
        self._line(cost=100.0)
        defaults = self.service._esg_boq_pricing_defaults(self.env.company)
        self.assertAlmostEqual(defaults['unit_cost'], 110.0, places=2)
        self.assertAlmostEqual(defaults['unit_price'], 137.5, places=2)

    def test_adding_a_line_moves_the_sales_price(self):
        self.service.esg_markup_percent = 0.0
        self._line(cost=100.0)
        self.assertAlmostEqual(self.service.list_price, 100.0, places=2)
        self._line(cost=50.0)
        self.assertAlmostEqual(self.service.list_price, 150.0, places=2)

    def test_overhead_reaches_the_sales_price(self):
        self.service.esg_markup_percent = 0.0
        self.service.esg_overhead_percent = 10.0
        self._line(cost=1000.0)
        self.assertAlmostEqual(self.service.list_price, 1100.0, places=2)

    def test_a_hand_set_price_is_left_alone(self):
        """Switching the follow off hands pricing back to the user."""
        self.service.esg_markup_percent = 25.0
        self._line(cost=1000.0)
        self.service.esg_rate_follows_boq = False
        self.service.list_price = 999.0
        self._line(cost=500.0)
        self.assertAlmostEqual(self.service.list_price, 999.0, places=2)

    def test_the_product_says_it_has_a_boq(self):
        self.assertFalse(self.service.esg_has_boq)
        self._line(cost=10.0)
        self.assertTrue(self.service.esg_has_boq,
                        'This is what the badge on the product reads.')


@tagged('post_install', '-at_install')
class TestDealRatePanel(EsgSeededDataCase):
    """The three panels: cost build-up, pricing method, policy and validity."""

    def setUp(self):
        super().setUp()
        self.company = self.env.company
        self.service_line = self.env['esg.crm.service.line']._esg_get_by_code('manpower')
        line = self.service_line
        self.service_type = self.env['esg.crm.service.type'].create({
            'name': 'Panel service type',
            'service_line': line.id,
            'workflow_code': 'manpower',
            'margin_min_percent': 10.0,
            'margin_target_percent': 25.0,
            'margin_max_percent': 40.0,
        })
        self.product = self.env['product.product'].create({
            'name': 'Site crew (hour)', 'type': 'service'})
        # Service Type, Service Line and the legacy workflow code must agree.
        self.lead = self.env['crm.lead'].create({
            'name': 'Rate panel opportunity', 'type': 'opportunity',
            'team_id': False, 'company_id': self.company.id,
            'service_type': 'manpower',
            'esg_service_line': self.service_line.id,
            'esg_service_type_id': self.service_type.id})

    def _boq(self, **kw):
        vals = {'lead_id': self.lead.id, 'product_id': self.product.id,
                'quantity': 1.0, 'unit_cost': 0.0}
        vals.update(kw)
        # The deal is priced from what its lines SELL for, so a fixture with no
        # selling price makes the client rate zero and every margin, approval
        # and policy assertion in this class vacuous. Defaulting the price to
        # the cost gives each line something to be marked up from; a test that
        # cares about the margin states its own price.
        vals.setdefault('unit_price', vals.get('unit_cost', 0.0))
        return self.env['esg.boq.line'].create(vals)

    # --- 1 - cost build-up ------------------------------------------------
    def test_the_cost_splits_by_where_it_comes_from(self):
        self._boq(unit_cost=28250.0, unit_price=28250.0, esg_source_type='vendor')
        self._boq(unit_cost=1000.0, esg_source_type='internal')
        self.assertAlmostEqual(self.lead.esg_boq_vendor_cost_total, 28250.0, places=2)
        self.assertAlmostEqual(self.lead.esg_boq_own_cost_total, 1000.0, places=2)

    def test_overhead_lands_on_top_of_the_direct_cost(self):
        """The flow's worked example: 28,250 + 10% = 31,075."""
        self._boq(unit_cost=28250.0, unit_price=28250.0, esg_source_type='vendor')
        self.lead.esg_overhead_percent = 10.0
        self.assertAlmostEqual(self.lead.esg_boq_overhead_amount, 2825.0, places=2)
        self.assertAlmostEqual(self.lead.esg_boq_cost_with_overhead, 31075.0, places=2)

    def test_no_overhead_leaves_the_cost_where_it_was(self):
        self._boq(unit_cost=500.0)
        self.assertAlmostEqual(self.lead.esg_boq_cost_with_overhead,
                               self.lead.esg_boq_total_cost, places=2)

    # --- 2 - pricing method ----------------------------------------------
    def test_markup_prices_off_what_the_lines_sell_for(self):
        """28,250 of lines, a 10% build-up and 25% markup make 38,843.75.

        The deal used to be priced off its COST. It is priced off what the
        service lines sell for, because that is the figure the customer is
        shown: a rate built on cost bore no relation to the lines quoting it.
        """
        self._boq(unit_cost=28250.0, unit_price=28250.0, esg_source_type='vendor')
        self.lead.write({'esg_overhead_percent': 10.0, 'esg_markup_percent': 25.0})
        self.assertAlmostEqual(self.lead.esg_boq_total_price, 28250.0, places=2)
        self.assertAlmostEqual(self.lead.esg_price_after_buildup, 31075.0, places=2)
        self.assertAlmostEqual(self.lead.esg_boq_client_rate, 38843.75, places=2)
        self.assertAlmostEqual(self.lead.esg_boq_margin_on_client_rate, 20.0, places=2)

    def test_a_target_rate_derives_the_margin_instead(self):
        self._boq(unit_cost=800.0)
        self.lead.write({'esg_pricing_method': 'target', 'esg_target_client_rate': 1000.0})
        self.assertAlmostEqual(self.lead.esg_boq_client_rate, 1000.0, places=2)
        self.assertAlmostEqual(self.lead.esg_boq_margin_on_client_rate, 20.0, places=2)

    def test_the_rate_never_writes_itself_back_onto_the_lines(self):
        """The lines keep their own prices; the rate is a deal-level figure.

        It has to be. A markup that raised the lines would raise the total it
        is calculated from, so the rate would climb on every application --
        110, 137.50, 171.88 -- and no two people pressing it would agree.
        """
        line = self._boq(unit_cost=100.0, unit_price=100.0)
        self.lead.write({'esg_overhead_percent': 10.0, 'esg_markup_percent': 25.0})
        self.assertAlmostEqual(self.lead.esg_boq_client_rate, 137.50, places=2)
        self.assertAlmostEqual(line.unit_price, 100.0, places=2,
                               msg='The line is untouched by the deal rate.')
        self.lead.esg_markup_percent = 25.0
        self.assertAlmostEqual(self.lead.esg_boq_client_rate, 137.50, places=2,
                               msg='Re-stating the markup gives the same answer.')

    def test_scaling_to_a_target_keeps_each_line_s_share(self):
        first = self._boq(unit_cost=100.0, unit_price=100.0)
        second = self._boq(unit_cost=300.0, unit_price=300.0)
        self.lead.write({'esg_pricing_method': 'target', 'esg_target_client_rate': 800.0})
        self.lead.action_esg_apply_target_rate_to_lines()
        self.assertAlmostEqual(first.unit_price, 200.0, places=2)
        self.assertAlmostEqual(second.unit_price, 600.0, places=2)

    def test_a_target_cannot_be_scaled_onto_unpriced_lines(self):
        self._boq(unit_cost=100.0, unit_price=0.0)
        self.lead.write({'esg_pricing_method': 'target', 'esg_target_client_rate': 500.0})
        with self.assertRaises(UserError):
            self.lead.action_esg_apply_target_rate_to_lines()

    # --- 3 - policy, approval and validity --------------------------------
    def test_a_thin_margin_is_called_out_against_the_band(self):
        # 25,000 of lines -> 27,500 after the build-up -> 34,375 at 25% markup,
        # against a cost of 31,075 including overhead: a 9.6% margin, just under
        # the 10% floor. Pricing these lines at cost would clear the floor and
        # the test would stop testing anything.
        self._boq(unit_cost=28250.0, unit_price=25000.0, esg_source_type='vendor')
        self.lead.write({'esg_overhead_percent': 10.0, 'esg_markup_percent': 25.0})
        self.assertTrue(self.lead.esg_margin_policy_breached)
        self.assertIn('10', self.lead.esg_margin_policy_verdict)
        self.assertIn('Commercial', self.lead.esg_approval_requirement)

    def test_a_healthy_margin_needs_nobody(self):
        self._boq(unit_cost=100.0, unit_price=200.0)
        self.lead.esg_markup_percent = 30.0
        self.assertFalse(self.lead.esg_margin_policy_breached)

    def test_internal_only_costing_carries_no_expiry(self):
        self._boq(unit_cost=100.0, esg_source_type='internal')
        self.assertIn('Stable', self.lead.esg_rate_validity_label)

    def test_a_vendor_rate_states_when_it_lapses(self):
        self._boq(unit_cost=100.0, esg_source_type='vendor',
                  esg_valid_until=fields.Date.add(fields.Date.today(), days=30))
        self.assertIn('Until', self.lead.esg_rate_validity_label)

    def test_client_sees_follows_the_bundle_switch(self):
        self._boq(unit_cost=100.0, unit_price=125.0)
        self.assertIn('service lines', self.lead.esg_client_sees)
        self.lead.esg_present_service_lines_as_bundle = True
        self.assertIn('One line', self.lead.esg_client_sees)

    # --- fixing the rate --------------------------------------------------
    def test_fixing_a_thin_rate_asks_for_approval(self):
        self._boq(unit_cost=28250.0, unit_price=25000.0, esg_source_type='vendor')
        self.lead.write({'esg_overhead_percent': 10.0, 'esg_markup_percent': 25.0})
        self.lead.action_esg_fix_rate()
        self.assertTrue(self.lead.esg_rate_fixed)
        self.assertEqual(self.lead.esg_rate_approval_state, 'pending')

    def test_fixing_a_healthy_rate_asks_for_nobody(self):
        self._boq(unit_cost=100.0, unit_price=200.0)
        self.lead.esg_markup_percent = 30.0
        self.lead.action_esg_fix_rate()
        self.assertEqual(self.lead.esg_rate_approval_state, 'none')

    def test_an_expired_vendor_quote_blocks_fixing(self):
        """A rate built on a lapsed quote is one the vendor will not honour."""
        line = self._boq(unit_cost=0.0)
        component = self.env['product.product'].create({
            'name': 'Lapsed hire', 'type': 'service'})
        self.env['esg.boq.component.line'].create({
            'boq_line_id': line.id, 'component_id': component.id,
            'quantity': 1.0, 'unit_cost': 100.0, 'unit_price': 130.0,
            'source_type': 'vendor',
            'valid_until': fields.Date.subtract(fields.Date.today(), days=1)})
        self.lead.esg_markup_percent = 30.0
        with self.assertRaises(UserError):
            self.lead.action_esg_fix_rate()

    def test_reopening_puts_it_back_in_draft(self):
        self._boq(unit_cost=100.0, unit_price=200.0)
        self.lead.esg_markup_percent = 30.0
        self.lead.action_esg_fix_rate()
        self.lead.action_esg_reopen_rate()
        self.assertFalse(self.lead.esg_rate_fixed)
        self.assertEqual(self.lead.esg_rate_approval_state, 'none')
