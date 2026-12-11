import hashlib
import json
from datetime import timedelta
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError
from .crm_stage_flow import ESG_STAGE_EVENTS

_FLOW = object()
SERVICE_LINES = [('manpower', 'Manpower Services'), ('hr_outsourcing', 'HR Outsourcing'),
    ('payroll', 'Payroll Management'), ('recruitment', 'Recruitment'),
    ('interim', 'Interim Management'), ('other', 'Other Services'),
    ('facility_management', 'Facility Management'), ('camp_services', 'Other / Camp Services'),
    ('general_services', 'General Services')]


class Company(models.Model):
    _inherit = 'res.company'
    esg_prequote_enabled = fields.Boolean(string='Require enquiry and pre-quote checks', default=False,
        help='Automatically launch the service checklist for new opportunities. New opportunity-linked quotations always require completed checks; when disabled, start checks manually.')


class Settings(models.TransientModel):
    _inherit = 'res.config.settings'
    esg_prequote_enabled = fields.Boolean(related='company_id.esg_prequote_enabled', readonly=False)


class Plan(models.Model):
    _inherit = 'mail.activity.plan'
    esg_prequote_service_type = fields.Selection(SERVICE_LINES, string='Pre-quote Service Line',
        help='Set only for a CRM pre-quote plan. Company-specific plans take precedence over shared plans.')
    esg_prequote_service_type_ids = fields.Many2many(
        'esg.crm.service.type', 'esg_prequote_plan_service_type_rel',
        'plan_id', 'service_type_id', string='Pre-quote Service Types',
        help='Restrict this plan to particular service types. A plan named here '
             'is used ahead of the service line plan, which is what lets a '
             'service whose checks are nothing like its family -- cargo handling '
             'under Other Services, say -- have checks of its own. Leave empty '
             'to use the plan for the whole service line above.')
    esg_prequote_sequential = fields.Boolean(
        string='Checks in Order',
        help='A check cannot be completed while a check with a lower sequence is '
             'still open. Checks sharing a sequence can be done in either order.')


class PlanTemplate(models.Model):
    _inherit = 'mail.activity.plan.template'
    esg_prequote_role = fields.Selection([('sales', 'Assigned Salesperson'), ('hr', 'HR / Visa'),
        ('camp', 'Camp / Transport'), ('fm', 'FM Performance')], string='Pre-quote Owner Role', default='sales', required=True)
    esg_prequote_stage_event = fields.Selection(
        ESG_STAGE_EVENTS, string='Moves Deal To',
        help='Completing this check moves the deal to the stage its pipeline tags '
             'for this event. Configured here rather than matched on the check '
             'title, so checks can be renamed or added freely.')


