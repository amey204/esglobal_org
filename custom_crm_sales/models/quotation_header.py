# -*- coding: utf-8 -*-
"""The proposal header the client's own Commercial Offer prints.

Their format carries To / From / Company / Cc / Site / Requirements / Region, a
date and a reference such as ESGM/MPO/1714 Rev-03. Most of that already exists
on the opportunity; this adds the three pieces that did not (Region, Cc and the
reference) and, more importantly, makes the whole header DERIVE from the
opportunity.

Until now the header travelled as ``default_`` values in the context built by
the New Quotation button. Any other route to a quotation -- a revision, an
import, an RPC call, or simply setting Opportunity on a blank quotation --
produced an order with the service line and scope filled in but the site,
contract period and requirement fields blank, because nothing re-read them from
the lead. The quotation is a statement of what the opportunity agreed, so the
opportunity is the single source for it.
"""
from odoo import api, fields, models, _

EMIRATES = [
    ('abu_dhabi', 'Abu Dhabi'), ('dubai', 'Dubai'), ('sharjah', 'Sharjah'),
    ('ajman', 'Ajman'), ('umm_al_quwain', 'Umm Al Quwain'),
    ('ras_al_khaimah', 'Ras Al Khaimah'), ('fujairah', 'Fujairah'),
    ('outside_uae', 'Outside UAE'),
]

# Quotation field -> the opportunity field it is taken from. Everything the
# printed header shows is in here, so there is one list to maintain rather than
# a context builder and a create hook that can drift apart.
HEADER_FROM_LEAD = {
    'esg_region': 'esg_region',
    'esg_cc_partner_id': 'esg_cc_partner_id',
    'esg_site_location': 'site_location',
    'esg_contract_period': 'contract_period',
    'esg_expected_start_date': 'expected_start_date',
    'esg_duration': 'duration',
    'esg_duration_unit': 'duration_unit',
    'esg_duration_extendable': 'duration_extendable',
    'esg_documents_certifications': 'documents_certifications',
    'esg_pass_requirements': 'pass_requirements',
    'esg_other_requirements': 'other_requirements',
    'esg_enquiry_reference': 'enquiry_reference',
    'esg_service_line': 'esg_service_line',
    'esg_service_type_id': 'esg_service_type_id',
}

# The manpower-supply terms, which belong only on a deal that supplies people.
HEADER_FROM_LEAD_MANPOWER = {
    'esg_working_hours_shift': 'working_hours_shift',
    'esg_working_days_per_month': 'working_days_per_month',
    'esg_working_days_confirmed': 'working_days_confirmed',
    'esg_ramadan_worked_hours': 'ramadan_worked_hours',
    'esg_ramadan_billed_hours': 'ramadan_billed_hours',
    'esg_accommodation_responsibility': 'accommodation_responsibility',
    'esg_transport_responsibility': 'transport_responsibility',
    'esg_food_responsibility': 'food_responsibility',
}


class Company(models.Model):
    _inherit = 'res.company'
    esg_doc_code = fields.Char(
        string='Document Code', size=8,
        help='Short code used in proposal references, e.g. ESGM in '
             'ESGM/MPO/1714. Leave empty to fall back to the quotation number.')


class ServiceLineCode(models.Model):
    _inherit = 'esg.crm.service.line'
    esg_doc_code = fields.Char(
        string='Document Code', size=8,
        help='Short code used in proposal references, e.g. MPO for Manpower '
             'Outsourcing or FM for Facility Management.')


class LeadQuotationHeader(models.Model):
    _inherit = 'crm.lead'
    esg_region = fields.Selection(
        EMIRATES, string='Region', tracking=True,
        help='The emirate the work is in. Printed in the proposal header.')
    esg_cc_partner_id = fields.Many2one(
        'res.partner', string='Copy To (Cc)',
        help='The person copied on the proposal. Printed in the header and '
             'copied on the covering email.')


