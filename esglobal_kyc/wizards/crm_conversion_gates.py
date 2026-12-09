# -*- coding: utf-8 -*-
from odoo import api, models, _


class CrmLead2opportunityPartner(models.TransientModel):
    _inherit = 'crm.lead2opportunity.partner'

    @api.depends('user_id')
    def _compute_team_id(self):
        """Keep the lead's own sales team.

        Native conversion swaps in the salesperson's default team whenever the
        salesperson is not a member of the lead's team. Teams here are per
        company and per service family, so that silently moved a Logistics lead
        into the converting user's Manpower team -- and conversion then failed
        because Manpower does not offer the lead's service.
        """
        super()._compute_team_id()
        for wizard in self:
            lead = wizard.lead_id
            team = lead.team_id
            if not team or wizard.team_id == team:
                continue
            if team.company_id and lead.company_id and team.company_id != lead.company_id:
                continue
            wizard.team_id = team

    def action_apply(self):
        """Gate the partner actually chosen in the wizard (not merely the
        lead's previous partner) before native conversion runs."""
        for wizard in self:
            if not (wizard.lead_id.company_id or self.env.company).esg_kyc_block_conversion:
                continue
            if wizard.action == 'create':
                continue  # new partner: gated at convert_opportunity/create
            partner = wizard.partner_id or wizard.lead_id.partner_id
            if partner:
                partner._esg_kyc_assert_usable(
                    wizard.lead_id.company_id or self.env.company,
                    _('an opportunity'))
        return super().action_apply()


class CrmLead2opportunityPartnerMass(models.TransientModel):
    _inherit = 'crm.lead2opportunity.partner.mass'

    def action_mass_convert(self):
        leads = self.env['crm.lead'].browse(self.env.context.get('active_ids', []))
        for lead in leads:
            if not (lead.company_id or self.env.company).esg_kyc_block_conversion:
                continue
            partner = lead.partner_id
            if partner:
                partner._esg_kyc_assert_usable(
                    lead.company_id or self.env.company, _('an opportunity'))
        return super().action_mass_convert()


class CrmQuotationPartner(models.TransientModel):
    _inherit = 'crm.quotation.partner'

    def action_apply(self):
        """The quotation wizard may choose a different customer than the
        lead's partner: gate the actual chosen one."""
        for wizard in self:
            if wizard.action == 'create':
                continue  # new partner: gated at sale.order creation
            partner = wizard.partner_id or wizard.lead_id.partner_id
            if partner:
                partner._esg_kyc_assert_usable(
                    wizard.lead_id.company_id or self.env.company,
                    _('a quotation'))
        return super().action_apply()
