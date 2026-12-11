# -*- coding: utf-8 -*-
"""A lead that asks for more than one service.

Every service line runs its own workflow (pre-quote checks, quotation
document, approvals, advance, end document, job anchor), so one opportunity
cannot follow two of them. The lead therefore records one main service plus
any additional services; on conversion each additional service becomes its
own opportunity for the same customer, vessel / site and Gate 1 decision,
linked to the original as a related deal.

Sales teams name the service lines they handle, so each deal lands with the
right team of its company.
"""
from odoo import _, api, fields, models
from .enquiry_prequote import _FLOW

# Copied from the original lead to each related deal so the deals start equal.
_SHARED_FIELDS = ('capacity_available', 'decision_maker')


class CrmTeamServices(models.Model):
    _inherit = 'crm.team'

    esg_service_line_ids = fields.Many2many(
        'esg.crm.service.line', 'esg_crm_team_service_line_rel', 'team_id', 'line_id',
        string='Handles Service Lines',
        help='Leads for these service lines in this company are routed to this team.')
    esg_assignment_mode = fields.Selection(
        [('leader', 'Team leader assigns'), ('balanced', 'Automatic – fewest open deals')],
        string='Salesperson Assignment', default='leader', required=True,
        help='What happens when a lead arrives in this team without one of its members as salesperson. '
             'Team leader assigns: the leader gets an activity to pick a member. '
             'Automatic: the member with the fewest open leads and opportunities in this team is assigned.')

    def _esg_users(self):
        self.ensure_one()
        return (self.member_ids | self.user_id).filtered(lambda u: u.active and not u.share)

    def _esg_next_salesperson(self):
        """Member with the fewest open leads / opportunities in this team."""
        self.ensure_one()
        users = self.member_ids.filtered(lambda u: u.active and not u.share) or self._esg_users()
        if not users:
            return users
        Lead = self.env['crm.lead'].sudo()
        load = {u.id: Lead.search_count([('team_id', '=', self.id), ('user_id', '=', u.id),
                                          ('probability', '<', 100), ('active', '=', True)]) for u in users}
        return users.sorted(lambda u: (load[u.id], u.name or ''))[:1]


