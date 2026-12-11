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
        related='esg_prequote_view_deal_id.esg_prequote_status', string='Pre-quote Status')
    esg_view_requirement_ids = fields.One2many(
        related='esg_prequote_view_deal_id.esg_service_requirement_ids', readonly=False,
        string='Service Lines of the Selected Service')
    esg_view_service_type_id = fields.Many2one(
        related='esg_prequote_view_deal_id.esg_service_type_id', string='Selected Service')
    esg_view_rate_fixed = fields.Boolean(related='esg_prequote_view_deal_id.esg_rate_fixed')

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
        for lead in self:
            (lead.esg_prequote_view_deal_id or lead).action_esg_load_service_products()
        return True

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
