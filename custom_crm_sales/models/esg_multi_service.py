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

# Copied from the original lead to each related deal so the deals start equal.
_SHARED_FIELDS = ('capacity_available', 'decision_maker')


class CrmTeamServices(models.Model):
    _inherit = 'crm.team'

    esg_service_line_ids = fields.Many2many(
        'esg.crm.service.line', 'esg_crm_team_service_line_rel', 'team_id', 'line_id',
        string='Handles Service Lines',
        help='Leads for these service lines in this company are routed to this team.')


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

    def _esg_deal_group(self):
        self.ensure_one()
        root = self.esg_parent_lead_id or self
        return self.with_context(active_test=False).search(
            ['|', ('id', '=', root.id), ('esg_parent_lead_id', '=', root.id)]) if root.id else self.browse()

    def _compute_esg_related_deals(self):
        for lead in self:
            lead.esg_related_deal_count = len(lead._esg_deal_group() - lead) if lead.id else 0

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

    def write(self, vals):
        res = super().write(vals)
        if 'esg_service_type_id' in vals and 'team_id' not in vals \
                and not self.env.context.get('esg_no_team_route'):
            for lead in self:
                team = lead._esg_team_for_service()
                if team and team != lead.team_id:
                    lead.with_context(esg_no_team_route=True).write({'team_id': team.id})
        return res

    @api.model_create_multi
    def create(self, vals_list):
        leads = super().create(vals_list)
        for lead, vals in zip(leads, vals_list):
            if vals.get('esg_service_type_id') and not vals.get('team_id'):
                team = lead._esg_team_for_service()
                if team and team != lead.team_id:
                    lead.with_context(esg_no_team_route=True).write({'team_id': team.id})
        return leads

    # ---- split on conversion ------------------------------------------
    def _esg_make_related_deal(self, service_type):
        self.ensure_one()
        deal = self.copy({
            'name': '%s – %s' % (self.name, service_type.name),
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
        return res