class Lead(models.Model):
    _inherit = 'crm.lead'
    esg_enquiry_type = fields.Selection([
        ('new_enquiry', 'New enquiry'),
        ('tender_rfp', 'Tender / RFP'),
        ('referral', 'Referral'),
        ('existing_new_site', 'Existing client – new building or factory'),
        ('existing_adhoc', 'Existing client – ad-hoc request'),
        ('intercompany', 'Intercompany / in-house (group camps and offices)'),
        ('renewal', 'Renewal (FM, 60 days before expiry)'),
    ], string='Enquiry Type', tracking=True,
        help='Classifies the business enquiry. Use Service Line and Service Required for the requested service itself.')
    esg_team_leader_id = fields.Many2one(
        'res.users', string='Team Leader (unit head)', related='team_id.user_id', readonly=True,
        help='Read-only leader of the selected Sales Team.')
    esg_response_due = fields.Datetime(
        string='Response Due', compute='_compute_esg_response_due', readonly=True,
        help='24 hours after the CRM record was created.')

    service_type = fields.Selection(selection_add=[('facility_management', 'Facility Management'),
        ('camp_services', 'Other / Camp Services'), ('general_services', 'General Services')],
        ondelete={'facility_management': 'set default', 'camp_services': 'set default', 'general_services': 'set default'})
    esg_enquiry_number = fields.Char(string='Enquiry Number', readonly=True, copy=False, index=True)
    esg_enquiry_date = fields.Date(string='Enquiry Date', default=fields.Date.context_today, tracking=True)
    esg_enquiry_history_ids = fields.Many2many(
        'crm.lead', 'crm_lead_esg_enquiry_history_rel', 'lead_id', 'history_id',
        string='Previous Enquiries', compute='_compute_esg_enquiry_history',
        context={'active_test': False},
        help='Other registered opportunities for this customer that you are allowed to read.',
    )
    esg_scope = fields.Text(string='Scope of Work', tracking=True)
    esg_quote_template_id = fields.Many2one('sale.order.template', string='Quotation Template', check_company=True)
    esg_quotation_form = fields.Char(string='Quotation Form', compute='_compute_esg_quotation_form')
    esg_prequote_plan_id = fields.Many2one('mail.activity.plan', string='Pre-quote Activity Plan',
        domain="[('res_model', '=', 'crm.lead'), ('active', '=', True),"
               " '|', ('esg_prequote_service_type_ids', 'in', [esg_service_type_id]),"
               " '&', ('esg_prequote_service_type_ids', '=', False),"
               " ('esg_prequote_service_type', '=', service_type),"
               " '|', ('company_id', '=', False), ('company_id', '=', company_id)]")
    esg_prequote_plan_manual = fields.Boolean(
        string='Plan Chosen Manually', readonly=True, copy=False,
        help='Set when someone picks the plan by hand. The launch records the '
             'plan it used in the same field, so without this flag a relaunch '
             'could never move to a better-matching plan: it would keep '
             'resolving to whatever ran last time.')
    esg_prequote_started = fields.Boolean(readonly=True, copy=False)
    esg_prequote_fingerprint = fields.Char(readonly=True, copy=False)
    esg_prequote_check_ids = fields.One2many('esg.crm.prequote.check', 'lead_id', string='Pre-quote Checks', readonly=True, copy=False)
    esg_prequote_history_ids = fields.One2many('esg.crm.prequote.check', 'lead_id', domain=[('active', '=', False)], context={'active_test': False}, readonly=True, copy=False)
    esg_prequote_status = fields.Selection([('not_started', 'Not Started'), ('pending', 'In Progress'),
        ('changed', 'Requirements Changed'), ('done', 'Complete')], compute='_compute_esg_prequote_status', string='Pre-quote Status')
    esg_prequote_progress = fields.Char(compute='_compute_esg_prequote_status', string='Checks Complete')

    @api.depends('partner_id', 'type')
    @api.depends_context('active_test')
    def _compute_esg_enquiry_history(self):
        history_model = self.env['crm.lead'].with_context(active_test=False)
        for lead in self:
            lead.esg_enquiry_history_ids = history_model.browse()
            if lead.type != 'opportunity' or not lead.partner_id:
                continue
            customer = lead.partner_id.commercial_partner_id
            customer_partner_ids = self.env['res.partner'].search([
                ('id', 'child_of', customer.id),
            ]).ids
            lead.esg_enquiry_history_ids = history_model.search([
                ('id', '!=', lead.id),
                ('type', '=', 'opportunity'),
                ('esg_enquiry_number', '!=', False),
                ('partner_id', 'in', customer_partner_ids),
            ], order='esg_enquiry_date desc, id desc')

    @api.depends('create_date')
    def _compute_esg_response_due(self):
        for lead in self:
            lead.esg_response_due = lead.create_date + timedelta(hours=24) if lead.create_date else False

    @api.depends('service_type')
    def _compute_esg_quotation_form(self):
        for lead in self:
            lead.esg_quotation_form = {
                'manpower': _('Personnel × working days × minimum billed hours / day, or personnel × days'),
                'facility_management': _('FM proposal with scope and SLA schedule'),
                'camp_services': _('Camp / service proposal with accommodation and logistics scope'),
            }.get(lead.service_type, _('Service proposal based on the agreed scope'))

    def _esg_prequote_digest(self, include_catalog=True):
        self.ensure_one()
        values = [self.service_type, self.company_id.id, self.partner_id.id,
            self.esg_prequote_plan_id.id, self.user_id.id, self.esg_scope or '', str(self.expected_start_date),
            self.duration, self.duration_unit, self.working_hours_shift or '', self.working_days_per_month,
            self.accommodation_responsibility, self.transport_responsibility, self.food_responsibility,
            self.pass_requirements or '', self.documents_certifications or '']
        values.append([(r.id, r.product_id.id, r.manpower_category, r.description, r.quantity,
            r.product_uom_id.id, r.hours_per_day, r.minimum_billable_hours, r.billing_basis)
            for r in self.manpower_requirement_ids.sorted('id')])
        if include_catalog:
            values.extend([self.esg_service_line.id, self.esg_service_type_id.id])
        return hashlib.sha256(json.dumps(values, default=str).encode()).hexdigest()

    @api.depends('esg_prequote_started', 'esg_prequote_fingerprint', 'esg_prequote_check_ids.state',
        'esg_prequote_check_ids.active', 'esg_service_line', 'esg_service_type_id', 'service_type', 'company_id', 'partner_id',
        'esg_prequote_plan_id', 'user_id', 'esg_scope', 'expected_start_date', 'duration', 'duration_unit',
        'working_hours_shift', 'working_days_per_month', 'accommodation_responsibility',
        'transport_responsibility', 'food_responsibility', 'pass_requirements', 'documents_certifications',
        'manpower_requirement_ids.product_id', 'manpower_requirement_ids.manpower_category',
        'manpower_requirement_ids.description', 'manpower_requirement_ids.quantity',
        'manpower_requirement_ids.product_uom_id', 'manpower_requirement_ids.hours_per_day',
        'manpower_requirement_ids.minimum_billable_hours', 'manpower_requirement_ids.billing_basis')
    def _compute_esg_prequote_status(self):
        for lead in self:
            checks = lead.esg_prequote_check_ids
            done = len(checks.filtered(lambda c: c.state == 'done'))
            lead.esg_prequote_progress = '%s / %s' % (done, len(checks))
            lead.esg_prequote_status = 'not_started'
            if lead.esg_prequote_started:
                moved = lead.esg_prequote_fingerprint != lead._esg_prequote_digest()
                # A scope change only invalidates results that exist. The plan
                # launches when the lead is converted, before any service line
                # has been entered, so the first requirement line always moves
                # the fingerprint -- which marked a freshly launched checklist
                # obsolete on every single deal and forced a relaunch before
                # anything could be recorded. With nothing completed yet there
                # is nothing to invalidate, so the checklist simply stands
                # against the current scope.
                lead.esg_prequote_status = ('changed' if moved and done
                    else 'done' if checks and done == len(checks) else 'pending')

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get('esg_prequote_flow') is not _FLOW:
            if any({'esg_enquiry_number', 'esg_prequote_started', 'esg_prequote_fingerprint', 'esg_prequote_check_ids'} & v.keys() for v in vals_list) or any(self.env.context.get('default_'+name) for name in ('esg_enquiry_number','esg_prequote_started','esg_prequote_fingerprint','esg_prequote_check_ids')):
                raise UserError(_('Enquiry numbers and check results are managed by the workflow.'))
        leads = super().create(vals_list)
        leads._esg_ensure_enquiry_number()
        for lead in leads.filtered(lambda l: l.type == 'opportunity'
                                   and (l.company_id or self.env.company).esg_prequote_enabled
                                   and l.esg_service_line and l.esg_service_type_id):
            lead.action_esg_start_prequote()
        return leads

    def write(self, values):
        if {'esg_enquiry_number', 'esg_prequote_started', 'esg_prequote_fingerprint', 'esg_prequote_check_ids'} & values.keys() and self.env.context.get('esg_prequote_flow') is not _FLOW:
            raise UserError(_('Enquiry numbers and check results are managed by the workflow.'))
        converted = self.filtered(lambda l: l.type != 'opportunity') if values.get('type') == 'opportunity' else self.browse()
        if 'esg_prequote_plan_id' in values and self.env.context.get('esg_prequote_flow') is not _FLOW:
            values = dict(values, esg_prequote_plan_manual=bool(values['esg_prequote_plan_id']))
        result = super().write(values)
        converted._esg_ensure_enquiry_number()
        # Launching the checks needs a service; a lead does not. Service Required is
        # deliberately optional at lead stage, so a conversion commonly arrives with
        # no service chosen, and launching regardless made the conversion itself die
        # with "Choose a Service Line and Service Type in Enquiry" -- an error about
        # a later step, raised at a step that does not need it.
        #
        # So the launch waits for whichever comes second: the conversion, or the
        # write that finally names the service on the Enquiry page. Either way the
        # checks still start by themselves, and the salesperson never has to know
        # that this is what was waiting.
        candidates = converted
        if {'esg_service_line', 'esg_service_type_id'} & values.keys():
            candidates |= self.filtered(lambda l: l.type == 'opportunity')
        for lead in candidates.filtered(
                lambda l: (l.company_id or self.env.company).esg_prequote_enabled
                and not l.esg_prequote_started
                and l.esg_service_line and l.esg_service_type_id):
            lead.action_esg_start_prequote()
        return result

    def _esg_ensure_enquiry_number(self):
        for lead in self.filtered(lambda record: record.type == 'opportunity').sorted('id'):
            lead.check_access('write')
            self.env.cr.execute('SELECT id FROM crm_lead WHERE id=%s FOR UPDATE',[lead.id])
            lead.invalidate_recordset(['esg_enquiry_number'])
            if not lead.esg_enquiry_number:
                company = lead.company_id or self.env.company
                number=self.env['ir.sequence'].with_company(company).next_by_code('esg.crm.enquiry')
                if not number:raise UserError(_('Configure the CRM Enquiry sequence before registering an opportunity.'))
                number = company._esg_prefix_document_number(number)
                lead.with_context(esg_prequote_flow=_FLOW).write({'esg_enquiry_number':number})
        return True

    def _esg_prequote_plan_covers(self, plan):
        """Whether this plan is a legitimate choice for this lead.

        A plan that names service types is answerable only for those; a plan
        that names none stands for its whole service line, which is how every
        plan behaved before service types were introduced.
        """
        self.ensure_one()
        if plan.esg_prequote_service_type_ids:
            return self.esg_service_type_id in plan.esg_prequote_service_type_ids
        return plan.esg_prequote_service_type == self.service_type

    def _esg_prequote_plan_for(self, company):
        """The plan to launch, most specific first.

        Service type beats service line, and within either, a plan belonging to
        this company beats a shared one. Without this, a service type sitting
        under a legacy workflow code inherits that family's checks -- turnkey
        cargo handling is filed under Other Services, so it was being launched
        with the two generic checks and nothing about the vessel, the berth, the
        cargo or the gangs.
        """
        self.ensure_one()
        Plan = self.env['mail.activity.plan']
        base = [('res_model', '=', 'crm.lead'), ('active', '=', True)]
        if self.esg_service_type_id:
            by_type = [('esg_prequote_service_type_ids', 'in', self.esg_service_type_id.ids)]
            for owner in (company.id, False):
                plan = Plan.search(base + by_type + [('company_id', '=', owner)], limit=1)
                if plan:
                    return plan
        by_line = [('esg_prequote_service_type', '=', self.service_type),
                   ('esg_prequote_service_type_ids', '=', False)]
        for owner in (company.id, False):
            plan = Plan.search(base + by_line + [('company_id', '=', owner)], limit=1)
            if plan:
                return plan
        return Plan.browse()

    def action_esg_start_prequote(self):
        self._esg_ensure_enquiry_number()
        for lead in self:
            lead.check_access('write')
            if lead.type != 'opportunity':
                raise UserError(_('Convert the lead to an opportunity before registering an enquiry or launching pre-quote checks.'))
            lead._esg_assert_service_selected()
            # Serialize launch/relaunch to prevent duplicate checks on concurrent clicks.
            self.env.cr.execute('SELECT id FROM crm_lead WHERE id = %s FOR UPDATE', [lead.id])
            lead.invalidate_recordset()
            if lead.esg_prequote_started and lead.esg_prequote_status != 'changed':
                continue
            company = lead.company_id or self.env.company
            chosen = lead.esg_prequote_plan_id if lead.esg_prequote_plan_manual else False
            plan = chosen or lead._esg_prequote_plan_for(company)
            if not plan or not plan.active or plan.res_model != 'crm.lead' \
                    or plan.company_id and plan.company_id != company \
                    or not lead._esg_prequote_plan_covers(plan):
                raise UserError(_(
                    'No active pre-quote plan covers "%(type)s" for %(company)s. '
                    'Configure one under CRM > Configuration > Activity Plans, '
                    'either against this service type or against its service '
                    'line.',
                    type=lead.esg_service_type_id.display_name or lead.service_type or '',
                    company=company.display_name))
            if not plan.template_ids:
                raise UserError(_('The pre-quote plan needs at least one check.'))
            assignments = []
            for template in plan.template_ids.sorted('sequence'):
                # Checks are no longer routed to a per-role configured reviewer - any internal
                # user can complete any check. The assigned user below only decides who the
                # activity/notification defaults to, not who is allowed to complete it.
                user = template.responsible_id if template.responsible_type == 'other' else lead.user_id
                if not user or not user.active or user.share or company not in user.company_ids or not lead.with_user(user).with_context(allowed_company_ids=[company.id]).has_access('read'):
                    raise UserError(_('Configure an active internal reviewer with company and CRM read access for: %s.', template.summary))
                assignments.append((template, user))
            old = lead.esg_prequote_check_ids
            old.mapped('activity_id').filtered('active').sudo().with_context(esg_prequote_flow=_FLOW).action_archive()
            old.sudo().with_context(esg_prequote_flow=_FLOW).write({'active': False})
            lead.with_context(esg_prequote_flow=_FLOW).write({
                'esg_enquiry_number': lead.esg_enquiry_number or company._esg_prefix_document_number(
                    self.env['ir.sequence'].with_company(company).next_by_code('esg.crm.enquiry')),
                'company_id': company.id,
                'esg_prequote_plan_id': plan.id, 'esg_prequote_started': True,
                'esg_prequote_plan_manual': bool(chosen)})
            for template, user in assignments:
                check = self.env['esg.crm.prequote.check'].sudo().with_context(esg_prequote_flow=_FLOW).create({
                    'lead_id': lead.id, 'name': template.summary or template.activity_type_id.name,
                    'sequence': template.sequence, 'user_id': user.id,
                    'date_deadline': template._get_date_deadline(), 'role': template.esg_prequote_role,
                    'stage_event': template.esg_prequote_stage_event})
                activity = lead.sudo().with_context(mail_activity_quick_update=True, esg_prequote_flow=_FLOW).activity_schedule(
                    activity_type_id=template.activity_type_id.id, user_id=user.id, date_deadline=check.date_deadline,
                    summary=check.name, note=template.note, esg_prequote_check_id=check.id)
                check.with_context(esg_prequote_flow=_FLOW).write({'activity_id': activity.id})
                message = lead.sudo().message_post(body=_('Pre-quote check assigned to %(user)s: %(check)s.', user=user.name, check=check.name),
                    subtype_xmlid='mail.mt_note', notify_skip_followers=True)
                lead.sudo()._notify_thread_by_inbox(message, [{'id': user.partner_id.id, 'uid': user.id, 'notif': 'inbox'}])
            lead.with_context(esg_prequote_flow=_FLOW).write({'esg_prequote_fingerprint': lead._esg_prequote_digest()})
        return True

    def action_esg_open_prequote(self):
        self.ensure_one()
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'name': _('Pre-quote Checks'),
            'res_model': 'esg.crm.prequote.check', 'view_mode': 'list',
            'domain': [('lead_id', '=', self.id)], 'context': {'create': False}}

    def action_esg_restart_prequote(self):
        self.check_access('write')
        self.with_context(esg_prequote_flow=_FLOW).write({'esg_prequote_fingerprint': False})
        return self.action_esg_start_prequote()

    def _esg_assert_prequote_ready(self):
        # All pre-quote checks must be completed before a quotation can be created -
        # launch them (or relaunch, if requirements changed) first.
        if self.filtered(lambda record: record.type != 'opportunity'):
            raise UserError(_('Convert the lead to an opportunity before creating a linked quotation.'))
        self._esg_assert_service_selected()
        for lead in self.filtered(lambda record: record.type == 'opportunity'):
            if lead.esg_prequote_status != 'done':
                raise UserError(_(
                    'Complete all pre-quote checks before creating a quotation. Use '
                    '"Register Enquiry & Start Checks" if they have not been launched yet.'
                ))

    def action_sale_quotations_new(self):
        self._esg_assert_prequote_ready()
        return super().action_sale_quotations_new()

    def action_new_quotation(self):
        self._esg_assert_prequote_ready()
        return super().action_new_quotation()

    def _prepare_opportunity_quotation_context(self):
        context = super()._prepare_opportunity_quotation_context()
        context.update(default_esg_enquiry_number=self.esg_enquiry_number,
            default_esg_enquiry_date=self.esg_enquiry_date, default_esg_scope=self.esg_scope)
        if self.esg_quote_template_id:
            context['default_sale_order_template_id'] = self.esg_quote_template_id.id
        return context


