# -*- coding: utf-8 -*-
# Part of custom_crm_sales. See LICENSE file for full copyright and licensing details.
"""Walks every company and service line of the agreed process flow end to end.

The point of this file is not coverage for its own sake: it is to catch the
case where a service line's agreed rule quietly stops being enforced. Each row
of SCENARIOS is one line of the client's own process-flow dashboard - which
document the order ends in, whether in-house work skips the quotation, whether
the contract renews, whether an advance is required, and what the job is
anchored to. Every row is then driven through the same chain, so a rule that
only half-works shows up as a failure on that row rather than as a surprise in
front of the customer.

A row failing here means either the code drifted from the flow or the flow
changed and this table was not updated. Both are worth stopping for.
"""
from dateutil.relativedelta import relativedelta

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged

from .common import EsgSeededDataCase

PNG = ('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8A'
       'AwMCAO+aN1sAAAAASUVORK5CYII=')

# company, service line, end document, intercompany-direct, renews, advance %, job anchor
SCENARIOS = [
    ('ESGM', 'Manpower Services',               'service_order', True,  False,   0, 'general'),
    ('ESGM', 'Facility Management',             'service_order', True,  True,    0, 'building'),
    ('ESGM', 'Other / Camp Services',           'service_order', True,  False,   0, 'general'),
    ('ESGL', 'Storage and warehousing',         'service_order', True,  True,    0, 'building'),
    ('ESGL', 'Land transport',                  'service_order', True,  False,   0, 'general'),
    ('ESGL', 'Value Added Services',            'service_order', True,  False,   0, 'building'),
    ('ESGL', 'Sea Export',                      'sales_order',   False, False,   0, None),
    ('ESGL', 'Sea Import',                      'sales_order',   False, False,   0, None),
    ('ESGL', 'Air Export',                      'sales_order',   False, False,   0, None),
    ('ESGL', 'Clearance and delivery',          'sales_order',   False, False,   0, None),
    ('ESGL', 'Machinery Hiring',                'service_order', True,  False,   0, 'general'),
    ('ESGL', 'Scrap Sale',                      'sales_order',   False, False, 100, 'general'),
    ('ESGS', 'Agency Services',                 'pda',           False, False, 100, 'vessel'),
    ('ESGS', 'Husbandry Services',              'pda',           False, False, 100, 'vessel'),
    ('ESGS', 'Stevedoring',                     'sales_order',   False, True,    0, None),
    ('ESGS', 'Turnkey (Cargo Handling)',        'sales_order',   False, True,    0, 'vessel'),
    ('ESGE', 'Engineering & Technical Services', 'project_boq',  True,  False,   0, 'building'),
    ('ESGE', 'Elevator Management',             'amc_contract',  True,  True,    0, 'elevator'),
    ('ESGE', 'Workshop Services',               'job_card',      True,  False,   0, 'general'),
    ('EC',   'Industrial Catering',             'service_order', True,  True,    0, 'general'),
    ('EC',   'Event Catering',                  'sales_order',   True,  False,  50, 'general'),
]

COMPANY_NAMES = {
    'ESGM': 'Scenario ES Global Manpower',
    'ESGL': 'Scenario ES Global Logistics',
    'ESGS': 'Scenario ES Global Shipping',
    'ESGE': 'Scenario ES Global Engineering',
    'EC': 'Scenario Emirates Catering',
}