class CrmLeadMultiService(models.Model):
    _inherit = 'crm.lead'

    esg_extra_service_type_ids = fields.Many2many(
        'esg.crm.service.type', 'esg_crm_lead_extra_service_rel', 'lead_id', 'service_type_id',
        string='Also Requires', copy=False,
        help='Further services the client asked for in the same enquiry. Each one '
             'becomes its own opportunity on conversion, because every service '
             'line follows its own workflow.')
    esg_parent_lead_id = fields.Many2one(
        'crm.lead', string='Raised From', readonly=True, copy=False, index=True,
        help='The enquiry this deal was split from.')
    esg_related_deal_count = fields.Integer(compute='_compute_esg_related_deals', string='Related Deals')
    esg_related_deal_ids = fields.Many2many('crm.lead', compute='_compute_esg_related_deals',
                                            string='Other Services in this Enquiry')
    esg_team_user_ids = fields.Many2many('res.users', compute='_compute_esg_team_user_ids',
                                         string='Team Salespeople')

    @api.depends('team_id', 'team_id.member_ids', 'team_id.user_id', 'company_id')
    def _compute_esg_team_user_ids(self):
        Users = self.env['res.users']
        for lead in self:
            users = lead.team_id._esg_users() if lead.team_id else Users
            if not users:
                company = lead.company_id or self.env.company
                users = Users.search([('share', '=', False), ('company_ids', 'in', company.ids)])
            lead.esg_team_user_ids = users

    def _esg_ensure_team_salesperson(self):
        """Keep the salesperson inside the lead's team.

        A lead routed to another team (service chosen, deal split off) must not
        keep a salesperson from a different team. Depending on the team, a member
        is picked automatically or the team leader is asked to assign one.
        """
        activity_type = self.env.ref('custom_crm_sales.activity_lead_assignment', raise_if_not_found=False)
        for lead in self:
            team = lead.team_id
            users = team._esg_users() if team else self.env['res.users']
            if not team or not users or lead.user_id in users:
                continue
            ctx = dict(self.env.context, esg_no_team_route=True)
            if team.esg_assignment_mode == 'balanced':
                user = team._esg_next_salesperson()
                if user:
                    lead.with_context(ctx).write({'user_id': user.id})
                    continue
            lead.with_context(ctx).write({'user_id': team.user_id.id or False})
            if team.user_id and activity_type:
                lead.activity_schedule(
                    activity_type_id=activity_type.id, user_id=team.user_id.id,
                    summary=_('Assign a salesperson from %s') % team.name)

    def _esg_deal_group(self):
        self.ensure_one()
        root = self.esg_parent_lead_id or self
        return self.with_context(active_test=False).search(
            ['|', ('id', '=', root.id), ('esg_parent_lead_id', '=', root.id)]) if root.id else self.browse()

    def _compute_esg_related_deals(self):
        for lead in self:
            others = (lead._esg_deal_group() - lead) if lead.id else self.browse()
            lead.esg_related_deal_ids = others
            lead.esg_related_deal_count = len(others)

    def action_esg_open_related_deals(self):
        self.ensure_one()
        deals = self._esg_deal_group()
        return {
            'type': 'ir.actions.act_window', 'name': _('Related Deals'),
            'res_model': 'crm.lead', 'view_mode': 'list,form',
            'domain': [('id', 'in', deals.ids)],
            'context': {'active_test': False, 'create': False},
        }

    # ---- team routing -------------------------------------------------
    def _esg_team_for_service(self):
        self.ensure_one()
        line = self.esg_service_line
        company = self.company_id or self.env.company
        if not line or (self.team_id and line in self.team_id.esg_service_line_ids):
            return self.team_id
        team = self.env['crm.team'].search(
            [('company_id', 'in', [company.id, False]), ('esg_service_line_ids', 'in', line.ids)], limit=1)
        return team or self.team_id

    @api.onchange('esg_service_type_id')
    def _onchange_esg_route_team(self):
        team = self._esg_team_for_service()
        if team and team != self.team_id:
            self.team_id = team
            users = team._esg_users()
            if users and self.user_id not in users:
                self.user_id = (team._esg_next_salesperson() if team.esg_assignment_mode == 'balanced'
                                else team.user_id) or False

    def write(self, vals):
        res = super().write(vals)
        if 'user_id' in vals:
            # Open pre-quote checks follow the salesperson.
            for lead in self.filtered('user_id'):
                checks = lead.sudo().esg_prequote_check_ids.filtered(lambda c: c.state == 'pending')
                if checks:
                    checks.with_context(esg_prequote_flow=_FLOW).write({'user_id': lead.user_id.id})
                    checks.mapped('activity_id').with_context(esg_prequote_flow=_FLOW).write({'user_id': lead.user_id.id})
        if 'esg_service_type_id' in vals and 'team_id' not in vals \
                and not self.env.context.get('esg_no_team_route'):
            for lead in self:
                team = lead._esg_team_for_service()
                if team and team != lead.team_id:
                    lead.with_context(esg_no_team_route=True).write({'team_id': team.id})
                    lead._esg_ensure_team_salesperson()
        return res

    @api.model_create_multi
    def create(self, vals_list):
        leads = super().create(vals_list)
        for lead, vals in zip(leads, vals_list):
            if vals.get('esg_service_type_id') and not vals.get('team_id'):
                team = lead._esg_team_for_service()
                if team and team != lead.team_id:
                    lead.with_context(esg_no_team_route=True).write({'team_id': team.id})
        leads.filtered('esg_service_type_id')._esg_ensure_team_salesperson()
        return leads

    # ---- split on conversion ------------------------------------------
    def _esg_make_related_deal(self, service_type):
        self.ensure_one()
        deal = self.with_company(self.company_id).copy({
            'company_id': self.company_id.id,
            'name': '%s – %s' % (self._esg_deal_base_name(), service_type.name),
            'type': 'lead',
            'esg_service_line': service_type.service_line.id,
            'esg_service_type_id': service_type.id,
            'esg_parent_lead_id': self.id,
            'expected_revenue': 0.0,  # priced on its own; avoids double counting in the pipeline
            'partner_id': self.partner_id.id,
        })
        shared = {}
        for name, field in self._fields.items():
            if (name.startswith('esg_gate1_') or name in _SHARED_FIELDS) and field.store \
                    and not field.compute and field.type not in ('one2many', 'many2many'):
                shared[name] = field.convert_to_write(self[name], self)
        if shared:
            deal.sudo().write(shared)
        deal.message_post(body=_('Raised from "%s" for the additional service %s.') % (self.name, service_type.name))
        return deal

    def _esg_deal_base_name(self):
        """What the enquiry is about, without the main service in it.

        Related deals used to be named "<lead name> – <service>", and the lead
        name usually names the main service, so a Husbandry deal read as
        "... Stevedoring ... – Husbandry". The vessel and port (or the client)
        identify the enquiry; the service names the deal.
        """
        self.ensure_one()
        prefix = ''
        if self.name and self.name.startswith('[') and ']' in self.name:
            prefix = self.name[:self.name.index(']') + 1] + ' '
        if self.esg_vessel_id:
            port = self.esg_port_call_id.name or self.esg_vessel_id.location or ''
            base = ', '.join(filter(None, [self.esg_vessel_id.name, port]))
        else:
            base = self.partner_id.commercial_partner_id.name or self.partner_name or self.name
        return prefix + base

    def _esg_ensure_enquiry_number(self):
        """Deals split from one enquiry share its number: ENQ/…/00322, -2, -3."""
        children = self.filtered(lambda l: l.type == 'opportunity' and l.esg_parent_lead_id
                                 and not l.esg_enquiry_number)
        res = super(CrmLeadMultiService, self - children)._esg_ensure_enquiry_number()
        for deal in children.sorted('id'):
            parent = deal.esg_parent_lead_id
            if not parent.esg_enquiry_number:
                parent._esg_ensure_enquiry_number()
            siblings = parent.with_context(active_test=False).search(
                [('esg_parent_lead_id', '=', parent.id)], order='id')
            index = list(siblings.ids).index(deal.id) + 2 if deal.id in siblings.ids else len(siblings) + 1
            deal.with_context(esg_prequote_flow=_FLOW).write(
                {'esg_enquiry_number': '%s-%s' % (parent.esg_enquiry_number, index)})
        return res

    def convert_opportunity(self, partner, user_ids=False, team_id=False):
        deals = self.env['crm.lead']
        for lead in self.filtered(lambda l: l.type == 'lead' and l.esg_extra_service_type_ids):
            for service_type in lead.esg_extra_service_type_ids - lead.esg_service_type_id:
                deals |= lead._esg_make_related_deal(service_type)
            lead.message_post(body=_('Split into %s related deal(s): %s') % (
                len(deals), ', '.join(deals.mapped('esg_service_type_id.name'))))
        res = super().convert_opportunity(partner, user_ids=user_ids, team_id=team_id)
        for deal in deals:
            deal.convert_opportunity(partner, user_ids=user_ids)
        # Conversion may hand every deal the same team; put each back with
        # the team that handles its own service line.
        for lead in (self | deals):
            team = lead._esg_team_for_service()
            if team and team != lead.team_id:
                lead.with_context(esg_no_team_route=True).write({'team_id': team.id})
        (self | deals)._esg_ensure_team_salesperson()
        return res