class PrequoteCheck(models.Model):
    _name = 'esg.crm.prequote.check'
    _description = 'CRM Pre-quote Check'
    _order = 'sequence, id'
    name = fields.Char(required=True, readonly=True)
    lead_id = fields.Many2one('crm.lead', required=True, ondelete='cascade', index=True, readonly=True)
    company_id = fields.Many2one(related='lead_id.company_id', store=True)
    sequence = fields.Integer(readonly=True)
    role = fields.Char(readonly=True)
    user_id = fields.Many2one('res.users', string='Assigned To', required=True, readonly=True,
        help='Who this check is assigned to by default (drives the activity and notification). '
             'Any internal user with access to the opportunity can complete it, not only this person.')
    date_deadline = fields.Date(string='Due Date', required=True, readonly=True)
    activity_id = fields.Many2one('mail.activity', readonly=True, ondelete='set null')
    state = fields.Selection([('pending', 'Pending'), ('done', 'Done')], default='pending', readonly=True, string='Status')
    completed_by_id = fields.Many2one('res.users', string='Completed By', readonly=True)
    completed_on = fields.Datetime(string='Completed On', readonly=True)
    active = fields.Boolean(default=True, readonly=True)
    stage_event = fields.Selection(ESG_STAGE_EVENTS, string='Moves Deal To', readonly=True)
    can_complete = fields.Boolean(compute='_compute_can_complete')
    # The evidence for a check -- the signed food-sampling sheet, the site
    # visit's requirement sheet, the vendor quote. Stored on the opportunity, so
    # they sit with its other documents and survive a relaunch, and linked here
    # so each check shows what proves it.
    attachment_ids = fields.Many2many(
        'ir.attachment', 'esg_prequote_check_attachment_rel', 'check_id', 'attachment_id',
        string='Documents', readonly=True, copy=False)
    attachment_count = fields.Integer(string='Docs', compute='_compute_attachment_count')

    @api.depends('attachment_ids')
    def _compute_attachment_count(self):
        for check in self:
            check.attachment_count = len(check.attachment_ids)

    def action_open_documents(self):
        self.ensure_one()
        self.check_access('read')
        wizard = self.env['esg.prequote.check.document'].create({
            'check_id': self.id,
            'attachment_ids': [fields.Command.set(self.attachment_ids.ids)],
        })
        return {
            'type': 'ir.actions.act_window',
            'name': self.name,
            'res_model': 'esg.prequote.check.document',
            'res_id': wizard.id,
            'view_mode': 'form',
            'target': 'new',
        }

    @api.depends('state', 'active')
    def _compute_can_complete(self):
        for check in self:
            check.can_complete = check.active and check.state == 'pending'

    def _check_access(self, operation):
        result = super()._check_access(operation)
        if result or self.env.su or not self:
            return result
        denied = self.sudo().filtered(lambda c: not c.lead_id.with_env(self.env).has_access('read')).with_env(self.env)
        if denied:
            return denied, lambda: AccessError(_('You cannot access the parent CRM record.'))
        return None

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get('esg_prequote_flow') is not _FLOW:
            raise UserError(_('Use the pre-quote plan to create checks.'))
        return super().create(vals_list)

    def write(self, values):
        if self.env.context.get('esg_prequote_flow') is not _FLOW:
            raise UserError(_('Use the assigned activity or Complete Check action to record results.'))
        return super().write(values)

    def _esg_check_reviewer(self):
        # Any internal user with access to the opportunity can complete a pre-quote check -
        # there is no dedicated approver/reviewer concept here, by design. The actual state
        # change always goes through sudo() under the controlled _FLOW context below, so this
        # only needs to confirm the user can at least read the parent opportunity.
        self.ensure_one()
        self.check_access('read')
        if self.lead_id.esg_prequote_status == 'changed':
            raise UserError(_(
                'The requirements changed after these checks were launched, so '
                'results recorded against the old scope can no longer be '
                'accepted.\n'
                'Open the Pre-quote Check tab on "%(lead)s" and press "Relaunch '
                'Checks". The completed results stay in Previous Check Cycles '
                'and a fresh set of tasks is issued against the current scope.',
                lead=self.lead_id.name or ''))
        if not self.active or self.state != 'pending':
            raise UserError(_(
                'This check has already been completed or has been superseded, '
                'so there is nothing to record against it.'))
        lead = self.lead_id
        if lead.esg_prequote_plan_id.esg_prequote_sequential:
            earlier = lead.esg_prequote_check_ids.filtered(
                lambda check: check.active and check.state != 'done'
                and check.sequence < self.sequence)
            if earlier:
                raise UserError(_(
                    'Complete these checks first, in order: %s',
                    '; '.join(earlier.sorted('sequence').mapped('name'))))
        if not lead.esg_prequote_check_ids.filtered(lambda check: check.state == 'done'):
            # The first result pins the scope it is recorded against. The plan
            # launches at enquiry registration, before the requirement lines
            # exist, and the status deliberately tolerates that while nothing
            # is done -- but the scope snapshot was never re-taken, so the
            # moment the first check completed the remaining ones read as
            # "requirements changed" and every deal had to relaunch its
            # checklist after one tick. Changes made after a result exists
            # still invalidate it, as before.
            lead.sudo().with_context(esg_prequote_flow=_FLOW).write(
                {'esg_prequote_fingerprint': lead._esg_prequote_digest()})

    def action_complete(self):
        for check in self:
            check._esg_check_reviewer()
            if not check.activity_id or not check.activity_id.active:
                raise UserError(_('The review activity is no longer active. Relaunch the plan to restore it.'))
            check.activity_id.action_feedback(feedback=_('Pre-quote check completed.'))
        return True