@tagged('post_install', '-at_install')
class TestArtifactScenarios(EsgSeededDataCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Company = cls.env['res.company']
        Line = cls.env['esg.crm.service.line']
        Type = cls.env['esg.crm.service.type']
        Anchor = cls.env['esg.job.anchor']

        cls.companies = {}
        cls.lines = {}
        cls.types = {}
        cls.anchors = {}

        for code, name in COMPANY_NAMES.items():
            company = Company.create({'name': name})
            company.esg_prequote_enabled = False
            if 'esg_kyc_gate_enabled' in company._fields:
                company.esg_kyc_gate_enabled = False
            cls.companies[code] = company

        all_companies = Company.browse([c.id for c in cls.companies.values()])
        cls.env['dynamic.approval.config'].search([
            ('model_name', 'in', ('sale.order', 'crm.lead')),
            ('company_id', 'in', all_companies.ids),
        ]).write({'active': False})

        for code, line_name, end_doc, inter, renew, advance, anchor in SCENARIOS:
            company = cls.companies[code]
            key = (code, line_name)
            line = Line.create({
                'name': '%s - %s' % (code, line_name),
                'company_ids': [fields.Command.set(company.ids)],
            })
            cls.lines[key] = line
            cls.types[key] = Type.create({
                'name': line_name,
                'service_line': line.id,
                'workflow_code': 'other',
                'esg_end_document_type': end_doc,
                'esg_intercompany_direct': inter,
                'esg_renewal_required': renew,
                'esg_renewal_notice_days': 60 if renew else 60,
                'esg_advance_required': bool(advance),
                'esg_advance_percent': advance,
                'margin_min_percent': 10.0,
                'esg_confirmation_documents': 'Client PO / LOA',
            })
            if anchor and (code, anchor) not in cls.anchors:
                cls.anchors[(code, anchor)] = Anchor.create({
                    'name': '%s %s' % (code, anchor),
                    'company_id': company.id,
                    'kind': anchor,
                    'reference': '%s-%s' % (code, anchor.upper()),
                })

        cls.user = cls.env['res.users'].create({
            'name': 'Scenario sales owner', 'login': 'scenario_sales_owner',
            'company_id': cls.companies['ESGM'].id,
            'company_ids': [fields.Command.set(all_companies.ids)],
            'group_ids': [fields.Command.set([
                cls.env.ref('sales_team.group_sale_salesman_all_leads').id,
                cls.env.ref('account.group_account_invoice').id,
            ])],
        })
        cls.customer = cls.env['res.partner'].create({'name': 'Scenario customer'})
        cls.product = cls.env['product.product'].create({
            'name': 'Scenario service', 'type': 'service', 'list_price': 1000.0})

    # -- helpers ---------------------------------------------------------

    def _order(self, code, line_name, anchor, accept=True, confirm=True, **values):
        company = self.companies[code]
        service_type = self.types[(code, line_name)]
        vals = {
            'partner_id': self.customer.id, 'company_id': company.id,
            'user_id': self.user.id, 'team_id': False,
            'esg_service_line': self.lines[(code, line_name)].id,
            'esg_service_type_id': service_type.id,
            'esg_job_scope': 'Agreed scope for %s' % line_name,
            'order_line': [fields.Command.create({
                'product_id': self.product.id, 'product_uom_qty': 1, 'price_unit': 1000.0})],
        }
        if anchor:
            vals.update(esg_job_anchor_kind=anchor, esg_job_linkage='new')
            if anchor == 'general':
                vals['esg_job_site'] = 'Scenario site'
            else:
                vals['esg_job_anchor_id'] = self.anchors[(code, anchor)].id
            if anchor == 'vessel':
                vals['esg_job_voyage'] = 'Voyage 01 / Port A'
        vals.update(values)
        order = self.env['sale.order'].create(vals)
        if accept:
            order.write({'signature': PNG, 'signed_by': 'Scenario signer',
                         'signed_on': fields.Datetime.now()})
        if confirm:
            order.action_confirm()
        return order

    def _settle_advance(self, order):
        wizard = self.env['esg.advance.confirm'].create({
            'order_id': order.id, 'reference': 'Scenario TT reference'})
        wizard.with_user(self.user).action_confirm()
        order.invalidate_recordset()

    # -- the master data has somewhere to put every agreed rule ----------

    def test_every_service_line_rule_is_expressible(self):
        """Each row's rules survive a round trip through the Service Type master."""
        for code, line_name, end_doc, inter, renew, advance, _anchor in SCENARIOS:
            with self.subTest(company=code, line=line_name):
                service_type = self.types[(code, line_name)]
                self.assertEqual(service_type.esg_end_document_type, end_doc)
                self.assertEqual(service_type.esg_intercompany_direct, inter)
                self.assertEqual(service_type.esg_renewal_required, renew)
                self.assertEqual(service_type.esg_advance_required, bool(advance))
                self.assertEqual(service_type.esg_advance_percent, advance)

    def test_service_line_is_offered_only_to_its_own_company(self):
        """Selecting a company must not surface another company's service lines."""
        for code, line_name, *_rest in SCENARIOS:
            with self.subTest(company=code, line=line_name):
                line = self.lines[(code, line_name)]
                self.assertEqual(line.company_ids, self.companies[code])

    # -- Gate 3: the advance ---------------------------------------------

    def test_advance_blocks_operational_release_until_finance_confirms(self):
        rows = [row for row in SCENARIOS if row[5]]
        self.assertTrue(rows, 'The flow has advance-paying service lines; none are in SCENARIOS.')
        for code, line_name, _doc, _inter, _renew, advance, anchor in rows:
            with self.subTest(company=code, line=line_name):
                order = self._order(code, line_name, anchor)
                self.assertTrue(order.esg_advance_required)
                self.assertEqual(order.esg_advance_percent, advance)
                self.assertAlmostEqual(
                    order.esg_advance_due, order.amount_total * advance / 100.0, places=2)
                self.assertTrue(order.esg_advance_blocked)
                self.assertFalse(order.esg_operations_released)
                with self.assertRaises(UserError), self.cr.savepoint():
                    order.with_user(self.user).action_esg_link_job()
                self.assertFalse(order.esg_job_id)

                self._settle_advance(order)
                self.assertFalse(order.esg_advance_blocked)
                order.with_user(self.user).action_esg_link_job()
                self.assertTrue(order.esg_job_id)
                self.assertTrue(order.esg_operations_released)

    def test_lines_without_an_advance_release_normally(self):
        for code, line_name, end_doc, _inter, _renew, advance, anchor in SCENARIOS:
            if advance or not anchor:
                continue
            with self.subTest(company=code, line=line_name):
                order = self._order(code, line_name, anchor)
                self.assertFalse(order.esg_advance_required)
                self.assertFalse(order.esg_advance_blocked)
                order.with_user(self.user).action_esg_link_job()
                self.assertTrue(order.esg_operations_released)

    def test_advance_cannot_be_self_confirmed_twice(self):
        code, line_name, _doc, _inter, _renew, _advance, anchor = next(
            row for row in SCENARIOS if row[5])
        order = self._order(code, line_name, anchor)
        self._settle_advance(order)
        with self.assertRaises(UserError), self.cr.savepoint():
            self._settle_advance(order)

    # -- the job anchor each service line uses ---------------------------

    def test_job_anchor_matches_the_agreed_anchor(self):
        for code, line_name, end_doc, _inter, _renew, advance, anchor in SCENARIOS:
            if not anchor:
                continue
            with self.subTest(company=code, line=line_name, anchor=anchor):
                order = self._order(code, line_name, anchor)
                if advance:
                    self._settle_advance(order)
                job = order.with_user(self.user).action_esg_link_job() and order.esg_job_id
                self.assertEqual(job.anchor_kind, anchor)
                if anchor == 'vessel':
                    self.assertTrue(job.voyage_reference)
                if anchor == 'general':
                    self.assertTrue(job.site_reference)

    def test_sales_order_only_lines_do_not_expect_a_job(self):
        """Stevedoring, freight and the other Sales-Order lines end at the order."""
        for code, line_name, end_doc, _inter, _renew, _advance, anchor in SCENARIOS:
            if end_doc != 'sales_order' or anchor:
                continue
            with self.subTest(company=code, line=line_name):
                order = self._order(code, line_name, None)
                self.assertFalse(order._esg_job_linkage_expected())
                activity = self.env.ref('custom_crm_sales.activity_job_linkage')
                self.assertFalse(order.activity_ids.filtered(
                    lambda a: a.activity_type_id == activity))

    def test_vessel_job_without_a_voyage_is_refused(self):
        rows = [r for r in SCENARIOS if r[6] == 'vessel']
        self.assertTrue(rows)
        code, line_name, _doc, _inter, _renew, advance, anchor = rows[0]
        order = self._order(code, line_name, anchor, esg_job_voyage=False)
        if advance:
            self._settle_advance(order)
        with self.assertRaises(UserError), self.cr.savepoint():
            order.with_user(self.user).action_esg_link_job()

    # -- in-house and group work -----------------------------------------

    def test_intercompany_lines_skip_the_quotation_checklist(self):
        for code, line_name, _doc, inter, _renew, _advance, _anchor in SCENARIOS:
            with self.subTest(company=code, line=line_name, intercompany=inter):
                lead = self.env['crm.lead'].create({
                    'name': 'Intercompany %s %s' % (code, line_name),
                    'type': 'opportunity', 'team_id': False,
                    'partner_id': self.customer.id,
                    'company_id': self.companies[code].id,
                    'user_id': self.user.id,
                    'esg_enquiry_type': 'intercompany',
                    'esg_service_line': self.lines[(code, line_name)].id,
                    'esg_service_type_id': self.types[(code, line_name)].id,
                    'esg_scope': 'In-house scope',
                })
                self.assertEqual(lead.esg_is_intercompany_direct, inter)
                if inter:
                    lead._esg_assert_prequote_ready()
                else:
                    with self.assertRaises(UserError), self.cr.savepoint():
                        lead._esg_assert_prequote_ready()

    def test_third_party_enquiry_still_needs_the_checklist(self):
        """The bypass must key on the enquiry being in-house, not on the line."""
        code, line_name = next((row[0], row[1]) for row in SCENARIOS if row[3])
        lead = self.env['crm.lead'].create({
            'name': 'Third party enquiry', 'type': 'opportunity', 'team_id': False,
            'partner_id': self.customer.id, 'company_id': self.companies[code].id,
            'user_id': self.user.id, 'esg_enquiry_type': 'new_enquiry',
            'esg_service_line': self.lines[(code, line_name)].id,
            'esg_service_type_id': self.types[(code, line_name)].id,
            'esg_scope': 'Third party scope',
        })
        self.assertFalse(lead.esg_is_intercompany_direct)
        with self.assertRaises(UserError), self.cr.savepoint():
            lead._esg_assert_prequote_ready()

    # -- renewals ---------------------------------------------------------

    def test_renewing_lines_raise_their_renewal_inside_the_notice_window(self):
        rows = [row for row in SCENARIOS if row[4]]
        self.assertTrue(rows, 'The flow has annually renewing lines; none are in SCENARIOS.')
        for code, line_name, _doc, _inter, _renew, advance, anchor in rows:
            with self.subTest(company=code, line=line_name):
                company = self.companies[code]
                company.esg_renewal_enabled = True
                order = self._order(
                    code, line_name, anchor,
                    esg_expected_start_date=fields.Date.context_today(self.env.user)
                    - relativedelta(days=335),
                    esg_duration=12, esg_duration_unit='months')
                self.assertTrue(order.esg_contract_end_date)
                self.env['sale.order']._cron_esg_contract_renewals()
                order.invalidate_recordset()
                self.assertTrue(
                    order.esg_renewal_lead_id,
                    'No renewal enquiry was raised for %s inside its notice window.' % line_name)
                self.assertEqual(order.esg_renewal_lead_id.esg_enquiry_type, 'renewal')
                self.assertEqual(order.esg_renewal_lead_id.company_id, company)
                self.assertEqual(
                    order.esg_renewal_lead_id.esg_service_type_id, self.types[(code, line_name)])

    def test_renewal_is_not_raised_outside_the_notice_window(self):
        code, line_name, _doc, _inter, _renew, _advance, anchor = next(
            row for row in SCENARIOS if row[4])
        self.companies[code].esg_renewal_enabled = True
        order = self._order(
            code, line_name, anchor,
            esg_expected_start_date=fields.Date.context_today(self.env.user),
            esg_duration=12, esg_duration_unit='months')
        self.env['sale.order']._cron_esg_contract_renewals()
        order.invalidate_recordset()
        self.assertFalse(order.esg_renewal_lead_id)

    def test_non_renewing_lines_never_raise_a_renewal(self):
        for code, line_name, _doc, _inter, renew, _advance, anchor in SCENARIOS:
            if renew:
                continue
            with self.subTest(company=code, line=line_name):
                self.companies[code].esg_renewal_enabled = True
                order = self._order(
                    code, line_name, anchor,
                    esg_expected_start_date=fields.Date.context_today(self.env.user)
                    - relativedelta(days=335),
                    esg_duration=12, esg_duration_unit='months')
                self.env['sale.order']._cron_esg_contract_renewals()
                order.invalidate_recordset()
                self.assertFalse(order.esg_renewal_lead_id)

    # -- charge-master pricing --------------------------------------------

    def test_minimum_charge_applies_and_is_flagged(self):
        lead = self._pricing_lead('ESGL', 'Storage and warehousing')
        line = self.env['esg.boq.line'].create({
            'lead_id': lead.id, 'product_id': self.product.id, 'quantity': 10.0,
            'unit_cost': 5.0, 'unit_price': 8.0,
            'esg_charge_rule': 'minimum_charge', 'esg_minimum_charge': 250.0,
        })
        self.assertEqual(line.price_total, 250.0)
        self.assertTrue(line.esg_minimum_applied)
        line.quantity = 100.0
        self.assertEqual(line.price_total, 800.0)
        self.assertFalse(line.esg_minimum_applied)

    def test_pass_through_recovers_cost_and_is_not_a_margin_exception(self):
        lead = self._pricing_lead('ESGL', 'Clearance and delivery')
        line = self.env['esg.boq.line'].create({
            'lead_id': lead.id, 'product_id': self.product.id, 'quantity': 1.0,
            'unit_cost': 400.0, 'unit_price': 400.0, 'esg_charge_rule': 'pass_through',
        })
        self.assertEqual(line.price_total, 400.0)
        self.assertEqual(line.esg_margin, 0.0)
        self.assertFalse(line.below_margin_min)
        self.assertEqual(line.status, 'ok')

    def test_a_priced_line_below_the_minimum_margin_is_still_flagged(self):
        lead = self._pricing_lead('ESGL', 'Land transport')
        line = self.env['esg.boq.line'].create({
            'lead_id': lead.id, 'product_id': self.product.id, 'quantity': 1.0,
            'unit_cost': 980.0, 'unit_price': 1000.0,
        })
        self.assertTrue(line.below_margin_min)
        self.assertTrue(lead.esg_below_margin_min)

    def _pricing_lead(self, code, line_name):
        return self.env['crm.lead'].create({
            'name': 'Pricing %s' % line_name, 'type': 'opportunity', 'team_id': False,
            'partner_id': self.customer.id, 'company_id': self.companies[code].id,
            'user_id': self.user.id,
            'esg_service_line': self.lines[(code, line_name)].id,
            'esg_service_type_id': self.types[(code, line_name)].id,
        })

    # -- the master data itself must stay honest ---------------------------

    def test_advance_percentage_must_be_sensible(self):
        service_type = self.types[('ESGS', 'Agency Services')]
        for bad in (0.0, -5.0, 120.0):
            with self.subTest(percent=bad), self.assertRaises(ValidationError), self.cr.savepoint():
                service_type.esg_advance_percent = bad
