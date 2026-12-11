# -*- coding: utf-8 -*-
"""Pre-quote checks for every service of the enquiry, from one deal.

An enquiry that asks for several services is split into related deals, one
per service, each with its own checks. Jumping from deal to deal to work
through them is what the salesperson does not want, so the Pre-quote Check
tab offers the plans of every service in the enquiry in its dropdown. Picking
another service's plan shows that service's checks, the information they
still need and its service lines, right there; completing a check completes
it on the deal it belongs to.

Vessel and port call details are the same for every service of the enquiry,
so they are kept equal across the related deals: entered once, they satisfy
the checks of every service.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError
from .enquiry_prequote import _FLOW

# Facts about the vessel call itself, shared by every service of the enquiry.
_ENQUIRY_SYNC_FIELDS = (
    'esg_vessel_id', 'esg_vessel_type_id', 'esg_port_call_id', 'esg_voyage',
    'esg_eta', 'esg_etd', 'esg_operation_id', 'esg_berth', 'esg_cargo',
    'esg_cargo_tonnage', 'esg_crew_on', 'esg_crew_off',
)


class CrmLeadEnquiryChecks(models.Model):
    _inherit = 'crm.lead'

    esg_enquiry_plan_ids = fields.Many2many(
        'mail.activity.plan', compute='_compute_esg_enquiry_plan_ids',
        string='Plans in this Enquiry')
    esg_prequote_view_plan_id = fields.Many2one(
        'mail.activity.plan', string='Pre-quote Activity Plan', copy=False,
        compute='_compute_esg_prequote_view_plan_id', store=True, readonly=False,
        domain="[('id', 'in', esg_enquiry_plan_ids)]",
        help='Lists the check plans of every service in this enquiry. Pick '
             'another service to work through its checks from here.')
    esg_prequote_view_deal_id = fields.Many2one(
        'crm.lead', compute='_compute_esg_prequote_view', string='Checks of Deal')
    esg_prequote_view_is_other = fields.Boolean(compute='_compute_esg_prequote_view')
    esg_prequote_view_missing = fields.Boolean(compute='_compute_esg_prequote_view')
    esg_view_check_ids = fields.Many2many(
        'esg.crm.prequote.check', compute='_compute_esg_prequote_view', string='Checks')
    esg_view_progress = fields.Char(compute='_compute_esg_prequote_view', string='Checks Complete')
    esg_view_status = fields.Selection(
        [('not_started', 'Not Started'), ('pending', 'In Progress'),
         ('changed', 'Requirements Changed'), ('done', 'Complete')],
        compute='_compute_esg_prequote_view', string='Pre-quote Status')
    esg_view_requirement_ids = fields.Many2many(
        'esg.crm.service.requirement', compute='_compute_esg_prequote_view',
        string='Service Lines of the Selected Service')
    esg_view_service_type_id = fields.Many2one(
        'esg.crm.service.type', compute='_compute_esg_prequote_view', string='Selected Service')
    esg_view_caption = fields.Char(compute='_compute_esg_prequote_view')
    # Kept so views saved by the earlier version still validate during upgrade.
    esg_view_rate_fixed = fields.Boolean(compute='_compute_esg_prequote_view')

    # ---- plans and the deal behind each -------------------------------
    def _esg_plan_for_service(self, service_type):
        self.ensure_one()
        company = self.company_id or self.env.company
        Plan = self.env['mail.activity.plan']
        base = [('res_model', '=', 'crm.lead'), ('active', '=', True),
                ('esg_prequote_service_type_ids', 'in', service_type.ids)]
        for owner in (company.id, False):
            plan = Plan.search(base + [('company_id', '=', owner)], limit=1)
            if plan:
                return plan
        return Plan.browse()

    def _esg_enquiry_deals(self):
        self.ensure_one()
        if not self.id:
            return self
        return self._esg_deal_group().filtered(lambda d: d.active and d.type == 'opportunity') | self

    def _esg_deal_for_plan(self, plan):
        """The deal of this enquiry whose checks the plan stands for."""
        self.ensure_one()
        deals = self._esg_enquiry_deals()
        deal = deals.filtered(lambda d: d.esg_prequote_plan_id == plan)[:1]
        if not deal and plan.esg_prequote_service_type_ids:
            deal = deals.filtered(
                lambda d: d.esg_service_type_id in plan.esg_prequote_service_type_ids)[:1]
        return deal

    @api.depends('esg_prequote_plan_id', 'esg_service_type_id', 'esg_extra_service_type_ids',
                 'esg_parent_lead_id')
    def _compute_esg_enquiry_plan_ids(self):
        for lead in self:
            plans = lead.esg_prequote_plan_id
            if lead.id:
                for deal in lead._esg_enquiry_deals() - lead:
                    plans |= deal.esg_prequote_plan_id or (
                        deal.esg_service_type_id and lead._esg_plan_for_service(deal.esg_service_type_id))
            for service_type in (lead.esg_service_type_id | lead.esg_extra_service_type_ids):
                plans |= lead._esg_plan_for_service(service_type)
            lead.esg_enquiry_plan_ids = plans

    @api.depends('esg_prequote_plan_id')
    def _compute_esg_prequote_view_plan_id(self):
        for lead in self:
            lead.esg_prequote_view_plan_id = lead.esg_prequote_plan_id

    @api.depends('esg_prequote_view_plan_id', 'esg_prequote_plan_id',
                 'esg_prequote_check_ids.state', 'esg_prequote_check_ids.active')
    def _compute_esg_prequote_view(self):
        for lead in self:
            plan = lead.esg_prequote_view_plan_id
            deal = lead._origin or lead
            missing = False
            if plan and plan != lead.esg_prequote_plan_id and deal.id:
                other = deal._esg_deal_for_plan(plan)
                if other:
                    deal = other
                else:
                    missing = True
            lead.esg_prequote_view_deal_id = deal if deal.id else False
            lead.esg_prequote_view_is_other = bool(deal.id) and deal != (lead._origin or lead)
            lead.esg_prequote_view_missing = missing
            checks = deal.esg_prequote_check_ids.filtered('active') if deal.id and not missing \
                else self.env['esg.crm.prequote.check']
            lead.esg_view_check_ids = checks
            done = len(checks.filtered(lambda c: c.state == 'done'))
            lead.esg_view_progress = '%s / %s' % (done, len(checks))
            real = deal if deal.id and not missing else False
            lead.esg_view_status = real.esg_prequote_status if real else False
            lead.esg_view_requirement_ids = real.esg_service_requirement_ids if real else False
            lead.esg_view_service_type_id = real.esg_service_type_id if real else False
            lead.esg_view_rate_fixed = bool(real and real.esg_rate_fixed)
            lead.esg_view_caption = _('Checks for %s in this enquiry') % real.esg_service_type_id.name \
                if real and real.esg_service_type_id else False

    @api.depends('esg_prequote_check_ids.state', 'esg_prequote_check_ids.active',
                 'esg_prequote_check_ids.esg_required_field_ids', 'esg_prequote_view_plan_id')
    def _compute_esg_check_field_names(self):
        for lead in self:
            checks = lead.esg_view_check_ids if lead.esg_prequote_view_is_other \
                else lead.esg_prequote_check_ids
            checks = checks.filtered(lambda c: c.active and c.state == 'pending')
            names = checks.mapped('esg_required_field_ids.name')
            lead.esg_check_field_names = (',' + ','.join(names) + ',') if names else ','

    # ---- actions -------------------------------------------------------
    def action_esg_load_view_products(self):
        result = True
        for lead in self:
            result = (lead.esg_prequote_view_deal_id or lead).action_esg_load_service_products()
        return result

    def action_esg_edit_view_lines(self):
        """Edit the selected service's lines in a popup, without leaving this deal."""
        self.ensure_one()
        deal = self.esg_prequote_view_deal_id
        return {
            'type': 'ir.actions.act_window', 'name': _('Service lines – %s') % deal.name,
            'res_model': 'esg.crm.service.requirement', 'view_mode': 'list', 'target': 'new',
            'views': [(self.env.ref('custom_crm_sales.esg_view_requirement_popup_list').id, 'list')],
            'domain': [('lead_id', '=', deal.id)],
            'context': {'default_lead_id': deal.id,
                        'default_service_type_id': deal.esg_service_type_id.id},
        }

    def action_esg_open_view_deal(self):
        self.ensure_one()
        deal = self.esg_prequote_view_deal_id
        return {'type': 'ir.actions.act_window', 'res_model': 'crm.lead', 'res_id': deal.id,
                'view_mode': 'form', 'target': 'current'}

    def action_esg_start_view_service(self):
        """A service of the enquiry with no deal yet: raise it and launch its checks."""
        self.ensure_one()
        plan = self.esg_prequote_view_plan_id
        services = (self.esg_service_type_id | self.esg_extra_service_type_ids
                    | (self.esg_parent_lead_id.esg_extra_service_type_ids))
        service_type = (plan.esg_prequote_service_type_ids & services)[:1]
        if not service_type:
            raise UserError(_('This plan is not for a service of this enquiry.'))
        root = self.esg_parent_lead_id or self
        deal = root._esg_make_related_deal(service_type)
        deal.convert_opportunity(root.partner_id)
        team = deal._esg_team_for_service()
        if team and team != deal.team_id:
            deal.with_context(esg_no_team_route=True).write({'team_id': team.id})
        deal._esg_ensure_team_salesperson()
        if not deal.esg_prequote_started and deal.esg_service_line and deal.esg_service_type_id:
            deal.action_esg_start_prequote()
        return True

    # ---- one vessel call for the whole enquiry ------------------------
    def write(self, vals):
        res = super().write(vals)
        shared = {k: v for k, v in vals.items() if k in _ENQUIRY_SYNC_FIELDS}
        if shared and not self.env.context.get('esg_enquiry_sync'):
            for lead in self.filtered(lambda l: l.type == 'opportunity'):
                others = lead._esg_enquiry_deals() - self
                if others:
                    others.sudo().with_context(esg_enquiry_sync=True).write(shared)
        return res


