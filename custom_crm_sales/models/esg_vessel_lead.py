# -*- coding: utf-8 -*-
"""Vessel details on the lead for vessel-based services.

Each Service Line says which job anchor its work hangs under (vessel,
building, general ...). When the line is vessel-based (agency, husbandry,
stevedoring, turnkey cargo handling), the lead captures the vessel, port of
call, ETA/ETD and operation instead of the site / shift / accommodation boxes
used for manpower. The quotation then starts with the vessel and port call
already filled in for job linkage.
"""
from odoo import api, fields, models
from .job_linkage import ANCHORS

OPERATIONS = [
    ('discharge', 'Discharge'), ('loading', 'Loading'), ('both', 'Discharge & Loading'),
    ('bunkering', 'Bunkering'), ('crew_change', 'Crew Change'), ('repairs', 'Repairs / Dry-dock'),
    ('opl', 'OPL / Transit Call'), ('other', 'Other'),
]
VESSEL_TYPES = [
    ('tanker', 'Tanker'), ('bulk', 'Bulk Carrier'), ('container', 'Container'),
    ('general', 'General Cargo'), ('offshore', 'Offshore'), ('cruise', 'Cruise'),
    ('roro', 'Ro-Ro'), ('other', 'Other'),
]


class EsgVesselType(models.Model):
    _name = 'esg.vessel.type'
    _description = 'Vessel Type'
    _order = 'sequence, name'
    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)


class EsgPortOperation(models.Model):
    _name = 'esg.port.operation'
    _description = 'Port Call Operation'
    _order = 'sequence, name'
    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)


# Vessel / port call details a service type can ask for on the lead.
VESSEL_DETAILS = [
    ('vessel_type', 'Vessel Type'), ('port', 'Port of Call'), ('voyage', 'Voyage / Port Call No.'),
    ('eta', 'ETA / ETD'), ('operation', 'Operation'), ('berth', 'Berth / Anchorage'),
    ('cargo', 'Cargo'), ('tonnage', 'Cargo Quantity (MT)'), ('crew', 'Crew On / Off'),
    ('cash', 'Cash to Master'), ('delivery', 'Delivery Date & Point'), ('calls', 'Expected Calls / Year'),
]
DEFAULT_DETAILS = ('vessel_type', 'port', 'voyage', 'eta', 'operation', 'cargo', 'calls')


class EsgServiceTypeVessel(models.Model):
    _inherit = 'esg.crm.service.type'

    esg_line_anchor_kind = fields.Selection(related='service_line.esg_job_anchor_kind', string='Line Job Anchor')
    esg_vessel_detail_ids = fields.Many2many(
        'esg.vessel.detail', 'esg_service_type_vessel_detail_rel', 'type_id', 'detail_id',
        string='Vessel Details on the Lead',
        help='Which vessel / port call boxes a lead for this service shows. Leave empty for the standard set.')


class EsgVesselDetail(models.Model):
    _name = 'esg.vessel.detail'
    _description = 'Vessel Detail Captured on Leads'
    _order = 'sequence, id'
    name = fields.Char(required=True, translate=True)
    code = fields.Selection(VESSEL_DETAILS, required=True)
    sequence = fields.Integer(default=10)
    _code_uniq = models.Constraint('unique(code)', 'Each vessel detail exists once.')


class EsgServiceLineAnchor(models.Model):
    _inherit = 'esg.crm.service.line'

    esg_job_anchor_kind = fields.Selection(
        ANCHORS + [('per_job', 'Per job (vessel, building or general)')], string='Job Anchor',
        help='What jobs of this service hang under. Vessel-based lines capture vessel and port call on the lead. '
             '"Per job" lets the salesperson say on each lead whether the job is for a vessel, a building or general.')


