from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError

# Technical family codes the legacy pre-quote/quotation workflow still routes on. A Service
# Line's own `code` (esg.crm.service.line) only matters when it equals one of these.
FAMILY_CODES = ('manpower', 'facility_management', 'camp_services', 'general_services')
LEGACY = [('manpower', 'Manpower Services'), ('hr_outsourcing', 'HR Outsourcing'),
          ('payroll', 'Payroll Management'), ('recruitment', 'Recruitment'),
          ('interim', 'Interim Management'), ('other', 'Other Services'),
          ('facility_management', 'Facility Management'), ('camp_services', 'Other / Camp Services'),
          ('general_services', 'General Services')]
# Legacy workflow codes that are actually manpower specialisms map to the 'manpower' family;
# facility_management/camp_services/general_services are already family codes themselves.
_MANPOWER_WORKFLOW_CODES = {'manpower', 'hr_outsourcing', 'payroll', 'recruitment', 'interim', 'other'}


def family_code_for(workflow_code):
    """The technical family code (see FAMILY_CODES) a legacy workflow code belongs to."""
    return workflow_code if workflow_code in FAMILY_CODES else 'manpower'


def line_for(env, workflow_code):
    """The esg.crm.service.line record a legacy workflow code belongs to (may be empty if the
    four seed lines were renamed/removed)."""
    return env['esg.crm.service.line']._esg_get_by_code(family_code_for(workflow_code))


