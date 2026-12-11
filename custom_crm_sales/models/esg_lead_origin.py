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

    # What the salesperson is asked to note for a lead from this source.
    # All optional on the lead; the source only decides which boxes appear.
    ask_reference = fields.Boolean('Reference No. & Due Date', help='Tender, RFQ or portal reference and its submission date.')
    ask_campaign = fields.Boolean('Campaign / Form / Ad', help='Which campaign, ad or web form brought the lead.')
    ask_visit = fields.Boolean('Visit Details', help='Date and place of the visit, call or site observation.')
    ask_referrer = fields.Boolean('Referred By')
    ask_existing = fields.Boolean('Existing Relationship', help='Previous order or contract, current agent / supplier and reason for change.')
    ask_principal = fields.Boolean('Principal Type', help='Shipowner, ship manager, operator, charterer ...')
    ask_port = fields.Boolean('Port')
    ask_group_company = fields.Boolean('Requesting Group Company')
    ask_renewal = fields.Boolean('Contract Expiry')
    capture_hint = fields.Char('Guidance', translate=True, help='Short note shown on the lead to tell the salesperson what to capture.')


class EsgPort(models.Model):
    _name = 'esg.port'
    _description = 'Port'
    _order = 'sequence, name'

    name = fields.Char(required=True)
    code = fields.Char('UN/LOCODE', size=5)
    country_id = fields.Many2one('res.country', default=lambda self: self.env.ref('base.ae', raise_if_not_found=False))
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)

    _code_uniq = models.Constraint('unique(code)', 'This UN/LOCODE is already used by another port.')

    @api.depends('name', 'code')
    def _compute_display_name(self):
        for port in self:
            port.display_name = f"{port.name} ({port.code})" if port.code else port.name


PRINCIPAL_TYPES = [
    ('shipowner', 'Shipowner'), ('ship_manager', 'Ship Manager'), ('operator', 'Operator'),
    ('charterer', 'Charterer'), ('trader', 'Trader / Commodity'), ('offshore', 'Offshore'),
    ('cruise', 'Cruise'), ('government', 'Government / Naval'), ('other', 'Other'),
]
CHANGE_REASONS = [
    ('service', 'Service issues'), ('pricing', 'Pricing'), ('new', 'New relationship'),
    ('network', 'Network coverage'), ('other', 'Other'),
]


class CrmLeadOrigin(models.Model):
    _inherit = 'crm.lead'

    esg_lead_origin_id = fields.Many2one(
        'esg.lead.origin', string='Lead Source', tracking=True, index=True,
        domain="[('company_ids', 'in', company_id)]",
        help='Where the lead came from, as on the process chart.')
    esg_lead_channel = fields.Selection(related='esg_lead_origin_id.channel', store=True, string='Intake Route')

    # Which detail boxes the chosen source asks for (display only).
    esg_src_ask_reference = fields.Boolean(related='esg_lead_origin_id.ask_reference')
    esg_src_ask_campaign = fields.Boolean(related='esg_lead_origin_id.ask_campaign')
    esg_src_ask_visit = fields.Boolean(related='esg_lead_origin_id.ask_visit')
    esg_src_ask_referrer = fields.Boolean(related='esg_lead_origin_id.ask_referrer')
    esg_src_ask_existing = fields.Boolean(related='esg_lead_origin_id.ask_existing')
    esg_src_ask_principal = fields.Boolean(related='esg_lead_origin_id.ask_principal')
    esg_src_ask_port = fields.Boolean(related='esg_lead_origin_id.ask_port')
    esg_src_ask_group_company = fields.Boolean(related='esg_lead_origin_id.ask_group_company')
    esg_src_ask_renewal = fields.Boolean(related='esg_lead_origin_id.ask_renewal')
    esg_src_hint = fields.Char(related='esg_lead_origin_id.capture_hint')

    # Source details, all optional.
    esg_src_reference = fields.Char('Reference No.', tracking=True, help='Tender, RFQ or portal reference.')
    esg_src_due_date = fields.Date('Submission / Due Date', tracking=True)
    esg_src_campaign = fields.Char('Campaign / Form / Ad')
    esg_src_visit_date = fields.Date('Visit / Call Date')
    esg_src_location = fields.Char('Place Visited / Observed')
    esg_src_referrer_id = fields.Many2one('res.partner', 'Referred By')
    esg_src_prev_order_id = fields.Many2one('sale.order', 'Previous Order / Contract')
    esg_src_current_agent = fields.Char('Current Agent / Supplier')
    esg_src_change_reason = fields.Selection(CHANGE_REASONS, 'Reason for Change')
    esg_src_principal_type = fields.Selection(PRINCIPAL_TYPES, 'Principal Type', tracking=True)
    esg_src_port_id = fields.Many2one('esg.port', 'Port', tracking=True)
    esg_src_group_company_id = fields.Many2one('res.company', 'Requesting Group Company')
    esg_src_contract_expiry = fields.Date('Contract Expiry')
    esg_src_note = fields.Char('Source Notes')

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