class CrmLeadPrequoteTasks(models.Model):
    _inherit = 'crm.lead'

    esg_enquiry_task_count = fields.Integer(compute='_compute_esg_enquiry_tasks')
    esg_enquiry_task_label = fields.Char(compute='_compute_esg_enquiry_tasks')

    def _compute_esg_enquiry_tasks(self):
        Check = self.env['esg.crm.prequote.check']
        for lead in self:
            deals = lead._esg_enquiry_deals() if lead.id else lead
            checks = Check.search([('lead_id', 'in', deals.ids)]) if lead.id else Check
            done = len(checks.filtered(lambda c: c.state == 'done'))
            lead.esg_enquiry_task_count = len(checks)
            lead.esg_enquiry_task_label = '%s / %s' % (done, len(checks))

    def action_esg_open_enquiry_tasks(self):
        """Every pre-quote check of the enquiry, one task each, by deal."""
        self.ensure_one()
        deals = self._esg_enquiry_deals()
        return {
            'type': 'ir.actions.act_window', 'name': _('Pre-quote Tasks'),
            'res_model': 'esg.crm.prequote.check', 'view_mode': 'list,form',
            'views': [(self.env.ref('custom_crm_sales.esg_prequote_task_list').id, 'list'),
                      (self.env.ref('custom_crm_sales.esg_prequote_check_form_clean').id, 'form')],
            'domain': [('lead_id', 'in', deals.ids)],
            'context': {'create': False, 'delete': False},
        }