class SaleQuotationHeader(models.Model):
    _inherit = 'sale.order'
    esg_region = fields.Selection(EMIRATES, string='Region')
    esg_cc_partner_id = fields.Many2one('res.partner', string='Copy To (Cc)')
    esg_signatory_id = fields.Many2one(
        'res.users', string='Proposal Signatory',
        compute='_compute_esg_signatory_id', store=True, readonly=False,
        help='Who the proposal is issued by. The client\'s own offers are '
             'signed by the General Manager, not by the salesperson who '
             'prepared them, so this defaults to the company approver and can '
             'be overridden.')
    esg_ref_base = fields.Char(
        string='Reference Series Number', readonly=True, copy=False, index=True,
        help='The company/division part of the proposal reference, drawn once '
             'from that division\'s own series and never recalculated. A '
             'revision keeps the base it was raised against.')
    esg_ref_no = fields.Char(
        string='Proposal Reference', compute='_compute_esg_ref_no', store=True,
        help='Reference in the client\'s own shape, company/division/number '
             'plus the revision. Falls back to the quotation number where the '
             'company or service line has no document code set.')

    def _esg_ref_sequence(self):
        """The numbering series for this company and division.

        The client numbers proposals per company AND per division --
        ESGM/MPO/1714 and ESGM/FM/023 run independently -- so one series per
        pair is created the first time that pair raises a proposal, rather than
        seeding dozens up front for combinations that may never be used.
        """
        self.ensure_one()
        company_code = (self.company_id.esg_doc_code or '').strip().upper()
        line_code = (self.esg_service_line.esg_doc_code or '').strip().upper()
        if not company_code or not line_code:
            return self.env['ir.sequence'].browse()
        code = 'esg.proposal.%s.%s' % (company_code.lower(), line_code.lower())
        Sequence = self.env['ir.sequence'].sudo()
        sequence = Sequence.search([
            ('code', '=', code), ('company_id', '=', self.company_id.id)], limit=1)
        if not sequence:
            sequence = Sequence.create({
                'name': 'Proposal %s/%s' % (company_code, line_code),
                'code': code,
                'company_id': self.company_id.id,
                'prefix': '%s/%s/' % (company_code, line_code),
                'padding': 4,
                'implementation': 'no_gap',
            })
        return sequence

    def _esg_assign_ref_base(self):
        """Draw the reference once. A revision inherits its root's reference."""
        for order in self:
            if order.esg_ref_base:
                continue
            root = order.esg_revision_root_id if 'esg_revision_root_id' in order._fields else False
            if root and root.esg_ref_base:
                order.esg_ref_base = root.esg_ref_base
                continue
            sequence = order._esg_ref_sequence()
            if sequence:
                order.esg_ref_base = sequence.next_by_id()

    @api.depends('company_id', 'user_id')
    def _compute_esg_signatory_id(self):
        """Default the signatory to the company's approver, falling back to the
        salesperson.

        The approver field belongs to esglobal_kyc, which depends on this
        module, so it cannot be named in api.depends here -- the registry would
        refuse to load. It is read defensively instead: present when the KYC
        module is installed, absent and harmless when it is not.
        """
        for order in self:
            approver = False
            company = order.company_id
            if company and 'esg_kyc_primary_approver_id' in company._fields:
                approver = company.esg_kyc_primary_approver_id
            order.esg_signatory_id = approver or order.user_id

    @api.depends('name', 'esg_ref_base', 'esg_revision_number')
    def _compute_esg_ref_no(self):
        for order in self:
            ref = order.esg_ref_base or order.name or ''
            revision = order.esg_revision_number if 'esg_revision_number' in order._fields else 0
            order.esg_ref_no = '%s Rev-%02d' % (ref, revision) if revision else ref

    @api.model
    def _esg_header_values_from_lead(self, lead):
        """Everything the proposal header takes from the opportunity."""
        values = {}
        for target, source in HEADER_FROM_LEAD.items():
            if target in self._fields and source in lead._fields:
                value = lead[source]
                values[target] = value.id if hasattr(value, 'id') else value
        if lead._esg_supplies_manpower():
            for target, source in HEADER_FROM_LEAD_MANPOWER.items():
                if target in self._fields and source in lead._fields:
                    values[target] = lead[source]
        return values

    @api.model_create_multi
    def create(self, vals_list):
        prepared = []
        for vals in vals_list:
            vals = dict(vals)
            lead_id = vals.get('opportunity_id') or self.env.context.get('default_opportunity_id')
            if lead_id:
                lead = self.env['crm.lead'].browse(lead_id).exists()
                if lead:
                    lead.check_access('read')
                    for key, value in self._esg_header_values_from_lead(lead).items():
                        vals.setdefault(key, value)
            prepared.append(vals)
        orders = super().create(prepared)
        orders._esg_assign_ref_base()
        return orders

    def action_esg_refresh_header_from_opportunity(self):
        """Re-read the header from the opportunity after the deal has moved on."""
        for order in self:
            order.check_access('write')
            if not order.opportunity_id:
                continue
            order.write(order._esg_header_values_from_lead(order.opportunity_id))
        return True
