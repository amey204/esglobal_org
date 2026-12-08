# -*- coding: utf-8 -*-
"""Move the deal through the pipeline when the work happens.

Every event here is something the system already records -- an enquiry
registered, a quotation created, sent, signed, confirmed, an advance received.
The stage now follows them instead of waiting for someone to click it, so the
pipeline and the reports built on it say where the deal really is.

The stages each event lands in are tagged on the stage itself ("Moves Here
When"), so a pipeline that names its stages differently is configured, not
coded. Moves only ever go forward; see crm.lead._esg_advance_stage.

Imported last on purpose: it wraps action_esg_start_prequote, which other files
in this module define without calling super, so a wrapper loaded before them
would never run.
"""
from odoo import api, models


class CrmLeadStageAutomation(models.Model):
    _inherit = 'crm.lead'

    def action_esg_start_prequote(self):
        res = super().action_esg_start_prequote()
        self._esg_advance_stage('enquiry')
        return res


class SaleOrderStageAutomation(models.Model):
    _inherit = 'sale.order'

    def _esg_stage_opportunities(self):
        return self.sudo().mapped('opportunity_id')

    @api.model_create_multi
    def create(self, vals_list):
        orders = super().create(vals_list)
        orders._esg_stage_opportunities()._esg_advance_stage('quotation')
        return orders

    def write(self, vals):
        res = super().write(vals)
        if vals.get('state') == 'sent':
            self.filtered(lambda o: o.state == 'sent') \
                ._esg_stage_opportunities()._esg_advance_stage('negotiation')
        if vals.get('signature') or vals.get('signed_on'):
            self.filtered('signature')._esg_stage_opportunities()._esg_advance_stage('won')
        if vals.get('state') == 'sale' or vals.get('esg_advance_received'):
            self._esg_stage_after_confirmation()
        return res

    def _esg_stage_after_confirmation(self):
        """A confirmed order is accepted; it then waits on its advance, or is live."""
        for order in self.filtered(lambda o: o.state == 'sale' and o.opportunity_id):
            opportunity = order._esg_stage_opportunities()
            opportunity._esg_advance_stage('won')
            if order.esg_advance_required and not order.esg_advance_received:
                opportunity._esg_advance_stage('advance')
            else:
                opportunity._esg_advance_stage('order')