class PrequoteCheckTask(models.Model):
    """A pre-quote check read as a task: everything needed to do it, on one page.

    It carries its own chatter and followers, so anyone can be added to follow
    a task without following the whole deal.
    """
    _name = 'esg.crm.prequote.check'
    _inherit = ['esg.crm.prequote.check', 'mail.thread']

    esg_assignee_id = fields.Many2one(
        'res.users', string='Assigned To', compute='_compute_esg_assignee', readonly=False,
        domain="[('share', '=', False)]",
        help='Hand the task to someone else; the activity moves with it.')
    esg_partner_id = fields.Many2one(related='lead_id.partner_id', string='Customer')
    esg_enquiry_number = fields.Char(related='lead_id.esg_enquiry_number', string='Enquiry')
    esg_service_type_id = fields.Many2one(related='lead_id.esg_service_type_id', string='Service')
    esg_vessel_id = fields.Many2one(related='lead_id.esg_vessel_id', string='Vessel')
    esg_port_call_id = fields.Many2one(related='lead_id.esg_port_call_id', string='Port of Call')
    esg_eta = fields.Datetime(related='lead_id.esg_eta', string='ETA')
    esg_lead_user_id = fields.Many2one(related='lead_id.user_id', string='Salesperson')
    esg_instructions = fields.Html(compute='_compute_esg_instructions', string='Instructions')

    @api.model_create_multi
    def create(self, vals_list):
        checks = super(PrequoteCheckTask, self.with_context(mail_create_nolog=True)).create(vals_list)
        for check in checks.sudo():
            partners = (check.user_id | check.lead_id.user_id).mapped('partner_id')
            if partners:
                check.message_subscribe(partner_ids=partners.ids)
        return checks

    @api.depends('user_id')
    def _compute_esg_assignee(self):
        for check in self:
            check.esg_assignee_id = check.user_id

    def _compute_esg_instructions(self):
        for check in self:
            note = check.activity_id.note if check.activity_id else False
            if not note:
                template = check.lead_id.esg_prequote_plan_id.template_ids.filtered(
                    lambda t: t.sequence == check.sequence
                    and (t.summary or t.activity_type_id.name) == check.name)[:1]
                note = template.note
            check.esg_instructions = note or False

    def write(self, values):
        if 'esg_assignee_id' in values:
            values = dict(values)
            user = self.env['res.users'].browse(values.pop('esg_assignee_id'))
            self._esg_reassign(user)
            if not values:
                return True
        return super().write(values)

    def _esg_reassign(self, user):
        for check in self:
            if not user or user == check.user_id:
                continue
            check.check_access('read')
            check.lead_id.check_access('write')
            if check.state != 'pending' or not check.active:
                raise UserError(_('Only an open task can be reassigned.'))
            if user.share or check.lead_id.company_id not in user.company_ids:
                raise UserError(_('%s cannot work on this company\'s deals.') % user.name)
            previous = check.user_id
            check.sudo().with_context(esg_prequote_flow=_FLOW).write({'user_id': user.id})
            if check.activity_id:
                check.activity_id.sudo().with_context(esg_prequote_flow=_FLOW).write({'user_id': user.id})
            check.sudo().message_subscribe(partner_ids=user.partner_id.ids)
            check.sudo().message_post(
                body=_('Reassigned from %(old)s to %(new)s.', old=previous.name, new=user.name),
                subtype_xmlid='mail.mt_note')
            check.lead_id.sudo().message_post(
                body=_('Pre-quote task "%(task)s" reassigned from %(old)s to %(new)s by %(by)s.',
                       task=check.name, old=previous.name, new=user.name, by=self.env.user.name),
                subtype_xmlid='mail.mt_note', partner_ids=user.partner_id.ids)


