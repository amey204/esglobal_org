# -*- coding: utf-8 -*-
"""The KYC and credit check stage follows the KYC work.

custom_crm_sales moves the deal on its own sales events; the two that belong to
KYC are here. A quotation the client has signed while KYC is still open stops
at "KYC and credit check" rather than reading as won, and a KYC request raised
for an accepted deal puts it there too. A request raised early -- while the
deal is still at enquiry -- does not jump it forward; see not_before.
"""
from odoo import api, models


class SaleOrderKycStage(models.Model):
    _inherit = 'sale.order'

    def write(self, vals):
        res = super().write(vals)
        if vals.get('signature') or vals.get('signed_on'):
            self.filtered(lambda o: o.esg_kyc_order_stage == 'pending') \
                ._esg_stage_opportunities()._esg_advance_stage('kyc')
        return res


class KycRequestStage(models.Model):
    _inherit = 'esglobal.kyc.request'

    @api.model_create_multi
    def create(self, vals_list):
        requests = super().create(vals_list)
        Lead = self.env['crm.lead'].sudo()
        for request in requests.sudo():
            if not request.partner_id:
                continue
            leads = Lead.search([
                ('type', '=', 'opportunity'),
                ('company_id', '=', request.company_id.id),
                ('partner_id', 'child_of', request.partner_id.commercial_partner_id.id),
            ])
            leads._esg_advance_stage('kyc', not_before='won')
        return requests