class ServiceType(models.Model):
    _name = 'esg.crm.service.type'
    _description = 'CRM Service Type'
    _order = 'service_line, sequence, name, id'
    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    service_line = fields.Many2one(
        'esg.crm.service.line', required=True, index=True, string='Service Line', ondelete='restrict',
        help='The business service family. Only types in this line appear on the opportunity.',
    )
    workflow_code = fields.Selection(LEGACY, required=True, string='Existing Workflow',
        help='Retains the existing pre-quote activity plan and quotation service code. For a '
             'brand-new Service Line with no dedicated workflow yet, pick the closest match '
             '(e.g. "Other Services") until a developer configures one.')
    description = fields.Text(help='Explain when the salesperson should select this service type.')
    margin_min_percent = fields.Float(
        string='Minimum Margin %', digits=(16, 2),
        help='BOQ lines for this Service Type below this margin are flagged "Below Minimum". '
             'Leave at 0 to disable the check.',
    )
    margin_target_percent = fields.Float(string='Target Margin %', digits=(16, 2))
    margin_max_percent = fields.Float(
        string='Maximum Margin %', digits=(16, 2),
        help='Informational ceiling; BOQ lines priced above this may warrant a competitiveness check.',
    )
    esg_end_document_type = fields.Selection(
        [('service_order', 'Service Order'), ('sales_order', 'Sales Order Only'),
         ('pda', 'PDA Confirmation'), ('amc_contract', 'AMC Contract'), ('job_card', 'Job Card'),
         ('project_boq', 'Project & BOQ')],
        string='End Document', default='service_order', required=True,
        help='What a confirmed order for this Service Type is expected to end in. '
             '"Sales Order Only" skips the Job Anchor & Linkage step entirely (e.g. Stevedoring, '
             'Ship Spares); "Project & BOQ" is the Engineering route, billed by payment '
             'application and payment certificate; the others are informational labels for '
             'Operations today.',
    )
    # --- Per service line rules agreed in the process-flow review -----------
    esg_intercompany_direct = fields.Boolean(
        string='Intercompany goes direct to order',
        help='In-house and group-company work in this service line skips the quotation '
             'and is raised directly as a Service Order (Manpower, Machinery Hiring, '
             'Transportation, Camp Services and Engineering projects).',
    )
    esg_renewal_required = fields.Boolean(
        string='Renews annually',
        help='Contracts in this service line are renewed with a rate revision '
             '(FM, Elevator AMC, Storage & warehousing, Industrial Catering, 3PL).',
    )
    esg_renewal_notice_days = fields.Integer(
        string='Renewal notice (days)', default=60,
        help='How many days before the contract end date the renewal opportunity is '
             'raised. The agreed FM rule is 60 days.',
    )
    esg_advance_required = fields.Boolean(
        string='Advance payment required',
        help='Operations are not released until the advance is received '
             '(PDA for Agency and Husbandry, booking advance for Event Catering, '
             'advance on confirmation for Scrap Sale).',
    )
    esg_advance_percent = fields.Float(
        string='Advance %', digits=(5, 2),
        help='Percentage of the order value to collect in advance. 100 means the '
             'full disbursement, as for a PDA.',
    )
    esg_value_basis = fields.Selection(
        [('recurring', 'Recurring - the quotation prices one month'),
         ('one_off', 'One-off - the quotation prices the whole job')],
        string='Approval Value Basis', default='one_off', required=True,
        help='What the quotation for this Service Type represents, which decides the '
             'value the Gate 2 bands compare. A recurring manpower or FM contract '
             'prices ONE MONTH, so its band is read from the annual contract value '
             '(month x 12); a one-off job is compared on its own order value. '
             'Getting this wrong routes a year-long contract to a band twelve times '
             'too low.',
    )
    esg_confirmation_documents = fields.Text(
        string='Expected Confirmation Documents',
        help='The documents that constitute customer acceptance for this service line, '
             'one per line (e.g. "PDA confirmation", "Client PO / LOA"). Shown to the '
             'salesperson at the Job Anchor & Linkage step.',
    )

    @api.constrains('esg_advance_required', 'esg_advance_percent')
    def _check_advance_percent(self):
        for record in self:
            if record.esg_advance_required and not 0 < record.esg_advance_percent <= 100:
                raise ValidationError(_(
                    'Set an advance percentage between 0 and 100 for %(name)s.',
                    name=record.display_name))

    @api.constrains('esg_renewal_required', 'esg_renewal_notice_days')
    def _check_renewal_notice(self):
        for record in self:
            if record.esg_renewal_required and not 0 < record.esg_renewal_notice_days <= 365:
                raise ValidationError(_(
                    'Renewal notice days must be between 1 and 365 for %(name)s.',
                    name=record.display_name))
    _unique_name = models.Constraint('UNIQUE(service_line, name)', 'Use a unique service type name within each service line.')

    @api.constrains('margin_min_percent', 'margin_target_percent', 'margin_max_percent')
    def _check_margin_bands(self):
        for record in self:
            values = (record.margin_min_percent, record.margin_target_percent, record.margin_max_percent)
            if any(v < 0 or v > 100 for v in values):
                raise ValidationError(_('Margin percentages must be between 0 and 100.'))
            if record.margin_max_percent and record.margin_min_percent > record.margin_max_percent:
                raise ValidationError(_('Minimum Margin % cannot be greater than Maximum Margin %.'))

    @api.onchange('service_line')
    def _onchange_line(self):
        if self.service_line.code in dict(LEGACY):
            self.workflow_code = self.service_line.code

    @api.constrains('service_line', 'workflow_code')
    def _check_workflow(self):
        for record in self:
            if record.service_line.code in FAMILY_CODES and line_for(self.env, record.workflow_code) != record.service_line:
                raise ValidationError(_('The existing workflow must belong to the selected service line.'))

    def write(self, values):
        if {'service_line', 'workflow_code'} & values.keys():
            for record in self:
                changed = (
                    ('service_line' in values and values['service_line'] != record.service_line.id)
                    or ('workflow_code' in values and values['workflow_code'] != record.workflow_code)
                )
                if changed and (self.env['crm.lead'].sudo().with_context(active_test=False).search_count([('esg_service_type_id', '=', record.id)], limit=1)
                    or self.env['sale.order'].sudo().search_count([('esg_service_type_id', '=', record.id)], limit=1)
                    or self.env['esg.crm.service.requirement'].sudo().search_count([('service_type_id', '=', record.id)], limit=1)):
                    raise UserError(_('This service type is already used. Archive it and create a new type to change its service line or workflow.'))
        return super().write(values)

