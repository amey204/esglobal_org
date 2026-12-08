# -*- coding: utf-8 -*-
"""The charge master, the BOQ lifecycle, and the below-margin approval.

Written because every one of these rules has an arithmetic or a permission
consequence that a form cannot show: a 25 CBM floor that does not bill, an
approval that outlives the price it approved, a draft service that reaches a
quotation. Each test below is one of those going wrong.
"""
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'esg_service_logic')
class TestChargeFloors(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.lead = cls.env['crm.lead'].create({'name': 'Floor test', 'type': 'opportunity'})
        cls.cbm = cls.env['uom.uom'].search([('name', '=', 'CBM')], limit=1)
        cls.service = cls.env['product.template'].create({
            'name': 'Cool storage', 'type': 'service',
            'uom_id': (cls.cbm or cls.env['uom.uom'].search([], limit=1)).id,
            'esg_charge_rule': 'minimum_charge',
            'esg_minimum_quantity': 25.0,
        })

    def _boq(self, **vals):
        values = {
            'lead_id': self.lead.id,
            'description': 'line',
            'quantity': 10.0,
            'unit_cost': 4.0,
            'unit_price': 10.0,
        }
        values.update(vals)
        return self.env['esg.boq.line'].create(values)

    def test_charge_uom_seeded(self):
        """The charge master's drivers are in the UoM master, as roots."""
        for name in ('CBM', 'CBM/day', 'BL', 'Container', 'Pallet', 'Bed-night', 'Head/month'):
            uom = self.env['uom.uom'].search([('name', '=', name)], limit=1)
            self.assertTrue(uom, 'Charge driver %s is missing from the UoM master' % name)
            self.assertFalse(
                uom.relative_uom_id,
                '%s should be a root unit: it does not convert into anything, and '
                'inventing a ratio for it would make conversions silently wrong' % name)

    def test_minimum_quantity_bills_but_does_not_inflate_cost(self):
        """10 CBM against a 25 CBM floor bills 25, and still costs 10."""
        line = self._boq(esg_charge_rule='minimum_charge', esg_minimum_quantity=25.0)
        self.assertEqual(line.esg_charged_quantity, 25.0)
        self.assertTrue(line.esg_minimum_qty_applied)
        self.assertAlmostEqual(line.price_total, 250.0)
        # The cost is what was really consumed. Scaling it to the floor too
        # would cancel the floor out and report a margin that is not there.
        self.assertAlmostEqual(line.cost_total, 40.0)
        self.assertAlmostEqual(line.esg_margin, 210.0)

    def test_minimum_quantity_ignored_above_the_floor(self):
        line = self._boq(quantity=40.0, esg_charge_rule='minimum_charge',
                         esg_minimum_quantity=25.0)
        self.assertEqual(line.esg_charged_quantity, 40.0)
        self.assertFalse(line.esg_minimum_qty_applied)
        self.assertAlmostEqual(line.price_total, 400.0)

    def test_both_floors_apply_in_order(self):
        """The quantity floor first, then the value floor on top of it."""
        line = self._boq(quantity=1.0, unit_price=10.0, esg_charge_rule='minimum_charge',
                         esg_minimum_quantity=5.0, esg_minimum_charge=250.0)
        # Quantity floor gives 5 x 10 = 50; the value floor then lifts it to 250.
        self.assertEqual(line.esg_charged_quantity, 5.0)
        self.assertTrue(line.esg_minimum_qty_applied)
        self.assertTrue(line.esg_minimum_applied)
        self.assertAlmostEqual(line.price_total, 250.0)

    def test_pass_through_ignores_both_floors(self):
        line = self._boq(esg_charge_rule='pass_through', esg_minimum_quantity=25.0,
                         esg_minimum_charge=250.0)
        self.assertAlmostEqual(line.price_total, line.cost_total)
        self.assertAlmostEqual(line.price_total, 40.0)

    def test_margin_inverse_respects_the_quantity_floor(self):
        """Asking for 25% on a floored line must actually land on 25%."""
        line = self._boq(esg_charge_rule='minimum_charge', esg_minimum_quantity=25.0)
        line.margin_percent = 25.0
        line.invalidate_recordset()
        self.assertAlmostEqual(line.margin_percent, 25.0, places=4)

    def test_margin_edit_refreshes_the_money(self):
        """The money must move with the margin, not lag a save behind.

        Odoo protects every field a compute method produces while that field's
        inverse runs. With margin_percent computed by _compute_amounts, typing
        a margin protected price_total and esg_margin too, so the row showed a
        new margin % beside the old currency figures - and the opportunity
        totals built on those figures.
        """
        line = self._boq(quantity=10.0, unit_cost=50.0, unit_price=100.0)
        before = line.price_total
        line.margin_percent = 20.0
        self.assertNotEqual(line.price_total, before, 'price_total did not move')
        self.assertAlmostEqual(line.price_total, 625.0, places=2)
        self.assertAlmostEqual(line.cost_total, 500.0, places=2)
        self.assertAlmostEqual(line.esg_margin, 125.0, places=2)
        self.assertAlmostEqual(
            (line.price_total - line.cost_total) / line.price_total * 100.0,
            line.margin_percent, places=4)

    def test_margin_reports_the_truth_when_a_value_floor_wins(self):
        """AED 250 on one unit cannot be sold at 20%, and must not claim to be."""
        line = self._boq(quantity=1.0, unit_cost=100.0, unit_price=100.0,
                         esg_charge_rule='minimum_charge', esg_minimum_charge=250.0)
        line.margin_percent = 20.0
        self.assertAlmostEqual(line.price_total, 250.0, places=2)
        # The floor forces 60%; storing the 20% that was asked for would be a
        # number the customer will never be billed at.
        self.assertAlmostEqual(line.margin_percent, 60.0, places=2)

    def test_pass_through_margin_cannot_be_talked_up(self):
        line = self._boq(esg_charge_rule='pass_through')
        line.margin_percent = 15.0
        self.assertAlmostEqual(line.price_total, line.cost_total, places=2)
        self.assertAlmostEqual(line.margin_percent, 0.0, places=2)

    def test_giving_the_work_away_is_flagged(self):
        """The one case most worth catching used to read as OK."""
        line = self._boq(unit_price=0.0)
        self.assertTrue(line.below_margin_min)
        self.assertEqual(line.status, 'below_min')

    def test_floor_cannot_be_stranded_under_another_rule(self):
        with self.assertRaises(ValidationError):
            self.env['product.template'].create({
                'name': 'Stranded floor', 'type': 'service',
                'esg_charge_rule': 'standard', 'esg_minimum_quantity': 25.0,
            })

    def test_charge_defaults_reach_the_deal(self):
        """A floor on the master must not have to be retyped per deal."""
        product = self.service.product_variant_id
        line = self.lead._esg_boq_ensure_line_for_product(product, quantity=10.0)
        self.assertEqual(line.esg_charge_rule, 'minimum_charge')
        self.assertEqual(line.esg_minimum_quantity, 25.0)
        self.assertEqual(line.esg_charged_quantity, 25.0)


@tagged('post_install', '-at_install', 'esg_service_logic')
class TestBoqLifecycle(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.component = cls.env['product.product'].create({
            'name': 'Forklift hour', 'type': 'service', 'standard_price': 100.0,
        })
        cls.service = cls.env['product.template'].create({
            'name': 'Handling in', 'type': 'service',
            'esg_pricing_method': 'markup', 'esg_markup_percent': 0.0,
        })

    def _line(self, **vals):
        values = {
            'product_tmpl_id': self.service.id,
            'component_id': self.component.id,
            'quantity': 1.0,
            'unit_cost': 100.0,
            'unit_price': 150.0,
        }
        values.update(vals)
        return self.env['esg.service.bom.line'].create(values)

    def test_new_service_starts_draft(self):
        self.assertEqual(self.service.esg_boq_state, 'draft')

    def test_draft_service_refused_by_the_opportunity(self):
        self._line()
        with self.assertRaises(ValidationError):
            self.service._esg_assert_sellable()

    def test_fixed_service_accepted(self):
        self._line()
        self.service.action_esg_fix_boq()
        self.assertEqual(self.service.esg_boq_state, 'fixed')
        self.assertTrue(self.service.esg_boq_fixed_by)
        # Must not raise.
        self.service._esg_assert_sellable()

    def test_cannot_fix_an_empty_boq(self):
        with self.assertRaises(UserError):
            self.service.action_esg_fix_boq()

    def test_cannot_fix_with_an_uncosted_component(self):
        self._line(unit_cost=0.0)
        with self.assertRaises(UserError):
            self.service.action_esg_fix_boq()

    def test_recosting_the_product_sends_it_back(self):
        """Otherwise 'Fixed' means nothing a day later."""
        self._line()
        self.service.action_esg_fix_boq()
        self.service.write({'esg_overhead_percent': 10.0})
        self.assertEqual(self.service.esg_boq_state, 'revise')
        with self.assertRaises(ValidationError):
            self.service._esg_assert_sellable()

    def test_recosting_a_line_sends_it_back(self):
        """The common path, and the one that used to slip through.

        Editing a component's rate does not pass through product.template's
        write() at all, so a fixed BOQ could be re-costed line by line and stay
        'Fixed' - which is the one case where the state actively misleads.
        """
        line = self._line()
        self.service.action_esg_fix_boq()
        line.unit_cost = 500.0
        self.assertEqual(self.service.esg_boq_state, 'revise')

    def test_adding_a_component_sends_it_back(self):
        self._line()
        self.service.action_esg_fix_boq()
        self._line()
        self.assertEqual(self.service.esg_boq_state, 'revise')

    def test_removing_a_component_sends_it_back(self):
        line = self._line()
        self._line()
        self.service.action_esg_fix_boq()
        line.unlink()
        self.assertEqual(self.service.esg_boq_state, 'revise')

    def test_a_cosmetic_line_edit_does_not(self):
        """Re-costing is not the same as editing a row."""
        line = self._line()
        self.service.action_esg_fix_boq()
        line.sequence = 99
        self.assertEqual(self.service.esg_boq_state, 'fixed')

    def test_line_markup_drives_the_sell_rate(self):
        line = self._line(unit_cost=100.0, esg_markup_percent=25.0)
        line._onchange_esg_markup_percent()
        self.assertAlmostEqual(line.unit_price, 125.0)

    def test_negative_markup_refused(self):
        with self.assertRaises(ValidationError):
            self._line(esg_markup_percent=-5.0)

    def test_third_party_needs_a_vendor(self):
        with self.assertRaises(ValidationError):
            self._line(esg_source_type='vendor')

    def test_source_drives_the_cost_split(self):
        """The split used to be guessed from the component's pricelist."""
        vendor = self.env['res.partner'].create({'name': 'Subcontractor', 'supplier_rank': 1})
        self._line(unit_cost=100.0, esg_source_type='internal')
        self._line(unit_cost=400.0, esg_source_type='vendor', esg_vendor_id=vendor.id)
        self.assertAlmostEqual(self.service.esg_bom_own_cost_total, 100.0)
        self.assertAlmostEqual(self.service.esg_bom_vendor_cost_total, 400.0)

    def test_cost_share_adds_up(self):
        a = self._line(unit_cost=250.0)
        b = self._line(unit_cost=750.0)
        self.assertAlmostEqual(a.esg_cost_share_percent, 25.0)
        self.assertAlmostEqual(b.esg_cost_share_percent, 75.0)

    def test_line_markup_moves_the_client_rate(self):
        """Line markup used to change nothing: the rate was built off cost."""
        line = self._line(unit_cost=100.0, unit_price=100.0)
        self.service.esg_pricing_method = 'markup'
        self.service.esg_markup_percent = 0.0
        self.assertAlmostEqual(self.service.esg_client_rate, 100.0, places=2)
        line.esg_markup_percent = 25.0
        line.unit_price = 125.0
        self.assertAlmostEqual(self.service.esg_bom_sell_base, 125.0, places=2)
        self.assertAlmostEqual(self.service.esg_client_rate, 125.0, places=2)

    def test_additional_markup_stacks_on_top_of_the_lines(self):
        self._line(unit_cost=100.0, unit_price=125.0)
        self.service.write({'esg_pricing_method': 'markup', 'esg_markup_percent': 10.0})
        self.assertAlmostEqual(self.service.esg_client_rate, 137.5, places=2)

    def test_vendor_price_seeds_when_the_line_turns_third_party(self):
        vendor = self.env['res.partner'].create({'name': 'Crane hire', 'supplier_rank': 1})
        self.env['product.supplierinfo'].create({
            'partner_id': vendor.id,
            'product_tmpl_id': self.component.product_tmpl_id.id,
            'price': 777.0,
        })
        line = self._line(unit_cost=100.0)
        line.esg_source_type = 'vendor'
        line._onchange_esg_source_type()
        self.assertEqual(line.esg_vendor_id, vendor)
        self.assertAlmostEqual(line.unit_cost, 777.0, places=2)

    def test_dynamic_rate_never_counts_as_confirmed(self):
        self._line(esg_price_type='dynamic')
        self.assertFalse(self.service.esg_rate_validity_ok)


@tagged('post_install', '-at_install', 'esg_service_logic')
class TestMarginApproval(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Copy a configured service type rather than building one, so whatever
        # service_line / workflow_code pairing the catalogue requires still holds.
        template = cls.env['esg.crm.service.type'].search(
            [('service_line.code', '!=', 'manpower')], limit=1)
        if not template:
            template = cls.env['esg.crm.service.type'].search([], limit=1)
        cls.service_type = template.copy({'name': 'Tight band'})
        cls.service_type.margin_min_percent = 30.0
        cls.component = cls.env['product.product'].create({
            'name': 'Wage', 'type': 'service', 'standard_price': 100.0,
        })
        cls.service = cls.env['product.template'].create({
            'name': 'Thin margin service', 'type': 'service',
            'esg_service_type_ids': [(6, 0, cls.service_type.ids)],
            'esg_pricing_method': 'markup', 'esg_markup_percent': 10.0,
        })
        cls.env['esg.service.bom.line'].create({
            'product_tmpl_id': cls.service.id,
            'component_id': cls.component.id,
            'quantity': 1.0, 'unit_cost': 100.0, 'unit_price': 110.0,
        })

    def test_below_band_blocks_fixing(self):
        self.assertFalse(self.service.esg_margin_policy_ok)
        self.assertTrue(self.service.esg_margin_needs_approval)
        with self.assertRaises(UserError):
            self.service.action_esg_fix_boq()

    def test_approval_requires_a_reason(self):
        wizard = self.env['esg.boq.margin.approval'].create({
            'product_tmpl_id': self.service.id, 'reason': '   ',
        })
        with self.assertRaises(UserError):
            wizard.action_approve()

    def test_approval_unblocks_and_is_recorded(self):
        self.env.user.group_ids = [(4, self.env.ref('sales_team.group_sale_manager').id)]
        wizard = self.env['esg.boq.margin.approval'].create({
            'product_tmpl_id': self.service.id,
            'reason': 'Entry price into the ADNOC camp scope.',
        })
        wizard.action_approve()
        self.assertTrue(self.service.esg_margin_approved)
        self.assertEqual(self.service.esg_margin_approved_by, self.env.user)
        self.assertIn('ADNOC', self.service.esg_margin_approval_reason)
        self.assertFalse(self.service.esg_margin_needs_approval)
        self.service.action_esg_fix_boq()
        self.assertEqual(self.service.esg_boq_state, 'fixed')

    def test_approval_does_not_cover_a_worse_price(self):
        """An approval is for the margin it was given for, not for all time."""
        self.env.user.group_ids = [(4, self.env.ref('sales_team.group_sale_manager').id)]
        self.env['esg.boq.margin.approval'].create({
            'product_tmpl_id': self.service.id, 'reason': 'Agreed at 9%.',
        }).action_approve()
        self.assertFalse(self.service.esg_margin_needs_approval)
        # Re-cost it lower; the earlier approval must stop covering it.
        self.service.esg_markup_percent = 2.0
        self.assertTrue(self.service.esg_margin_needs_approval)

    def test_non_manager_cannot_approve(self):
        manager = self.env.ref('sales_team.group_sale_manager')
        self.env.user.group_ids = [(3, manager.id)]
        wizard = self.env['esg.boq.margin.approval'].create({
            'product_tmpl_id': self.service.id, 'reason': 'Because I say so.',
        })
        with self.assertRaises(UserError):
            wizard.action_approve()


@tagged('post_install', '-at_install', 'esg_service_logic')
class TestFixedStaysFixed(TransactionCase):
    """A fixed BOQ should survive edits that do not move the rate."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.component = cls.env['product.product'].create({
            'name': 'Crew hour', 'type': 'service', 'standard_price': 100.0})
        cls.service = cls.env['product.template'].create({
            'name': 'Fixed-state service', 'type': 'service',
            'esg_pricing_method': 'markup', 'esg_markup_percent': 0.0})
        cls.line = cls.env['esg.service.bom.line'].create({
            'product_tmpl_id': cls.service.id, 'component_id': cls.component.id,
            'quantity': 1.0, 'unit_cost': 100.0, 'unit_price': 120.0})

    def test_an_edit_that_does_not_move_the_rate_stays_fixed(self):
        """Re-picking the same numbers knocked it back to Revise before."""
        self.service.action_esg_fix_boq()
        self.assertEqual(self.service.esg_boq_state, 'fixed')
        rate = self.service.esg_client_rate
        # Touch a watched field without changing what it produces.
        self.line.unit_price = 120.0
        self.line.esg_source_type = 'internal'
        self.assertAlmostEqual(self.service.esg_client_rate, rate, places=2)
        self.assertEqual(self.service.esg_boq_state, 'fixed')

    def test_a_real_re_costing_still_revises(self):
        self.service.action_esg_fix_boq()
        self.line.unit_price = 500.0
        self.assertEqual(self.service.esg_boq_state, 'revise')

    def test_fixing_records_the_rate_it_fixed(self):
        self.service.action_esg_fix_boq()
        self.assertAlmostEqual(
            self.service.esg_boq_fixed_rate, self.service.esg_client_rate, places=2)


@tagged('post_install', '-at_install', 'esg_service_logic')
class TestProductKind(TransactionCase):

    def test_a_product_without_a_boq_is_single(self):
        p = self.env['product.template'].create({'name': 'Plain', 'type': 'service'})
        self.assertEqual(p.esg_product_kind, 'single')

    def test_adding_a_boq_makes_it_a_bundle(self):
        p = self.env['product.template'].create({'name': 'Built up', 'type': 'service'})
        c = self.env['product.product'].create({'name': 'Part', 'type': 'service'})
        self.env['esg.service.bom.line'].create({
            'product_tmpl_id': p.id, 'component_id': c.id,
            'quantity': 1.0, 'unit_cost': 10.0, 'unit_price': 12.0})
        self.assertEqual(p.esg_product_kind, 'bundle')