class PrequoteCheckDocument(models.TransientModel):
    """Attach evidence to one pre-quote check.

    Checks are written only through the controlled flow, so documents go
    through it too: the files are filed on the opportunity, which the user can
    already write to, and linked to the check under the flow's context.
    """
    _name = 'esg.prequote.check.document'
    _description = 'Pre-quote Check Documents'

    check_id = fields.Many2one('esg.crm.prequote.check', required=True, readonly=True)
    check_name = fields.Char(related='check_id.name')
    state = fields.Selection(related='check_id.state')
    attachment_ids = fields.Many2many(
        'ir.attachment', 'esg_prequote_check_document_attachment_rel', 'wizard_id', 'attachment_id',
        string='Documents')

    def action_save(self):
        self.ensure_one()
        check = self.check_id
        check.check_access('read')
        lead = check.lead_id
        lead.check_access('write')
        added = self.attachment_ids - check.attachment_ids
        if added:
            added.sudo().write({'res_model': 'crm.lead', 'res_id': lead.id})
            lead.message_post(
                body=_('Documents attached to the pre-quote check "%s".', check.name),
                attachment_ids=added.ids,
                subtype_xmlid='mail.mt_note')
        check.sudo().with_context(esg_prequote_flow=_FLOW).write({
            'attachment_ids': [fields.Command.set(self.attachment_ids.ids)]})
        return {'type': 'ir.actions.act_window_close'}


