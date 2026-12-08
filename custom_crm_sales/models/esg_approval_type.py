# -*- coding: utf-8 -*-
"""What kind of approval a request is, so the Approvals lists can say so."""
from odoo import api, fields, models

APPROVAL_TYPES = [
    ('quotation', 'Quotation'), ('kyc', 'KYC'), ('credit', 'Credit limit'),
    ('opportunity', 'Opportunity'), ('purchase', 'Purchase'), ('invoice', 'Invoice / Bill'),
    ('payment', 'Payment'), ('contact', 'Contact'), ('product', 'Product'), ('other', 'Other'),
]
_BY_MODEL = {
    'sale.order': 'quotation', 'crm.lead': 'opportunity', 'purchase.order': 'purchase',
    'account.move': 'invoice', 'account.payment': 'payment', 'res.partner': 'contact',
    'product.template': 'product', 'product.product': 'product',
}


class DynamicApprovalRequestType(models.Model):
    _inherit = 'dynamic.approval.request'

    esg_approval_type = fields.Selection(
        APPROVAL_TYPES, string='Approval Type', compute='_compute_esg_approval_type',
        store=True, index=True,
        help='KYC is the Finance verification of a customer; Credit limit is the '
             'second or third KYC level, needed when the credit asked for is above '
             'the authority limit.')

    @api.depends('res_model', 'config_id.name')
    def _compute_esg_approval_type(self):
        for request in self:
            if request.res_model == 'esglobal.kyc.request':
                name = request.config_id.name or ''
                request.esg_approval_type = 'kyc' if 'Finance' in name else 'credit'
            else:
                request.esg_approval_type = _BY_MODEL.get(request.res_model, 'other')
