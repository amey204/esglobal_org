# -*- coding: utf-8 -*-
# Part of custom_crm_sales. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class SaleOrderLostStage(models.Model):
    _inherit = 'sale.order'

    def _esg_mark_opportunity_lost_from_portal_decline(self):
        """When a customer declines a quotation from the portal, move its linked
        opportunity to that company's own "Client rejects" pipeline stage. Each
        company has its own cloned 19-stage CRM pipeline (see per-company
        pipelines), so the stage is always looked up dynamically by name and the
        opportunity's own sales team - never a hardcoded stage id, which would
        only ever match one company.
        """
        for order in self:
            lead = order.opportunity_id
            if lead and lead.type == 'opportunity':
                lead._esg_move_to_stage_by_name('Client rejects')


class CrmLeadLostStage(models.Model):
    _inherit = 'crm.lead'

    def _esg_move_to_stage_by_name(self, stage_name):
        """Resolve `stage_name` within this opportunity's OWN sales team (every
        company has its own stage record of the same name, isolated via native
        team_ids, consistent with the rest of this module's per-company
        pipeline design) and move the opportunity there if it isn't already.
        """
        for lead in self:
            if not lead.team_id:
                continue
            stage = self.env['crm.stage'].search([
                ('name', '=', stage_name), ('team_ids', 'in', lead.team_id.id),
            ], limit=1)
            if stage and lead.stage_id != stage:
                lead.stage_id = stage.id