class Activity(models.Model):
    _inherit = 'mail.activity'
    esg_prequote_check_id = fields.Many2one('esg.crm.prequote.check', readonly=True, copy=False, ondelete='set null', index=True)

    @api.model_create_multi
    def create(self, vals_list):
        for values in vals_list:
            if values.get('esg_prequote_check_id'):
                if self.env.context.get('esg_prequote_flow') is not _FLOW:
                    raise UserError(_('Pre-quote activity links are managed by the workflow.'))
                check = self.env['esg.crm.prequote.check'].sudo().browse(values['esg_prequote_check_id'])
                model = self.env['ir.model'].browse(values.get('res_model_id')).model
                if model != 'crm.lead' or values.get('res_id') != check.lead_id.id or values.get('user_id') != check.user_id.id:
                    raise UserError(_('The pre-quote activity must match its check and reviewer.'))
        return super().create(vals_list)

    def write(self, values):
        if ({'esg_prequote_check_id'} & values.keys() or self.filtered('esg_prequote_check_id') and {'user_id', 'res_model_id', 'res_id', 'res_model'} & values.keys()) and self.env.context.get('esg_prequote_flow') is not _FLOW:
            raise UserError(_('Pre-quote activities cannot be moved or reassigned manually. Update the plan and relaunch it.'))
        return super().write(values)

    def _action_done(self, feedback=False, attachment_ids=None):
        checks = self.mapped('esg_prequote_check_id')
        for check in checks:
            check._esg_check_reviewer()
        result = super()._action_done(feedback=feedback, attachment_ids=attachment_ids)
        checks.sudo().with_context(esg_prequote_flow=_FLOW).write({
            'state': 'done', 'completed_by_id': self.env.uid, 'completed_on': fields.Datetime.now()})
        return result