# Deal fields a task can ask for, editable from the task itself.
_TASK_FIELDS = (
    'esg_vessel_id', 'esg_vessel_type_id', 'esg_port_call_id', 'esg_voyage', 'esg_berth',
    'esg_operation_id', 'esg_crew_on', 'esg_crew_off', 'esg_eta', 'esg_etd', 'esg_cargo',
    'esg_cargo_tonnage', 'esg_cash_to_master', 'esg_delivery_date', 'esg_delivery_point',
    'expected_start_date', 'site_location', 'emirate', 'esg_service_requirement_ids',
)


class PrequoteCheckTaskWork(models.Model):
    """Do the task on the task page: fill what it needs, note the result."""
    _inherit = 'esg.crm.prequote.check'

    esg_need_codes = fields.Char(compute='_compute_esg_need_codes')
    esg_d_vessel_id = fields.Many2one(related='lead_id.esg_vessel_id', readonly=False)
    esg_d_vessel_type_id = fields.Many2one(related='lead_id.esg_vessel_type_id', readonly=False)
    esg_d_port_call_id = fields.Many2one(related='lead_id.esg_port_call_id', readonly=False)
    esg_d_voyage = fields.Char(related='lead_id.esg_voyage', readonly=False)
    esg_d_berth = fields.Char(related='lead_id.esg_berth', readonly=False)
    esg_d_operation_id = fields.Many2one(related='lead_id.esg_operation_id', readonly=False)
    esg_d_crew_on = fields.Integer(related='lead_id.esg_crew_on', readonly=False)
    esg_d_crew_off = fields.Integer(related='lead_id.esg_crew_off', readonly=False)
    esg_d_eta = fields.Datetime(related='lead_id.esg_eta', readonly=False)
    esg_d_etd = fields.Datetime(related='lead_id.esg_etd', readonly=False)
    esg_d_cargo = fields.Char(related='lead_id.esg_cargo', readonly=False)
    esg_d_cargo_tonnage = fields.Float(related='lead_id.esg_cargo_tonnage', readonly=False)
    esg_d_cash_to_master = fields.Float(related='lead_id.esg_cash_to_master', readonly=False)
    esg_d_delivery_date = fields.Date(related='lead_id.esg_delivery_date', readonly=False)
    esg_d_delivery_point = fields.Char(related='lead_id.esg_delivery_point', readonly=False)
    esg_d_expected_start_date = fields.Date(related='lead_id.expected_start_date', readonly=False)
    esg_d_site_location = fields.Char(related='lead_id.site_location', readonly=False)
    esg_d_emirate = fields.Selection(related='lead_id.emirate', readonly=False)
    esg_d_service_requirement_ids = fields.One2many(
        related='lead_id.esg_service_requirement_ids', readonly=False)
    esg_d_rate_fixed = fields.Boolean(related='lead_id.esg_rate_fixed')
    esg_d_company_id = fields.Many2one(related='lead_id.company_id')

    @api.depends('esg_required_field_ids')
    def _compute_esg_need_codes(self):
        for check in self:
            names = check.esg_required_field_ids.mapped('name')
            check.esg_need_codes = (',' + ','.join(names) + ',') if names else ','

    def write(self, values):
        deal_vals, values = {}, dict(values)
        for name in list(values):
            if name.startswith('esg_d_'):
                # The deal field is whatever this box is related to. Slicing the
                # prefix off gave 'operation_id' for esg_d_operation_id, which is
                # not the deal's esg_operation_id, so every esg_-prefixed box
                # (vessel, port, voyage, berth, operation, ETA, cargo, service
                # lines...) was dropped without a word and the check then said
                # the information was still missing.
                related = getattr(self._fields.get(name), 'related', None)
                if isinstance(related, str):
                    related = related.split('.')
                target = related[-1] if related else name[len('esg_d_'):]
                if target in _TASK_FIELDS:
                    deal_vals[target] = values.pop(name)
                else:
                    values.pop(name)
        notes = values.pop('esg_feedback', None) if 'esg_feedback' in values \
            and self.env.context.get('esg_prequote_flow') is not _FLOW else None
        if deal_vals:
            for lead in self.mapped('lead_id'):
                lead.write(deal_vals)
        if notes is not None:
            self.check_access('read')
            self.sudo().with_context(esg_prequote_flow=_FLOW).write({'esg_feedback': notes})
        if not values:
            return True
        return super().write(values)

    def action_esg_open_task(self):
        """Complete Check on the deal opens the task itself, in a popup."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': self.name,
            'res_model': 'esg.crm.prequote.check', 'res_id': self.id,
            'view_mode': 'form', 'target': 'new',
            'views': [(self.env.ref('custom_crm_sales.esg_prequote_check_form_clean').id, 'form')],
        }

    def action_esg_task_load_items(self):
        return self.mapped('lead_id').action_esg_load_service_products()


class CrmLeadDigestCollecting(models.Model):
    _inherit = 'crm.lead'

    def _esg_prequote_digest(self, include_catalog=True):
        checks = self.sudo().esg_prequote_check_ids.filtered(
            lambda c: c.active and c.state == 'pending'
            and 'esg_service_requirement_ids' in c.esg_required_field_ids.mapped('name'))
        if checks:
            self = self.with_context(esg_digest_skip_lines=True)
        return super(CrmLeadDigestCollecting, self)._esg_prequote_digest(include_catalog=include_catalog)

    def _compute_esg_prequote_status(self):
        super()._compute_esg_prequote_status()
        # Checks launched before service lines were treated as collected data
        # hold a fingerprint that includes them; accept either form.
        for lead in self.filtered(lambda l: l.esg_prequote_status == 'changed'):
            if lead.esg_prequote_fingerprint in (
                    super(CrmLeadDigestCollecting, lead)._esg_prequote_digest(),
                    super(CrmLeadDigestCollecting, lead.with_context(esg_digest_skip_lines=True))._esg_prequote_digest()):
                checks = lead.esg_prequote_check_ids
                done = len(checks.filtered(lambda c: c.state == 'done'))
                lead.esg_prequote_status = 'done' if checks and done == len(checks) else 'pending'


class MailActivityCheckAccepts(models.Model):
    _inherit = 'mail.activity'

    def _action_done(self, feedback=False, attachment_ids=None):
        leads = self.mapped('esg_prequote_check_id.lead_id')
        res = super()._action_done(feedback=feedback, attachment_ids=attachment_ids)
        # Completing a check accepts the deal as it stands now.
        for lead in leads.sudo():
            if lead.esg_prequote_started:
                lead.with_context(esg_prequote_flow=_FLOW).write(
                    {'esg_prequote_fingerprint': lead._esg_prequote_digest()})
        return res



class ServiceTypePrequotePlans(models.Model):
    _inherit = 'esg.crm.service.type'

    esg_prequote_plan_count = fields.Integer(compute='_compute_esg_prequote_plan_count')

    def _compute_esg_prequote_plan_count(self):
        Plan = self.env['mail.activity.plan']
        for service_type in self:
            service_type.esg_prequote_plan_count = Plan.search_count([
                ('res_model', '=', 'crm.lead'),
                ('esg_prequote_service_type_ids', 'in', service_type.ids)]) if service_type.id else 0

    def action_esg_open_prequote_plans(self):
        self.ensure_one()
        plans = self.env['mail.activity.plan'].search([
            ('res_model', '=', 'crm.lead'), ('esg_prequote_service_type_ids', 'in', self.ids)])
        action = {
            'type': 'ir.actions.act_window', 'name': _('Pre-quote Checks – %s') % self.name,
            'res_model': 'mail.activity.plan',
            'domain': [('res_model', '=', 'crm.lead'), ('esg_prequote_service_type_ids', 'in', self.ids)],
            'context': {'default_res_model': 'crm.lead',
                        'default_esg_prequote_service_type_ids': [self.id],
                        'default_name': _('%s — Pre-quote Checks') % self.name},
        }
        if len(plans) == 1:
            action.update(view_mode='form', res_id=plans.id)
        else:
            action.update(view_mode='list,form')
        return action