class LeadService(models.Model):
    _inherit = 'crm.lead'
    esg_service_line = fields.Many2one(
        'esg.crm.service.line', string='Service Line', tracking=True, ondelete='restrict',
        domain="[('company_ids', 'in', [company_id])]",
        help='Choose the business family first, then choose a service type from its master data. '
             'Only Service Lines allocated to this record\'s company are offered. A Service Line '
             'with no company is offered to nobody, so that a line emptied by a deleted company '
             'cannot silently reopen to the whole group.',
    )
    esg_service_line_code = fields.Char(related='esg_service_line.code', store=True, string='Service Line Code')
    esg_service_type_id = fields.Many2one('esg.crm.service.type', string='Service Type', ondelete='restrict', tracking=True,
        domain="[('service_line.company_ids', 'in', [company_id]), ('service_line', '=?', esg_service_line)]",
        help='The specific offering within the service line. Sales managers maintain these options in CRM Configuration > Service Types.')

    @api.model
    def _esg_company_for_values(self, values, current=None):
        """The company a record's service allocation has to be valid for."""
        company_id = (values.get('company_id')
                      or (current.company_id.id if current else False)
                      or self.env.company.id)
        return self.env['res.company'].browse(company_id)

    @api.model
    def default_get(self, field_names):
        values = super().default_get(field_names)
        if {'esg_service_line', 'esg_service_type_id'} & set(field_names):
            code = values.get('service_type') or super().default_get(['service_type']).get('service_type') or 'manpower'
            line = self.env['esg.crm.service.line'].browse(
                values.get('esg_service_line') or line_for(self.env, code).id).exists()
            # Never preset a service the company does not sell. The legacy default
            # workflow is 'manpower', which only ES Global Manpower offers, so every
            # other company's new lead opened pre-filled with Manpower Services and
            # was invalid from the first keystroke. Leave the choice empty instead.
            # An unallocated line is still presettable, matching _check_service_catalog:
            # only an allocation that exists and excludes this company rules it out.
            if (line and line.company_ids
                    and self._esg_company_for_values(values) not in line.company_ids):
                line = self.env['esg.crm.service.line']
            if 'esg_service_line' in field_names and line:
                values.setdefault('esg_service_line', line.id)
            if 'esg_service_type_id' in field_names and line and 'default_esg_service_type_id' not in self.env.context:
                item = self.env.ref('custom_crm_sales.service_type_' + code, raise_if_not_found=False)
                values.setdefault('esg_service_type_id', item.id if item and item.active and item.service_line == line else False)
        return values

    @api.model
    def _esg_catalog_values(self, values, current=None):
        values = dict(values)
        if not ({'service_type', 'esg_service_line', 'esg_service_type_id'} & values.keys()) and current:
            return values
        selected = values.get('esg_service_type_id')
        if selected:
            item = self.env['esg.crm.service.type'].browse(selected).exists()
            if not item or not item.active and (not current or item != current.esg_service_type_id):
                raise ValidationError(_('Select an active Service Type.'))
            if values.get('esg_service_line') and values['esg_service_line'] != item.service_line.id:
                raise ValidationError(_('Service Type must belong to the selected Service Line.'))
            values.update(esg_service_line=item.service_line.id, service_type=item.workflow_code)
        elif 'esg_service_line' in values:
            line_id = values['esg_service_line']
            if not line_id:
                # A lead is allowed to have no service yet -- it is often logged
                # from a phone call before anyone knows what the client wants.
                # The service is mandatory on the Enquiry page after conversion,
                # which is where pricing and the end document depend on it.
                # Refusing an empty one here made the lead unsaveable, since the
                # form now sends the field empty by design.
                record_type = values.get('type') or (current.type if current else 'lead')
                if record_type == 'opportunity':
                    raise ValidationError(_('Select a Service Line.'))
                return values
            if 'service_type' in values and line_for(self.env, values['service_type']).id != line_id:
                raise ValidationError(_('The service workflow does not belong to this Service Line.'))
            if not current or current.esg_service_line.id != line_id:
                values.setdefault('esg_service_type_id', False)
                line = self.env['esg.crm.service.line'].browse(line_id)
                if line.code in dict(LEGACY):
                    values.setdefault('service_type', line.code)
        else:
            code = values.get('service_type') or (current.service_type if current else False) or self.default_get(['service_type']).get('service_type') or 'manpower'
            line = line_for(self.env, code)
            # Same rule as default_get: derive the legacy family unless the company
            # is excluded from it, so a create() that names no service cannot
            # re-inject Manpower behind the user's back after default_get
            # deliberately left the choice empty.
            if line and (not line.company_ids
                         or self._esg_company_for_values(values, current) in line.company_ids):
                values['esg_service_line'] = line.id
                if current and current.esg_service_type_id and current.esg_service_type_id.workflow_code == code:
                    values.setdefault('esg_service_type_id', current.esg_service_type_id.id)
                else:
                    item = self.env.ref('custom_crm_sales.service_type_' + code, raise_if_not_found=False)
                    values.setdefault('esg_service_type_id', item.id if item and item.active else False)
        return values

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([self._esg_catalog_values(v) for v in vals_list])

    def write(self, values):
        if {'service_type', 'esg_service_line', 'esg_service_type_id'} & values.keys():
            for lead in self:
                super(LeadService, lead).write(self._esg_catalog_values(values, lead))
            return True
        return super().write(values)

    @api.model
    def _esg_legacy_workflow_for(self, line):
        """The legacy ``service_type`` value a Service Line maps to.

        Only the four seed families carry a ``code``; every line added since
        (Sea Export, Turnkey, Stevedoring...) has none. Blanking ``service_type``
        for those made the catalogue contradict itself -- the create-time check
        requires ``service_type`` to equal the chosen Service Type's
        ``workflow_code``, which for a non-seed service is 'other', never False.
        """
        if line.code and line.code in dict(LEGACY):
            return line.code
        service_type = self.env['esg.crm.service.type'].search(
            [('service_line', '=', line.id)], limit=1)
        return service_type.workflow_code or 'other'

    @api.onchange('esg_service_line')
    def _onchange_esg_service_line(self):
        if self.esg_service_type_id.service_line != self.esg_service_line:
            self.esg_service_type_id = False
        if self.esg_service_line and line_for(self.env, self.service_type) != self.esg_service_line:
            self.service_type = self._esg_legacy_workflow_for(self.esg_service_line)
        self.esg_prequote_plan_id = False

    @api.onchange('esg_service_type_id')
    def _onchange_esg_service_type(self):
        if self.esg_service_type_id:
            self.esg_service_line = self.esg_service_type_id.service_line
            self.service_type = self.esg_service_type_id.workflow_code
            self.esg_prequote_plan_id = False

    @api.constrains('esg_service_line', 'esg_service_type_id', 'service_type', 'company_id')
    def _check_service_catalog(self):
        for lead in self:
            item = lead.esg_service_type_id
            if item and (item.service_line != lead.esg_service_line or item.workflow_code != lead.service_type):
                raise ValidationError(_('Service Type, Service Line and existing workflow must match.'))
            # Only an allocation that exists and excludes this company is a conflict.
            # An unallocated line is left alone here: the seed lines ship with no
            # allocation, so rejecting them would refuse records the configuration
            # has not reached yet. Keeping unallocated lines out of the pickers is
            # the domains' job (the field domains and the lead/enquiry views), which
            # is where "not visible to every company" has to hold.
            line = lead.esg_service_line
            if line and line.company_ids and lead.company_id and lead.company_id not in line.company_ids:
                raise ValidationError(_(
                    'The service "%(line)s" is not allocated to %(company)s, so it cannot '
                    'be requested on this record. Allocate the Service Line to the company '
                    'under CRM / Configuration, or choose a service %(company)s provides.',
                    line=line.name, company=lead.company_id.name,
                ))

    def _esg_assert_service_selected(self):
        for lead in self.filtered(lambda l: l.type == 'opportunity'):
            if not lead.esg_service_line or not lead.esg_service_type_id:
                raise UserError(_('Choose a Service Line and Service Type in Enquiry before starting checks or creating a quotation.'))

class SaleService(models.Model):
    _inherit = 'sale.order'
    esg_service_line = fields.Many2one('esg.crm.service.line', readonly=True, string='Enquiry Service Line')
    esg_service_line_code = fields.Char(related='esg_service_line.code', store=True, string='Enquiry Service Line Code')
    esg_service_type_id = fields.Many2one('esg.crm.service.type', readonly=True, ondelete='restrict', string='Enquiry Service Type')