class Sale(models.Model):
    _inherit = 'sale.order'
    esg_enquiry_number = fields.Char(string='Enquiry Number', readonly=True, copy=True)
    esg_enquiry_date = fields.Date(string='Enquiry Date', readonly=True)
    esg_scope = fields.Text(string='Enquiry Scope', readonly=True)
    esg_service_type = fields.Selection(selection_add=[('facility_management', 'Facility Management'),
        ('camp_services', 'Other / Camp Services'), ('general_services', 'General Services')],
        ondelete={'facility_management': 'set null', 'camp_services': 'set null', 'general_services': 'set null'})

    @api.model_create_multi
    def create(self, vals_list):
        vals_list = [dict(v) for v in vals_list]
        for values in vals_list:
            lead_id = values.get('opportunity_id') or self.env.context.get('default_opportunity_id')
            if lead_id:
                lead = self.env['crm.lead'].browse(lead_id)
                lead.check_access('read')
                lead._esg_assert_prequote_ready()
                values.update(esg_enquiry_number=lead.esg_enquiry_number,
                    esg_enquiry_date=lead.esg_enquiry_date, esg_scope=lead.esg_scope,
                    esg_service_line=lead.esg_service_line.id, esg_service_type_id=lead.esg_service_type_id.id)
        return super().create(vals_list)

    def write(self, values):
        if values.get('opportunity_id'):
            self.env['crm.lead'].browse(values['opportunity_id'])._esg_assert_prequote_ready()
        return super().write(values)
