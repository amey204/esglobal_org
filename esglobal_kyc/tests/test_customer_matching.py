# -*- coding: utf-8 -*-
"""The duplicate matcher, exercised against real partner records.

Added after a release broke Verify Customer with

    AttributeError: 'res.partner' object has no attribute 'mobile'

Nothing covered _esg_kyc_find_matches against an actual partner, so a field
that does not exist on the model in this Odoo version reached Staging and was
found by clicking the button. These tests call it the way the wizard does.
"""
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestCustomerMatching(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Partner = self.env['res.partner']
        self.existing = self.Partner.create({
            'name': 'Gulf Marine Services LLC',
            'is_company': True,
            'vat': 'AE100200300400003',
            'company_registry': 'TL-99887',
            'email': 'accounts@gulfmarine.example',
            'phone': '+971 4 555 8899',
        })

    def _find(self, **kw):
        """Call the matcher exactly as the wizard does."""
        return self.Partner._esg_kyc_find_matches(
            kw.get('name'), kw.get('vat'), kw.get('licence'),
            kw.get('authority'), kw.get('email'), kw.get('phone'))

    # --- the regression itself ------------------------------------------
    def test_matcher_runs_against_partners(self):
        """Must not raise: it reads partner fields that exist in this version."""
        exact, possible, reasons = self._find(
            name='Someone New Entirely', phone='+971 50 111 2233',
            email='hello@brand-new.example')
        self.assertFalse(exact)

    def test_phone_match_does_not_require_mobile_field(self):
        exact, possible, reasons = self._find(phone='04 555 8899')
        self.assertIn(self.existing, possible)

    # --- what the matcher is for ----------------------------------------
    def test_tax_id_is_a_strong_match(self):
        exact, possible, reasons = self._find(vat='AE 100 200 300 400 003')
        self.assertIn(self.existing, exact,
                      'A tax ID is the same customer however it is spaced.')

    def test_exact_email_is_a_strong_match(self):
        exact, possible, reasons = self._find(email='ACCOUNTS@GulfMarine.example')
        self.assertIn(self.existing, exact)

    def test_name_is_only_a_possible_match(self):
        exact, possible, reasons = self._find(name='Gulf Marine')
        self.assertIn(self.existing, possible)
        self.assertNotIn(self.existing, exact)

    def test_short_numbers_match_nobody(self):
        """A four-digit extension must not match every customer."""
        exact, possible, reasons = self._find(phone='8899')
        self.assertNotIn(self.existing, possible)

    def test_nothing_in_common_matches_nothing(self):
        """This is what makes Create Customer the offered action."""
        exact, possible, reasons = self._find(
            name='Totally Unrelated Trading', vat='AE999999999999999',
            email='x@unrelated.example', phone='+971 2 000 0000')
        self.assertFalse(exact)
        self.assertFalse(possible)


@tagged('post_install', '-at_install')
class TestLeadConversionPath(TransactionCase):
    """Converting a lead, through the code the Verify wizard actually uses.

    Added after "Save & Convert to Opportunity" raised

        AttributeError: 'int' object has no attribute 'id'

    inside Odoo's own _convert_opportunity_data. Odoo 19 hands
    convert_opportunity a res.partner record and reads customer.id from it; an
    id passed straight through breaks in core. Nothing exercised the
    conversion, so the mismatch reached Staging.
    """

    def setUp(self):
        super().setUp()
        self.company = self.env.company
        self.company.esg_kyc_gate_enabled = False
        self.company.esg_kyc_block_conversion = False
        self.customer = self.env['res.partner'].create({
            'name': 'Fujairah Bunkering LLC', 'is_company': True,
            'vat': 'AE100200300400009',
        })

    def _lead(self):
        return self.env['crm.lead'].create({
            'name': 'Conversion path lead', 'type': 'lead', 'team_id': False,
            'partner_name': 'Fujairah Bunkering LLC', 'company_id': self.company.id,
        })

    def test_convert_accepts_a_partner_record(self):
        """What Odoo 19 itself passes."""
        lead = self._lead()
        lead.convert_opportunity(self.customer)
        self.assertEqual(lead.type, 'opportunity')
        self.assertEqual(lead.partner_id, self.customer)

    def test_convert_still_accepts_an_id(self):
        """Older callers pass an id; it must not reach core as one."""
        lead = self._lead()
        lead.convert_opportunity(self.customer.id)
        self.assertEqual(lead.type, 'opportunity')
        self.assertEqual(lead.partner_id, self.customer)

    def test_convert_without_a_customer_is_allowed_when_not_blocked(self):
        lead = self._lead()
        lead.convert_opportunity(False)
        self.assertEqual(lead.type, 'opportunity')


@tagged('post_install', '-at_install')
class TestCrossCompanyLead(TransactionCase):
    """A lead opened from a different company than its own.

    Added after Create Opportunity on a Manpower lead, while the user was
    working in Shipping, failed with

        Access Error: Access to unauthorized or invalid companies.

    Odoo requires the active company to be inside allowed_company_ids, and the
    lead actions were replacing that list with the lead's company alone. ES
    Global runs five companies, so this is the normal case, not an edge one.
    """

    def setUp(self):
        super().setUp()
        self.here = self.env.company
        self.other = self.env['res.company'].create({'name': 'Other ESG company'})
        self.env.user.company_ids = [(4, self.other.id)]
        self.customer = self.env['res.partner'].create({
            'name': 'Cross-company Customer', 'is_company': True})
        self.lead = self.env['crm.lead'].create({
            'name': 'Lead in the other company', 'type': 'lead', 'team_id': False,
            'partner_id': self.customer.id, 'company_id': self.other.id})

    def test_open_partner_keeps_the_active_company(self):
        ctx = self.lead.action_esg_kyc_open_partner()['context']
        self.assertIn(self.other.id, ctx['allowed_company_ids'])
        self.assertIn(self.here.id, ctx['allowed_company_ids'],
                      'Dropping the active company is what caused the Access Error.')

    def test_verify_wizard_keeps_the_active_company(self):
        ctx = self.lead._esg_verify_context()
        self.assertIn(self.other.id, ctx['allowed_company_ids'])
        self.assertIn(self.here.id, ctx['allowed_company_ids'])


@tagged('post_install', '-at_install')
class TestOpportunityGateRespectsSetting(TransactionCase):
    """Where the KYC gate fires.

    Added after converting a lead with an unverified customer was refused with
    "Customer ... has no valid KYC clearance ... and cannot be used on an
    opportunity", even though every company had Block Convert to Opportunity
    switched off. Two of the three callers reached the check without consulting
    the setting.

    The agreed flow: a lead converts once its customer is identified and
    carries the Unverified flag; KYC is enforced before the order is confirmed.
    """

    def setUp(self):
        super().setUp()
        self.company = self.env.company
        self.company.esg_kyc_gate_enabled = True
        self.customer = self.env['res.partner'].create({
            'name': 'Unverified Trading LLC', 'is_company': True})

    def _lead(self):
        return self.env['crm.lead'].create({
            'name': 'Gate placement lead', 'type': 'lead', 'team_id': False,
            'partner_id': self.customer.id, 'company_id': self.company.id})

    def test_conversion_allowed_when_the_block_is_off(self):
        self.company.esg_kyc_block_conversion = False
        lead = self._lead()
        lead.convert_opportunity(self.customer)
        self.assertEqual(lead.type, 'opportunity',
                         'With the block off, an unverified customer still converts.')

    def test_conversion_refused_when_the_block_is_on(self):
        self.company.esg_kyc_block_conversion = True
        lead = self._lead()
        with self.assertRaises(UserError):
            lead.convert_opportunity(self.customer)

    def test_order_confirmation_still_refuses_regardless(self):
        """The gate that must never relax."""
        self.company.esg_kyc_block_conversion = False
        order = self.env['sale.order'].create({
            'partner_id': self.customer.id, 'company_id': self.company.id,
            'team_id': False})
        with self.assertRaises(UserError):
            order._esg_kyc_check_confirmation()
