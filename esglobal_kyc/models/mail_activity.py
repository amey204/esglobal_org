from odoo import api, fields, models, _
from odoo.exceptions import UserError
from .esglobal_kyc_request import _KYC_FLOW_TOKEN


class MailActivity(models.Model):
    _inherit = 'mail.activity'

    esg_kyc_request_id = fields.Many2one('esglobal.kyc.request',
        string='KYC Request', readonly=True, copy=False, index=True, ondelete='cascade')

    @api.model_create_multi
    def create(self, vals_list):
        for values in vals_list:
            if values.get('esg_kyc_request_id'):
                if self.env.context.get('esg_kyc_flow') is not _KYC_FLOW_TOKEN:
                    raise UserError(_('KYC activity links are managed by the approval workflow.'))
                request = self.env['esglobal.kyc.request'].browse(values['esg_kyc_request_id']).exists()
                if not request:
                    raise UserError(_('The KYC request no longer exists.'))
                model = values.get('res_model') or self.env['ir.model'].browse(values.get('res_model_id')).model
                targets = {('res.partner', request.partner_id.id), ('esglobal.kyc.request', request.id)}
                if request.origin_lead_id:
                    targets.add(('crm.lead', request.origin_lead_id.id))
                if (model, values.get('res_id')) not in targets:
                    raise UserError(_('A KYC activity must belong to its request, customer or originating lead.'))
        return super().create(vals_list)

    def write(self, values):
        if {'res_model', 'res_model_id', 'res_id', 'user_id'} & values.keys() and self.filtered('esg_kyc_request_id') and self.env.context.get('esg_kyc_flow') is not _KYC_FLOW_TOKEN:
            raise UserError(_('KYC review tasks cannot be moved or reassigned manually. Change the reviewer configuration and use the KYC workflow.'))
        if 'esg_kyc_request_id' in values and self.env.context.get('esg_kyc_flow') is not _KYC_FLOW_TOKEN:
            raise UserError(_('KYC activity links are managed by the approval workflow.'))
        return super().write(values)
