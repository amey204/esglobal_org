# -*- coding: utf-8 -*-
"""Vendor sourcing: comparison, compliance and provenance.

The cases here are the ones a table of numbers gets wrong by eye - a cheaper
unit price that costs more on this line, a cheaper vendor who cannot legally
be used - plus the record that has to survive to answer a client six months on.
"""
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'esg_vendor_sourcing')
class TestVendorComparison(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.lead = cls.env['crm.lead'].create({'name': 'Sourcing test', 'type': 'opportunity'})
        cls.ticket = cls.env['product.product'].create({
            'name': 'Flight ticket (joining)', 'type': 'service',
            'standard_price': 500.0, 'purchase_ok': True,
        })
        cls.aed = cls.env.company.currency_id
        # Al Tayer: higher unit, no minimum.
        cls.al_tayer = cls.env['res.partner'].create({
            'name': 'Al Tayer Travel', 'supplier_rank': 1})
        # Sharaf: lower unit, but prices from 10.
        cls.sharaf = cls.env['res.partner'].create({
            'name': 'Sharaf Travel', 'supplier_rank': 1})
        cls.env['product.supplierinfo'].create([
            {'partner_id': cls.al_tayer.id, 'product_tmpl_id': cls.ticket.product_tmpl_id.id,
             'price': 450.0, 'min_qty': 1.0},
            {'partner_id': cls.sharaf.id, 'product_tmpl_id': cls.ticket.product_tmpl_id.id,
             'price': 432.0, 'min_qty': 10.0},
        ])
        cls.boq = cls.env['esg.boq.line'].create({
            'lead_id': cls.lead.id,
            'product_id': cls.ticket.id,
            'description': 'Joining tickets',
            'quantity': 5.0,
            'unit_cost': 500.0,
            'unit_price': 600.0,
        })

    def _wizard(self, **vals):
        values = {'boq_line_id': self.boq.id}
        values.update(vals)
        return self.env['esg.vendor.price.pick'].create(values)

    def test_cheapest_unit_is_not_cheapest_line(self):
        """The whole reason this screen exists.

        Sharaf at 432 looks cheaper than Al Tayer at 450, but Sharaf prices
        from 10 and we need 5 - so the line costs 4,320 against 2,250.
        Comparing unit prices by eye picks the wrong vendor here.
        """
        wizard = self._wizard()
        rows = {r.vendor_id: r for r in wizard.line_ids}
        sharaf = rows[self.sharaf]
        al_tayer = rows[self.al_tayer]
        self.assertLess(sharaf.unit_price_company, al_tayer.unit_price_company)
        self.assertAlmostEqual(al_tayer.total_for_line, 2250.0, places=2)
        self.assertAlmostEqual(sharaf.total_for_line, 4320.0, places=2)
        self.assertTrue(sharaf.below_min_qty)
        self.assertEqual(wizard.best_line_id.vendor_id, self.al_tayer)

    def test_expired_licence_blocks_a_cheaper_vendor(self):
        if 'esg_kyc_licence_expiry' not in self.env['res.partner']._fields:
            self.skipTest('esglobal_kyc is not installed in this database')
        # Make Sharaf genuinely cheapest, then expire their licence.
        self.env['product.supplierinfo'].search([
            ('partner_id', '=', self.sharaf.id)]).min_qty = 1.0
        self.sharaf.esg_kyc_licence_expiry = '2020-01-01'
        wizard = self._wizard()
        rows = {r.vendor_id: r for r in wizard.line_ids}
        self.assertEqual(rows[self.sharaf].licence_state, 'expired')
        self.assertFalse(rows[self.sharaf].usable)
        self.assertIn('licence', (rows[self.sharaf].blocked_reason or '').lower())
        # The cheaper vendor is still SHOWN - knowing they are blocked is the
        # point, since the licence can be chased.
        self.assertTrue(rows[self.sharaf])
        self.assertEqual(wizard.best_line_id.vendor_id, self.al_tayer)
        with self.assertRaises(UserError):
            rows[self.sharaf].action_use_price()

    def test_contract_beats_a_cheaper_spot_price(self):
        """Breaking a tendered contract to save a little is not a silent call."""
        self.ticket.product_tmpl_id.esg_cost_nature = 'contracted'
        self.env['product.supplierinfo'].search([
            ('partner_id', '=', self.sharaf.id)]).min_qty = 1.0
        wizard = self._wizard()
        rows = {r.vendor_id: r for r in wizard.line_ids}
        # Sharaf is now genuinely cheaper per line...
        self.assertLess(rows[self.sharaf].total_for_line, rows[self.al_tayer].total_for_line)
        # ...but both are contracted rates, so the cheapest contracted wins.
        self.assertEqual(wizard.best_line_id.price_source, 'contract')

    def test_using_a_price_stamps_provenance(self):
        """Six months on, the line must answer "why 450?" by itself."""
        wizard = self._wizard()
        rows = {r.vendor_id: r for r in wizard.line_ids}
        rows[self.al_tayer].action_use_price()
        self.assertEqual(self.boq.esg_source_type, 'vendor')
        self.assertEqual(self.boq.esg_vendor_id, self.al_tayer)
        self.assertAlmostEqual(self.boq.unit_cost, 450.0, places=2)
        self.assertEqual(self.boq.esg_price_source, 'pricelist')
        self.assertTrue(self.boq.esg_price_source_date)
        self.assertIn('Al Tayer', self.boq.esg_price_provenance)

    def test_a_handwritten_cost_says_so(self):
        self.assertEqual(self.boq.esg_price_provenance, 'Entered by hand')


@tagged('post_install', '-at_install', 'esg_vendor_sourcing')
class TestVendorCompliance(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.lead = cls.env['crm.lead'].create({'name': 'Compliance', 'type': 'opportunity'})
        cls.vendor = cls.env['res.partner'].create({
            'name': 'Lapsed Subcontractor', 'supplier_rank': 1})

    def _line(self, **vals):
        values = {
            'lead_id': self.lead.id, 'description': 'Labour',
            'quantity': 10.0, 'unit_cost': 100.0, 'unit_price': 140.0,
        }
        values.update(vals)
        return self.env['esg.boq.line'].create(values)

    def test_expired_licence_refuses_the_line(self):
        if 'esg_kyc_licence_expiry' not in self.env['res.partner']._fields:
            self.skipTest('esglobal_kyc is not installed in this database')
        self.vendor.esg_kyc_licence_expiry = '2020-01-01'
        with self.assertRaises(ValidationError):
            self._line(esg_source_type='vendor', esg_vendor_id=self.vendor.id)

    def test_override_needs_a_reason_and_is_recorded(self):
        if 'esg_kyc_licence_expiry' not in self.env['res.partner']._fields:
            self.skipTest('esglobal_kyc is not installed in this database')
        self.vendor.esg_kyc_licence_expiry = '2020-01-01'
        line = self._line(
            esg_source_type='vendor', esg_vendor_id=self.vendor.id,
            esg_vendor_override_reason='Renewal filed with DED on 12 Oct.')
        self.assertFalse(line.esg_vendor_blocked)
        wizard = self.env['esg.vendor.compliance.override'].create({
            'boq_line_id': line.id, 'reason': '   '})
        with self.assertRaises(UserError):
            wizard.action_override()

    def test_a_valid_licence_is_not_in_the_way(self):
        if 'esg_kyc_licence_expiry' not in self.env['res.partner']._fields:
            self.skipTest('esglobal_kyc is not installed in this database')
        self.vendor.esg_kyc_licence_expiry = '2030-01-01'
        line = self._line(esg_source_type='vendor', esg_vendor_id=self.vendor.id)
        self.assertEqual(line.esg_vendor_licence_state, 'valid')
        self.assertFalse(line.esg_vendor_blocked)


@tagged('post_install', '-at_install', 'esg_vendor_sourcing')
class TestCostNature(TransactionCase):

    def test_regulated_offers_no_comparison(self):
        """One source, no negotiation - a comparison there is a wasted click."""
        visa = self.env['product.template'].create({
            'name': 'Visa & labour card', 'type': 'service',
            'esg_cost_nature': 'regulated'})
        self.assertFalse(visa._esg_offers_comparison())
        self.assertTrue(visa._esg_autofills_price())

    def test_market_is_never_filled_silently(self):
        """A stale spot price that looks settled is worse than a blank."""
        freight = self.env['product.template'].create({
            'name': 'Spot freight', 'type': 'service', 'esg_cost_nature': 'market'})
        self.assertTrue(freight._esg_offers_comparison())
        self.assertFalse(freight._esg_autofills_price())

    def test_stale_tariff_is_flagged(self):
        visa = self.env['product.template'].create({
            'name': 'Emirates ID', 'type': 'service',
            'esg_cost_nature': 'regulated', 'esg_tariff_checked_on': '2020-01-01'})
        self.assertTrue(visa.esg_tariff_stale)
        self.assertGreater(visa.esg_tariff_age_days, 90)

    def test_tariff_date_is_cleared_when_nature_changes(self):
        visa = self.env['product.template'].create({
            'name': 'Medical', 'type': 'service',
            'esg_cost_nature': 'regulated', 'esg_tariff_checked_on': '2026-01-01'})
        visa.esg_cost_nature = 'market'
        visa._onchange_esg_cost_nature()
        self.assertFalse(visa.esg_tariff_checked_on)


@tagged('post_install', '-at_install', 'esg_vendor_sourcing')
class TestSourceAutofill(TransactionCase):
    """Choosing Third party should cost nothing in the common case."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.lead = cls.env['crm.lead'].create({'name': 'Autofill', 'type': 'opportunity'})
        cls.item = cls.env['product.product'].create({
            'name': 'Visa & labour card', 'type': 'service', 'purchase_ok': True})
        cls.item.product_tmpl_id.esg_cost_nature = 'regulated'
        cls.tasheel = cls.env['res.partner'].create({
            'name': 'Government (Tasheel)', 'supplier_rank': 1})
        cls.env['product.supplierinfo'].create({
            'partner_id': cls.tasheel.id,
            'product_tmpl_id': cls.item.product_tmpl_id.id,
            'price': 5200.0, 'min_qty': 1.0, 'company_id': False,
        })

    def _line(self, **vals):
        values = {'lead_id': self.lead.id, 'product_id': self.item.id,
                  'description': 'Visas', 'quantity': 5.0,
                  'unit_cost': 0.0, 'unit_price': 6000.0}
        values.update(vals)
        return self.env['esg.boq.line'].create(values)

    def test_third_party_fills_itself(self):
        line = self._line()
        line.esg_source_type = 'vendor'
        line._onchange_esg_source_type()
        self.assertEqual(line.esg_vendor_id, self.tasheel)
        self.assertAlmostEqual(line.unit_cost, 5200.0, places=2)
        self.assertEqual(line.esg_price_source, 'pricelist')
        self.assertIn('Tasheel', line.esg_price_provenance)

    def test_a_market_rate_is_not_filled_silently(self):
        """A stale spot price that looks settled is the failure to avoid."""
        self.item.product_tmpl_id.esg_cost_nature = 'market'
        line = self._line()
        line.esg_source_type = 'vendor'
        line._onchange_esg_source_type()
        self.assertFalse(line.esg_vendor_id)
        self.assertAlmostEqual(line.unit_cost, 0.0, places=2)

    def test_a_price_below_its_minimum_is_not_used(self):
        """An unusable rate filled in automatically is worse than a blank."""
        self.env['product.supplierinfo'].search([
            ('partner_id', '=', self.tasheel.id)]).min_qty = 100.0
        line = self._line()
        line.esg_source_type = 'vendor'
        line._onchange_esg_source_type()
        self.assertFalse(line.esg_vendor_id)

    def test_an_expired_rate_is_not_used(self):
        self.env['product.supplierinfo'].search([
            ('partner_id', '=', self.tasheel.id)]).date_end = '2020-01-01'
        line = self._line()
        line.esg_source_type = 'vendor'
        line._onchange_esg_source_type()
        self.assertFalse(line.esg_vendor_id)

    def test_a_chosen_vendor_is_never_overwritten(self):
        other = self.env['res.partner'].create({'name': 'Chosen', 'supplier_rank': 1})
        line = self._line(esg_source_type='vendor', esg_vendor_id=other.id, unit_cost=99.0)
        line._onchange_esg_source_type()
        self.assertEqual(line.esg_vendor_id, other)
        self.assertAlmostEqual(line.unit_cost, 99.0, places=2)


@tagged('post_install', '-at_install', 'esg_vendor_sourcing')
class TestCompareOnTheProductBoq(TransactionCase):
    """The standard BOQ decides the rate every quotation starts from."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.service = cls.env['product.template'].create({
            'name': 'Visa processing', 'type': 'service',
            'esg_cost_nature': 'contracted'})
        cls.component = cls.env['product.product'].create({
            'name': 'Labour card fee', 'type': 'service', 'purchase_ok': True})
        cls.cheap = cls.env['res.partner'].create({'name': 'Cheap PRO', 'supplier_rank': 1})
        cls.dear = cls.env['res.partner'].create({'name': 'Dear PRO', 'supplier_rank': 1})
        cls.env['product.supplierinfo'].create([
            {'partner_id': cls.cheap.id, 'product_tmpl_id': cls.component.product_tmpl_id.id,
             'price': 300.0, 'min_qty': 50.0, 'company_id': False},
            {'partner_id': cls.dear.id, 'product_tmpl_id': cls.component.product_tmpl_id.id,
             'price': 320.0, 'min_qty': 1.0, 'company_id': False},
        ])
        cls.line = cls.env['esg.service.bom.line'].create({
            'product_tmpl_id': cls.service.id,
            'component_id': cls.component.id,
            'quantity': 2.0, 'unit_cost': 400.0, 'unit_price': 500.0,
        })

    def test_the_product_boq_can_compare_too(self):
        action = self.line.action_esg_compare_vendors()
        wizard = self.env['esg.vendor.price.pick'].browse(action['res_id'])
        self.assertTrue(wizard.on_product)
        self.assertEqual(wizard.product_id, self.component)
        self.assertEqual(wizard.quantity, 2.0)
        # Same arithmetic as the deal: 300 looks cheaper but needs 50.
        rows = {r.vendor_id: r for r in wizard.line_ids}
        self.assertAlmostEqual(rows[self.dear].total_for_line, 640.0, places=2)
        self.assertAlmostEqual(rows[self.cheap].total_for_line, 15000.0, places=2)
        self.assertEqual(wizard.best_line_id.vendor_id, self.dear)

    def test_using_a_price_writes_back_to_the_component(self):
        action = self.line.action_esg_compare_vendors()
        wizard = self.env['esg.vendor.price.pick'].browse(action['res_id'])
        wizard.best_line_id.action_use_price()
        self.assertEqual(self.line.esg_source_type, 'vendor')
        self.assertEqual(self.line.esg_vendor_id, self.dear)
        self.assertAlmostEqual(self.line.unit_cost, 320.0, places=2)

    def test_an_rfq_is_not_offered_without_a_deal(self):
        """A request for quote belongs to an opportunity."""
        action = self.line.action_esg_compare_vendors()
        wizard = self.env['esg.vendor.price.pick'].browse(action['res_id'])
        with self.assertRaises(UserError):
            wizard.action_request_quotes()

    def test_the_wizard_needs_exactly_one_line(self):
        from odoo.exceptions import ValidationError as VE
        with self.assertRaises(VE):
            self.env['esg.vendor.price.pick'].create({})
