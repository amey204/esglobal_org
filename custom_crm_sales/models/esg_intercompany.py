# -*- coding: utf-8 -*-
# Part of custom_crm_sales. See LICENSE file for full copyright and licensing details.
"""In-house and group-company work goes straight to a Service Order.

The agreed process flow is explicit for several service lines: "In-house and
intercompany: no quotation, direct Service Order" (Manpower, Machinery Hiring,
Transportation, Camp Services), and Engineering intercompany projects "are
created directly". The enquiry type "Intercompany / in-house" existed, and the
KYC gate already exempts real group companies, but the quotation stage was still
enforced: the pre-quote checklist had to be completed and the quotation still
went through the approval cycle, which is the opposite of what was agreed.

Whether a service line works this way is master data — the "Intercompany goes
direct to order" flag on the Service Type — so each company configures its own.
"""
from odoo import _, api, fields, models


class LeadIntercompany(models.Model):
    _inherit = 'crm.lead'

    esg_is_intercompany_direct = fields.Boolean(
        string='Direct Intercompany Order', compute='_compute_esg_is_intercompany_direct',
        store=True,
        help='This enquiry is in-house or group-company work in a service line that '
             'goes straight to a Service Order, so no quotation or pre-quote checklist '
             'is required.',
    )

    @api.depends('esg_enquiry_type', 'esg_service_type_id.esg_intercompany_direct')
    def _compute_esg_is_intercompany_direct(self):
        for lead in self:
            lead.esg_is_intercompany_direct = bool(
                lead.esg_enquiry_type == 'intercompany'
                and lead.esg_service_type_id.esg_intercompany_direct)

    def _esg_assert_prequote_ready(self):
        """Let a direct intercompany enquiry raise its order without the checklist."""
        direct = self.filtered('esg_is_intercompany_direct')
        for lead in direct:
            lead._esg_assert_service_selected()
        remainder = self - direct
        if remainder:
            super(LeadIntercompany, remainder)._esg_assert_prequote_ready()
        return True

    def _prepare_opportunity_quotation_context(self):
        context = super()._prepare_opportunity_quotation_context()
        context['default_esg_is_intercompany'] = self.esg_is_intercompany_direct
        return context


class SaleOrderIntercompany(models.Model):
    _inherit = 'sale.order'

    esg_is_intercompany = fields.Boolean(
        string='Intercompany Order', copy=False,
        help='Raised directly from an in-house or group-company enquiry, without a '
             'customer quotation. Use this field in an approval rule to exclude '
             'intercompany work from the commercial approval cycle.',
    )

    @api.model_create_multi
    def create(self, vals_list):
        orders = super().create(vals_list)
        for order in orders:
            lead = order.opportunity_id
            if lead and lead.esg_is_intercompany_direct and not order.esg_is_intercompany:
                order.esg_is_intercompany = True
                order.message_post(
                    body=_('Raised directly from the in-house / group-company enquiry '
                           '%(lead)s: no customer quotation stage applies to this '
                           'service line.', lead=lead.name),
                    subtype_xmlid='mail.mt_note')
        return orders
