# -*- coding: utf-8 -*-
"""Where a lead comes from, as the business describes it.

The client's process chart names three intake routes: an opportunity raised
directly (tender, RFQ, renewal, referral, intercompany, existing client ...),
a digital lead (website form, ads, LinkedIn, tender portal, WhatsApp), and the
salesman's daily report (client visits, calls, site observations). The list is
a master so each company can add its own sources without a code change. Each
source maps to the Enquiry Type the rest of the flow already relies on
(renewal and intercompany rules, tender register).
"""
from odoo import api, fields, models

ENQUIRY_TYPES = [
    ('new_enquiry', 'New enquiry'),
    ('tender_rfp', 'Tender / RFP'),
    ('referral', 'Referral'),
    ('existing_new_site', 'Existing client – new building or factory'),
    ('existing_adhoc', 'Existing client – ad-hoc request'),
    ('intercompany', 'Intercompany / in-house (group camps and offices)'),
    ('renewal', 'Renewal (FM, 60 days before expiry)'),
]


class EsgLeadOrigin(models.Model):
    _name = 'esg.lead.origin'
    _description = 'Lead Source (business)'
    _order = 'channel, sequence, name'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    channel = fields.Selection(
        [('opportunity', 'Opportunity'), ('digital', 'Digital lead'), ('salesman', 'Salesman daily report')],
        required=True, default='opportunity',
        help='The intake route on the process chart.')
    enquiry_type = fields.Selection(
        ENQUIRY_TYPES, string='Enquiry Type', required=True, default='new_enquiry',
        help='Set on the lead when this source is chosen; drives renewal, intercompany and tender handling.')
    company_ids = fields.Many2many(
        'res.company', string='Companies', required=True,
        default=lambda self: self.env.company,
        help='The companies whose leads can use this source. Each company keeps its own list.')
    response_hours = fields.Integer(
        string='Response Time (hours)', aggregator=None,
        help='Expected first response, e.g. 24 for digital leads.')
    active = fields.Boolean(default=True)


class CrmLeadOrigin(models.Model):
    _inherit = 'crm.lead'

    esg_lead_origin_id = fields.Many2one(
        'esg.lead.origin', string='Lead Source', tracking=True, index=True,
        domain="[('company_ids', 'in', company_id)]",
        help='Where the lead came from, as on the process chart.')
    esg_lead_channel = fields.Selection(related='esg_lead_origin_id.channel', store=True, string='Intake Route')

    @api.onchange('esg_lead_origin_id')
    def _onchange_esg_lead_origin_id(self):
        if self.esg_lead_origin_id:
            self.esg_enquiry_type = self.esg_lead_origin_id.enquiry_type

    @api.model_create_multi
    def create(self, vals_list):
        origins = self.env['esg.lead.origin']
        for vals in vals_list:
            if vals.get('esg_lead_origin_id') and not vals.get('esg_enquiry_type'):
                vals['esg_enquiry_type'] = origins.browse(vals['esg_lead_origin_id']).enquiry_type
        return super().create(vals_list)

    def write(self, vals):
        if vals.get('esg_lead_origin_id') and 'esg_enquiry_type' not in vals:
            vals = dict(vals, esg_enquiry_type=self.env['esg.lead.origin'].browse(vals['esg_lead_origin_id']).enquiry_type)
        return super().write(vals)
