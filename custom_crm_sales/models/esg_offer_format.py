# -*- coding: utf-8 -*-
"""Commercial offer format per business.

The printed proposal used to be chosen once per company. A company here sells
several businesses -- Manpower also sells Facility Management, Logistics sells
freight forwarding as well as warehousing and transport -- and each business
issues its own document. The format is therefore taken from the deal's
Service Line first, and from the company only when the line names none.
"""
from odoo import Command, api, fields, models

OFFER_FORMATS = [
    ('standard', 'Standard Odoo quotation'),
    ('manpower', 'Manpower commercial proposal'),
    ('fm', 'Facility management proposal'),
    ('proposal', 'General commercial proposal'),
    ('catering', 'Catering services proposal'),
    ('air_import', 'Freight forwarding quotation'),
    ('shipping_pda', 'Shipping PDA and pro forma'),
]

PPM_FREQUENCY = [
    ('weekly', 'Weekly'), ('monthly', 'Monthly'), ('quarterly', 'Quarterly'),
    ('half_yearly', 'Half-Yearly'), ('yearly', 'Yearly'), ('on_call', 'On call'),
]


class EsgCrmServiceLineOffer(models.Model):
    _inherit = 'esg.crm.service.line'

    esg_offer_template = fields.Selection(
        [f for f in OFFER_FORMATS if f[0] != 'catering'], string='Offer Format',
        help='The printed proposal for deals on this Service Line. Leave empty to '
             'use the company\'s default format.')


class ResCompanyOfferFormat(models.Model):
    _inherit = 'res.company'

    esg_portal_offer_template = fields.Selection(
        selection_add=[('fm', 'Facility management proposal'),
                       ('proposal', 'General commercial proposal')],
        ondelete={'fm': 'set default', 'proposal': 'set default'})
    esg_fm_terms = fields.Text(
        string='FM Terms and Conditions',
        help='One condition per line; printed as a numbered list on facility '
             'management proposals.')
    esg_fm_standards = fields.Text(
        string='FM Standards',
        help='One standard per line (ISO 41001, SFG20, ...); printed on facility '
             'management proposals.')
    esg_general_terms = fields.Text(
        string='General Proposal Terms',
        help='One condition per line; printed on general commercial proposals.')


class EsgFmScopeLine(models.Model):
    """One asset group in a facility management scope of works."""
    _name = 'esg.fm.scope.line'
    _description = 'FM Scope of Works Line'
    _order = 'sequence, id'

    sequence = fields.Integer(default=10)
    lead_id = fields.Many2one('crm.lead', ondelete='cascade', index='btree_not_null')
    order_id = fields.Many2one('sale.order', ondelete='cascade', index='btree_not_null')
    category = fields.Char(required=True, help='Electrical, Power Backup, Plumbing & Drainage, ...')
    asset = fields.Char(string='Asset Description', required=True)
    capacity = fields.Char(string='Capacity / Type')
    quantity = fields.Char(help='A count, or LS for lump sum.')
    ppm_frequency = fields.Selection(PPM_FREQUENCY, string='PPM Frequency')
    responsibility = fields.Selection(
        [('in_house', 'In House'), ('vendor', 'External Vendor'),
         ('specialist', 'External Specialized Vendor'), ('client', 'Client')],
        string='Responsibility')
    notes = fields.Char()

    def _esg_copy_values(self):
        return [{f: (r[f] if not isinstance(r[f], models.BaseModel) else r[f].id)
                 for f in ('sequence', 'category', 'asset', 'capacity', 'quantity',
                           'ppm_frequency', 'responsibility', 'notes')} for r in self]


class CrmLeadFmScope(models.Model):
    _inherit = 'crm.lead'

    esg_fm_scope_line_ids = fields.One2many('esg.fm.scope.line', 'lead_id', string='Scope of Works')
    esg_site_description = fields.Text(
        string='Site Plan & Facilities',
        help='Describes the site for a facility management proposal.')


class SaleOrderOfferFormat(models.Model):
    _inherit = 'sale.order'

    esg_offer_template = fields.Selection(
        OFFER_FORMATS, string='Offer Format', compute='_compute_esg_offer_template',
        help='Taken from the Service Line, or from the company when the line names none.')
    esg_fm_scope_line_ids = fields.One2many('esg.fm.scope.line', 'order_id', string='Scope of Works')
    esg_site_description = fields.Text(string='Site Plan & Facilities')
    esg_amount_in_words = fields.Char(compute='_compute_esg_amount_in_words')

    @api.depends('company_id.esg_portal_offer_template', 'esg_service_line.esg_offer_template')
    def _compute_esg_offer_template(self):
        for order in self:
            company_format = order.company_id.esg_portal_offer_template or 'standard'
            # Catering keeps its own engine, whatever the line says.
            if company_format == 'catering':
                order.esg_offer_template = 'catering'
            else:
                order.esg_offer_template = order.esg_service_line.esg_offer_template or company_format

    @api.depends('amount_untaxed', 'currency_id')
    def _compute_esg_amount_in_words(self):
        for order in self:
            order.esg_amount_in_words = order.currency_id.amount_to_text(order.amount_untaxed) \
                if order.currency_id else ''

    @api.model_create_multi
    def create(self, vals_list):
        orders = super().create(vals_list)
        for order in orders:
            lead = order.opportunity_id
            if not lead:
                continue
            values = {}
            if lead.esg_site_description and not order.esg_site_description:
                values['esg_site_description'] = lead.esg_site_description
            if lead.esg_fm_scope_line_ids and not order.esg_fm_scope_line_ids:
                values['esg_fm_scope_line_ids'] = [
                    Command.create(v) for v in lead.esg_fm_scope_line_ids._esg_copy_values()]
            if values:
                order.write(values)
        return orders
