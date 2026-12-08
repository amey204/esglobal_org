# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError


class EsglobalKycSubmit(models.TransientModel):
    """KYC submission wizard: checklist-driven evidence upload."""
    _name = 'esglobal.kyc.submit'
    _description = 'Submit KYC'

    partner_id = fields.Many2one('res.partner', string='Customer', required=True)
    company_id = fields.Many2one('res.company', required=True,
                                 default=lambda self: self.env.company)
    origin_lead_id = fields.Many2one('crm.lead', string='Origin Lead')
    kyc_type_id = fields.Many2one('esglobal.kyc.type', string='KYC Type', required=True)
    currency_id = fields.Many2one(
        'res.currency', required=True,
        default=lambda self: self.env.company.currency_id)
    requested_credit = fields.Monetary(currency_field='currency_id')
    line_ids = fields.One2many(
        'esglobal.kyc.submit.line', 'wizard_id', string='Evidence Checklist')

    @api.onchange('kyc_type_id', 'partner_id')
    def _onchange_kyc_type_id(self):
        lines = [fields.Command.clear()]
        if self.kyc_type_id:
            for req_line in self.kyc_type_id.requirement_ids.sorted('sequence'):
                doc_type = req_line.document_type_id
                lines.append(fields.Command.create({
                    'document_type_id': doc_type.id,
                    'sequence': req_line.sequence,
                    'required': req_line.required and req_line.requirement_applies(self.partner_id),
                }))
                for comp in doc_type.component_ids:
                    lines.append(fields.Command.create({
                        'document_type_id': comp.id,
                        'sequence': req_line.sequence,
                        'is_component': True,
                        'parent_document_type_id': doc_type.id,
                    }))
        self.line_ids = lines

    def _save_request(self, submit=True):
        self.ensure_one()
        Request = self.env['esglobal.kyc.request']
        partner = self.partner_id._esg_kyc_request_partner()
        vals = {
            'partner_id': partner.id,
            'company_id': self.company_id.id,
            'origin_lead_id': self.origin_lead_id.id,
            'kyc_type_id': self.kyc_type_id.id,
            'currency_id': self.currency_id.id,
            'requested_credit': self.requested_credit,
        }
        # Re-use this customer's own draft rather than starting another one.
        # The wizard can be opened repeatedly - abandoned halfway, reopened from
        # the lead the next day - and each visit used to leave a fresh draft
        # behind, so a customer collected a pile of empty requests and the
        # approvers could not tell which one was real.
        request = Request.search([
            ('partner_id', '=', partner.id),
            ('company_id', '=', self.company_id.id),
            ('state', '=', 'draft'),
        ], order='id desc', limit=1)
        if request:
            request.write(vals)
            request.document_ids.unlink()
        else:
            request = Request.create(vals)
        parent_by_type = {}
        for line in self.line_ids:
            vals = {
                'request_id': request.id,
                'document_type_id': line.document_type_id.id,
                'issuer': line.issuer,
                'reference': line.reference,
                'expiry_date': line.expiry_date,
                'attachment_ids': [fields.Command.set(line.attachment_ids.ids)],
            }
            if line.is_component:
                parent = parent_by_type.get(line.parent_document_type_id.id)
                if parent:
                    vals['parent_document_id'] = parent.id
            doc = self.env['esglobal.kyc.document'].create(vals)
            if not line.is_component:
                parent_by_type[line.document_type_id.id] = doc
        if submit:
            request.action_submit()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'esglobal.kyc.request',
            'res_id': request.id,
            'view_mode': 'form',
        }

    def action_submit(self):
        return self._save_request(submit=True)

    def action_save_draft(self):
        return self._save_request(submit=False)


class EsglobalKycSubmitLine(models.TransientModel):
    _name = 'esglobal.kyc.submit.line'
    _description = 'KYC Submission Evidence Line'
    _order = 'sequence, id'

    wizard_id = fields.Many2one(
        'esglobal.kyc.submit', required=True, ondelete='cascade')
    document_type_id = fields.Many2one(
        'esglobal.kyc.document.type', required=True, string='Evidence')
    sequence = fields.Integer(default=10)
    required = fields.Boolean(default=False)
    is_component = fields.Boolean(default=False)
    parent_document_type_id = fields.Many2one(
        'esglobal.kyc.document.type', string='Composite Parent')
    attachment_ids = fields.Many2many(
        'ir.attachment', 'esg_kyc_submit_line_attachment_rel', string='Files')
    issuer = fields.Char()
    reference = fields.Char()
    expiry_date = fields.Date()
    has_expiry = fields.Boolean(related='document_type_id.has_expiry')
    is_composite = fields.Boolean(related='document_type_id.is_composite')
