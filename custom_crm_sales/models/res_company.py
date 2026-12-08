# -*- coding: utf-8 -*-
# Part of custom_crm_sales. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    esg_portal_offer_template = fields.Selection(
        [
            ('standard', 'Standard Odoo quotation'),
            ('manpower', 'Manpower commercial proposal'),
            ('catering', 'Catering services proposal'),
            ('air_import', 'Air import logistics quotation'),
            ('shipping_pda', 'Shipping PDA and pro forma'),
        ],
        string='Customer portal offer template', default='standard',
        help='Select the company-specific proposal layout used on this company’s customer quotation preview.',
    )
    esg_offer_validity_unit = fields.Selection(
        [('working_days', 'Working days'), ('days', 'Calendar days'), ('months', 'Months')],
        string='Offer validity unit', default='working_days',
    )
    esg_commercial_offer_enabled = fields.Boolean(
        string='Use commercial offer on customer portal',
        help='Show this company’s configured commercial proposal in the customer quotation preview.',
    )
    esg_offer_validity_days = fields.Integer(string='Offer validity amount')
    esg_offer_greeting = fields.Char(string='Offer greeting')
    esg_offer_introduction = fields.Text(string='Company introduction')
    esg_offer_services = fields.Text(string='Services offered')
    esg_offer_vision = fields.Text(string='Company vision')
    esg_offer_billing_hours = fields.Text(string='Working and billing hours terms')
    esg_offer_billing_terms = fields.Text(string='Billing terms')
    esg_offer_price_includes = fields.Text(string='Price includes')
    esg_offer_ramadan_terms = fields.Text(string='Ramadan working terms')
    esg_offer_site_safety = fields.Text(string='Site safety terms')
    esg_offer_mobilization = fields.Text(string='Mobilization terms')
    esg_offer_training = fields.Text(string='Training terms')
    esg_offer_supervision = fields.Text(string='Supervision terms')
    esg_offer_termination = fields.Text(string='Off-hiring and termination terms')
    esg_offer_tax_terms = fields.Text(string='Tax terms')
    esg_offer_payment_terms = fields.Text(string='Payment terms')
    esg_offer_demobilization = fields.Text(string='Demobilization terms')
    esg_offer_gate_pass = fields.Text(string='Gate pass terms')
    esg_offer_payment_methods = fields.Char(string='Accepted payment methods')
    esg_offer_credentials = fields.Text(string='Customer credentials checklist')
    esg_offer_closing = fields.Text(string='Offer closing text')
    esg_offer_acceptance_text = fields.Text(string='Customer acceptance text')
    esg_offer_bank_name = fields.Char(string='Offer bank name')
    esg_offer_bank_branch = fields.Char(string='Offer bank branch')
    esg_offer_bank_country = fields.Char(string='Offer bank country')
    esg_offer_bank_account = fields.Char(string='Offer bank account number')
    esg_offer_bank_iban = fields.Char(string='Offer bank IBAN')
    esg_offer_profile_initialized = fields.Boolean(copy=False, groups='base.group_system')
    esg_offer_signatory_name = fields.Char(string='Offer signatory name')
    esg_offer_signatory_title = fields.Char(string='Offer signatory title')
    esg_offer_bank_id = fields.Many2one(
        'res.partner.bank', string='Offer bank account',
        domain="[('partner_id', '=', partner_id)]",
        help='Bank account to display on this company’s customer offer. Leave blank to omit bank details.',
    )
    esg_catering_profile_initialized = fields.Boolean(copy=False, groups='base.group_system')
    esg_catering_offer_introduction = fields.Text(string='Catering proposal introduction')
    esg_catering_description_of_work = fields.Text(string='Description of catering service')
    esg_catering_caterer_obligations = fields.Text(string='Caterer obligations')
    esg_catering_client_obligations = fields.Text(string='Client obligations')
    esg_catering_billing_terms = fields.Text(string='Catering billing basis')
    esg_catering_packing_terms = fields.Text(string='Packaging and extra charges')
    esg_catering_price_revision_terms = fields.Text(string='Price revision terms')
    esg_catering_special_events_terms = fields.Text(string='Special events and menu terms')
    esg_catering_payment_terms = fields.Text(string='Catering payment terms')
    esg_catering_tax_terms = fields.Text(string='Catering tax terms')
    esg_catering_jurisdiction_terms = fields.Text(string='Jurisdiction and applicable law')
    esg_catering_timeline_terms = fields.Text(string='Service timeline')
    esg_logistics_profile_initialized = fields.Boolean(copy=False, groups='base.group_system')
    esg_logistics_offer_introduction = fields.Text(string='Logistics quotation introduction')
    esg_logistics_terms = fields.Text(
        string='Logistics terms and exclusions',
        help='Enter reusable company terms, one clause per line. Customer and shipment details belong on each quotation.',
    )
    esg_shipping_usd_bank_id = fields.Many2one(
        'res.partner.bank', string='Shipping USD bank account',
        domain="[('partner_id', '=', partner_id)]",
        help='Optional USD account printed beside the AED offer bank on shipping documents.',
    )
    esg_shipping_pda_terms = fields.Text(
        string='Shipping PDA remarks',
        help='Reusable shipping PDA terms, one paragraph per line. Enter approved company wording only.',
    )
    esg_shipping_proforma_note = fields.Text(
        string='Shipping pro forma note',
        help='Optional reusable wording shown beneath the shipping pro forma totals.',
    )
    esg_shipping_profile_initialized = fields.Boolean(copy=False, groups='base.group_system')

    @api.model
    def _esg_seed_shipping_commercial_offer(self):
        """Select the requested layout once; never copy sample deal or bank values."""
        company = self.search([('name', '=', 'E S GLOBAL SHIPPING LLC')], limit=1)
        if not company or company.esg_shipping_profile_initialized:
            return
        values = {'esg_shipping_profile_initialized': True}
        if company.esg_portal_offer_template == 'standard':
            values.update({
                'esg_portal_offer_template': 'shipping_pda',
                'esg_commercial_offer_enabled': True,
            })
        banks = company.partner_id.bank_ids
        aed_banks = banks.filtered(lambda bank: bank.currency_id.name == 'AED')
        usd_banks = banks.filtered(lambda bank: bank.currency_id.name == 'USD')
        if not company.esg_offer_bank_id and len(aed_banks) == 1:
            values['esg_offer_bank_id'] = aed_banks.id
        if not company.esg_shipping_usd_bank_id and len(usd_banks) == 1:
            values['esg_shipping_usd_bank_id'] = usd_banks.id
        company.write(values)

    @api.onchange('esg_portal_offer_template')
    def _onchange_esg_portal_offer_template(self):
        for company in self:
            company.esg_commercial_offer_enabled = company.esg_portal_offer_template in ('manpower', 'catering', 'air_import', 'shipping_pda')

    esg_company_code = fields.Char(
        string='Document Code',
        help='Short code for this company (e.g. "ESGM"), inserted into the Enquiry Number '
             'and Job Number sequences right after their fixed prefix - matches the manager '
             'artifact\'s per-company numbering (ENQ/ESGM/2026/00001, JOB/ESGL/2026/00001, ...). '
             'Leave blank to keep the plain ENQ/2026/00001 / JOB/2026/00001 format.',
    )

    def _esg_prefix_document_number(self, number):
        """Insert this company's own esg_company_code right after a sequence number's first
        '/' segment (e.g. 'ENQ/2026/00001' -> 'ENQ/ESGM/2026/00001'). Purely data-driven: no
        company-to-code mapping lives in code, so a new company only needs this field set,
        never a code change.
        """
        self.ensure_one()
        if number and self.esg_company_code and '/' in number:
            head, rest = number.split('/', 1)
            return '%s/%s/%s' % (head, self.esg_company_code, rest)
        return number

    @api.model
    def _esg_seed_manpower_commercial_offer(self):
        """Load the supplied first-company offer copy once into editable company settings."""
        company = self.search([('name', '=', 'E S GLOBAL MANPOWER LLC')], limit=1)
        if not company:
            return
        if company.esg_offer_profile_initialized:
            if company.esg_commercial_offer_enabled and company.esg_portal_offer_template == 'standard':
                company.esg_portal_offer_template = 'manpower'
            return
        company.write({
            'esg_portal_offer_template': 'manpower',
            'esg_commercial_offer_enabled': True,
            'esg_offer_validity_days': 3,
            'esg_offer_greeting': 'Dear',
            'esg_offer_introduction': (
                'We welcome you to E S Global Manpower LLC, an officially licensed on-demand '
                'labour supply and HR solutions company with a workforce of 2,500. We provide '
                'skilled, semi-skilled and unskilled personnel to meet the needs of the '
                'industrial sector on short-term and long-term contracts across the Gulf region.'
            ),
            'esg_offer_services': (
                'HR solutions\n'
                'Manpower services – skilled, semi-skilled and unskilled resources\n'
                'HR outsourcing and contract staffing\n'
                'Payroll management\n'
                'Recruitment\n'
                'Interim management solutions'
            ),
            'esg_offer_vision': (
                'To be a leading service provider recognized for quality services by '
                'strengthening relationships with our people, clients and vendors.'
            ),
            'esg_offer_billing_hours': (
                'The working hours and minimum chargeable hours for each position are shown '
                'in the rate table above. Weekly offs and public holidays are billed as stated '
                'in the quotation and signed agreement.'
            ),
            'esg_offer_billing_terms': (
                'Monthly invoices are raised for the requested service period and other '
                'agreed charges. Invoices are payable within the payment period shown on '
                'this quotation. Overdue payment charges stated in the signed agreement '
                'apply to outstanding amounts.'
            ),
            'esg_offer_price_includes': (
                'Monthly salary, manpower benefits, accommodation with cooking facilities, '
                'transport to and from the workplace, basic PPE, annual leave, air passage '
                'allowance, end-of-service benefits and medical cover as required by UAE law.'
            ),
            'esg_offer_ramadan_terms': (
                'During Ramadan, normal working hours are adjusted in accordance with '
                'applicable law. The Ramadan worked and billed hours shown above determine '
                'the applicable contractual chargeable hours.'
            ),
            'esg_offer_site_safety': (
                'A site survey will be conducted before deployment to review workplace '
                'safety requirements and standards.'
            ),
            'esg_offer_mobilization': 'Mobilization is planned upon signing the contract, subject to required approvals.',
            'esg_offer_training': 'The company will provide on-the-job training to assigned personnel.',
            'esg_offer_supervision': 'The company will supervise and manage personnel operationally.',
            'esg_offer_termination': (
                'The requested contract duration is to be utilized. Off-hiring or termination '
                'before the end of the agreed duration may result in charges for the remaining '
                'contracted hours, as set out in the signed agreement.'
            ),
            'esg_offer_tax_terms': (
                'Quoted rates exclude VAT where applicable. The tax amount and total shown '
                'above are calculated from the taxes configured on this quotation.'
            ),
            'esg_offer_payment_terms': (
                'Payment is due within the payment period shown on this quotation, subject to '
                'approved customer credit terms. Any late-payment charge is as stated in the '
                'signed agreement.'
            ),
            'esg_offer_demobilization': (
                'The company reserves the right to withdraw personnel in the event of '
                'non-payment in accordance with the signed agreement.'
            ),
            'esg_offer_payment_methods': 'Bank transfer / cheque',
            'esg_offer_credentials': (
                'Valid trade licence / commercial registration copy\n'
                'Tax certificate\n'
                'Valid passport copies of the trade licence holder\n'
                'Authorized signatory documents: power of attorney, passport and visa page, and Emirates ID\n'
                'Completed and approved credit application form\n'
                'Client referrals'
            ),
            'esg_offer_closing': (
                'If this offer meets your requirements, please complete and return the '
                'acceptance through the quotation approval controls. Please contact your '
                'sales representative if you have any questions. Thank you for considering us.'
            ),
            'esg_offer_acceptance_text': 'We accept the rates and terms stated in this commercial proposal, subject to the quotation and signed agreement.',
            'esg_offer_signatory_name': 'Keith Dias',
            'esg_offer_signatory_title': 'General Manager',
            'esg_offer_bank_name': 'Abu Dhabi Commercial Bank',
            'esg_offer_bank_branch': 'Ras Al Khaimah Branch',
            'esg_offer_bank_country': 'United Arab Emirates',
            'esg_offer_bank_account': '11232377920001',
            'esg_offer_bank_iban': 'AE070030011232377920001',
            'esg_offer_profile_initialized': True,
        })

    @api.model
    def _esg_seed_catering_commercial_offer(self):
        """Load shared ECS catering wording; all customer details and prices stay on quotations."""
        company = self.search([('name', '=', 'EMIRATES CATERING SERVICES LLC')], limit=1)
        if not company or company.esg_catering_profile_initialized:
            return
        company.write({
            'esg_portal_offer_template': 'catering',
            'esg_commercial_offer_enabled': True,
            'esg_offer_validity_days': 1,
            'esg_offer_validity_unit': 'months',
            'esg_offer_greeting': 'Dear',
            'esg_offer_signatory_name': 'Ronald J D’Douza',
            'esg_offer_signatory_title': 'General Manager',
            'esg_catering_offer_introduction': (
                'Thank you for your enquiry. We are pleased to submit this catering services '
                'proposal for your review and consideration.'
            ),
            'esg_catering_description_of_work': (
                'Meals are prepared in the caterer’s central kitchen and delivered to the '
                'customer’s site in accordance with the meal items, quantities, service '
                'locations and schedules recorded on this quotation. The customer should '
                'provide the confirmed meal requirements and man-days in advance for the '
                'following service day. Any detailed menu or scope agreed with the customer '
                'should be recorded in the quotation lines or attached to the quotation.'
            ),
            'esg_catering_caterer_obligations': (
                'Prepare and transport the meals to the customer’s facility; comply with the '
                'customer’s applicable HSE requirements; arrange for the hygiene manager to '
                'visit at least monthly and audit service standards against the relevant local '
                'municipality requirements; provide trained catering personnel and be '
                'responsible for their sponsorship, salaries, benefits, uniforms, medical '
                'certificates and food-handling certificates in accordance with local '
                'regulations; and provide vehicles required to transport food to the customer.'
            ),
            'esg_catering_client_obligations': (
                'Provide a well-equipped and furnished dining hall, service fixtures and agreed '
                'serving equipment. The customer is responsible for maintenance, calibration, '
                'repair or replacement of customer-provided equipment, including bain-marie '
                'equipment, as agreed. Provide cafeteria cleanliness and maintenance, tray '
                'collection trolleys where required, storage areas, fire-safety equipment, '
                'potable water, electricity, drainage, garbage clearance and first-aid support. '
                'Provide reasonable use of telecommunications facilities where needed and free '
                'accommodation for the caterer’s staff on the customer premises.'
            ),
            'esg_catering_billing_terms': (
                'Billing is based on the minimum guaranteed number of man-days or actual '
                'consumption at each premises, whichever is higher, as agreed for the quotation.'
            ),
            'esg_catering_packing_terms': (
                'Any applicable packaging or extra-service charges must be added as separate '
                'quotation lines so the customer can see the configured quantity, unit rate, '
                'tax and total for this offer.'
            ),
            'esg_catering_price_revision_terms': (
                'Quoted prices may be reviewed if market inflation, force majeure or government '
                'policy materially affects service costs. Any revised rates require mutual '
                'written agreement before they apply.'
            ),
            'esg_catering_special_events_terms': (
                'Menus for Iftar, Suhoor and other special events are to be agreed in writing '
                'before the service is provided. Record agreed event meals and charges on the '
                'quotation or an approved variation.'
            ),
            'esg_catering_payment_terms': (
                'Monthly invoices must be supported with service details. Payment is due within '
                'the payment term shown on this quotation.'
            ),
            'esg_catering_tax_terms': (
                'Quoted rates exclude VAT where applicable. The tax and total shown on this '
                'quotation are calculated from its configured taxes.'
            ),
            'esg_catering_jurisdiction_terms': (
                'Any dispute should first be addressed amicably by both parties. If unresolved, '
                'it may be referred for legal resolution within the jurisdiction of Ras Al '
                'Khaimah, as applicable to the signed contract.'
            ),
            'esg_catering_timeline_terms': 'Service commencement and delivery timelines are to be agreed between the caterer and the customer.',
            'esg_offer_closing': (
                'Please contact your sales representative if you need further information. '
                'We look forward to your feedback and the opportunity to work with you.'
            ),
            'esg_offer_acceptance_text': (
                'The customer accepts the meal rates and conditions stated in this quotation, '
                'subject to the scope and terms agreed by both parties.'
            ),
            'esg_catering_profile_initialized': True,
        })

    @api.model
    def _esg_seed_logistics_commercial_offer(self):
        """Enable the logistics layout for the ES Global Logistics company once.

        No customer, shipment, rate, or legal-term values from the sample quotation
        are seeded; those are entered per sale order or configured by the company.
        """
        company = self.search([('name', '=', 'ES GLOBAL LOGISTICS LLC OPC')], limit=1)
        if not company:
            return
        if company.esg_logistics_profile_initialized:
            if company.esg_commercial_offer_enabled and company.esg_portal_offer_template == 'standard':
                company.esg_portal_offer_template = 'air_import'
            return
        company.write({
            'esg_portal_offer_template': 'air_import',
            'esg_commercial_offer_enabled': True,
            'esg_logistics_profile_initialized': True,
        })