class CrmLeadVessel(models.Model):
    _inherit = 'crm.lead'

    esg_line_anchor_kind = fields.Selection(related='esg_service_line.esg_job_anchor_kind', string='Service Anchor')
    # Superseded by the two tick boxes below; kept because tracked history refers to it.
    esg_job_for = fields.Selection(
        [('vessel', 'Vessel'), ('building', 'Building / Site'), ('general', 'General')],
        string='Job Is For (old)')
    esg_job_for_vessel = fields.Boolean('For a Vessel', tracking=True,
        help='The work is for a vessel (ship supplies, crew, port call ...).')
    esg_job_for_building = fields.Boolean('For a Building / Site', tracking=True,
        help='The work is for a building, camp, factory or site. Tick both when it covers both.')
    esg_anchor_kind = fields.Selection(
        ANCHORS + [('per_job', 'Per job')], compute='_compute_esg_anchor_kind', string='Job Anchor')
    esg_show_vessel = fields.Boolean(compute='_compute_esg_anchor_kind')
    esg_show_site = fields.Boolean(compute='_compute_esg_anchor_kind')

    @api.depends('esg_line_anchor_kind', 'esg_job_for_vessel', 'esg_job_for_building', 'esg_vessel_id')
    def _compute_esg_anchor_kind(self):
        for lead in self:
            kind = lead.esg_line_anchor_kind
            if kind == 'per_job':
                # A vessel already captured (on the lead, or before the service
                # changed) means the job is for that vessel, ticked or not.
                for_vessel = lead.esg_job_for_vessel or bool(lead.esg_vessel_id)
                lead.esg_anchor_kind = ('vessel' if for_vessel
                                        else 'building' if lead.esg_job_for_building else 'general')
                lead.esg_show_vessel = for_vessel
                lead.esg_show_site = lead.esg_job_for_building or not for_vessel
            else:
                lead.esg_anchor_kind = kind
                lead.esg_show_vessel = kind == 'vessel'
                lead.esg_show_site = kind != 'vessel'
    esg_vessel_id = fields.Many2one(
        'esg.job.anchor', string='Vessel', tracking=True,
        domain="[('kind', '=', 'vessel'), ('company_id', '=', company_id)]")
    esg_vessel_type = fields.Selection(VESSEL_TYPES, string='Vessel Type (old)')
    esg_vessel_type_id = fields.Many2one('esg.vessel.type', string='Vessel Type')
    esg_port_call_id = fields.Many2one('esg.port', string='Port of Call', tracking=True)
    esg_voyage = fields.Char('Voyage / Port Call No.')
    esg_eta = fields.Datetime('ETA', tracking=True)
    esg_etd = fields.Datetime('ETD')
    esg_operation = fields.Selection(OPERATIONS, string='Operation (old)')
    esg_operation_id = fields.Many2one('esg.port.operation', string='Operation')
    esg_berth = fields.Char('Berth / Anchorage')
    esg_cargo_tonnage = fields.Float('Cargo Quantity (MT)', digits=(16, 2))
    esg_crew_on = fields.Integer('Crew On')
    esg_crew_off = fields.Integer('Crew Off')
    esg_cash_to_master = fields.Float('Cash to Master (USD)', digits=(16, 2))
    esg_delivery_date = fields.Date('Delivery Date')
    esg_delivery_point = fields.Char('Delivery Point')
    esg_vf_codes = fields.Char(compute='_compute_esg_vf_codes',
                               help='Vessel details the service type asks for, comma separated.')
    esg_cargo = fields.Char('Cargo / Quantity')
    esg_calls_per_year = fields.Integer('Expected Calls / Year', aggregator='sum')

    @api.depends('esg_service_type_id', 'esg_service_type_id.esg_vessel_detail_ids')
    def _compute_esg_vf_codes(self):
        for lead in self:
            codes = lead.esg_service_type_id.esg_vessel_detail_ids.mapped('code') or list(DEFAULT_DETAILS)
            lead.esg_vf_codes = ',' + ','.join(codes) + ','

    @api.onchange('esg_vessel_id')
    def _onchange_esg_vessel_ticks(self):
        if self.esg_vessel_id:
            self.esg_job_for_vessel = True

    @api.onchange('esg_src_port_id')
    def _onchange_esg_src_port_call(self):
        if self.esg_src_port_id and not self.esg_port_call_id:
            self.esg_port_call_id = self.esg_src_port_id

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('esg_src_port_id') and not vals.get('esg_port_call_id'):
                vals['esg_port_call_id'] = vals['esg_src_port_id']
            if vals.get('esg_vessel_id'):
                vals.setdefault('esg_job_for_vessel', True)
        return super().create(vals_list)

    def write(self, vals):
        if vals.get('esg_vessel_id') and 'esg_job_for_vessel' not in vals:
            vals = dict(vals, esg_job_for_vessel=True)
        return super().write(vals)


class SaleOrderVessel(models.Model):
    _inherit = 'sale.order'

    @api.model_create_multi
    def create(self, vals_list):
        Lead = self.env['crm.lead']
        for vals in vals_list:
            lead = Lead.browse(vals.get('opportunity_id') or [])
            for key, value in (lead._esg_pda_facts().items() if lead else ()):
                if value and not vals.get(key):
                    vals[key] = value
            if not lead or not lead.esg_vessel_id or vals.get('esg_job_anchor_id'):
                continue
            company = vals.get('company_id') or lead.company_id.id
            if lead.esg_vessel_id.company_id.id != company:
                continue
            port = lead.esg_port_call_id.name or ''
            voyage = lead.esg_voyage or ' '.join(filter(None, [port, lead.esg_eta and fields.Date.to_string(lead.esg_eta)]))
            # The quotation form posts every field it holds, empty ones as
            # False, so setdefault() never fired from the UI: the order got the
            # vessel but no anchor kind and no voyage, and the Job Anchor tab
            # then showed nothing. Fill whatever arrives empty.
            if not vals.get('esg_job_anchor_kind'):
                vals['esg_job_anchor_kind'] = 'vessel'
            vals['esg_job_anchor_id'] = lead.esg_vessel_id.id
            if not vals.get('esg_job_voyage'):
                vals['esg_job_voyage'] = voyage or False
            if not vals.get('esg_shipping_vessel_name'):
                vals['esg_shipping_vessel_name'] = lead.esg_vessel_id.name
        return super().create(vals_list)


class CrmLeadPdaFacts(models.Model):
    _inherit = 'crm.lead'

    def _esg_pda_facts(self):
        """Vessel and port-call facts the PDA prints, from the enquiry."""
        self.ensure_one()
        port = self.esg_port_call_id
        operation = ', '.join(filter(None, [
            self.esg_operation_id.name, self.esg_cargo,
            self.esg_cargo_tonnage and '%s MT' % ('{:,.0f}'.format(self.esg_cargo_tonnage))]))
        duration = False
        if self.esg_eta and self.esg_etd and self.esg_etd > self.esg_eta:
            hours = (self.esg_etd - self.esg_eta).total_seconds() / 3600
            duration = '%s days (%s hours)' % (round(hours / 24, 1), int(round(hours)))
        return {
            'esg_shipping_vessel_name': self.esg_vessel_id.name,
            'esg_shipping_port': port and ', '.join(filter(None, [port.name, port.country_id.name])),
            'esg_shipping_operation': operation or False,
            'esg_shipping_duration': duration,
            'esg_shipping_arrival_date': self.esg_eta and self.esg_eta.date(),
            'esg_shipping_departure_date': self.esg_etd and self.esg_etd.date(),
            'esg_shipping_attention': self.partner_id.name if self.partner_id.parent_id else False,
        }
