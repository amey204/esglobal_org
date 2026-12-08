# -*- coding: utf-8 -*-
from .esglobal_kyc_request import _KYC_FLOW_TOKEN

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError


class EsglobalKycDocument(models.Model):
    """One evidence document (or component of composite evidence).

    Attachments are privately linked to this secured record
    (``res_model``/``res_id``); there is no public/portal route and no broad
    sudo: access follows the linked record's permissions.
    """
    _name = 'esglobal.kyc.document'
    _description = 'KYC Evidence Document'
    _order = 'sequence, id'

    name = fields.Char(related='document_type_id.name', compute_sudo=False)

    request_id = fields.Many2one(
        'esglobal.kyc.request', required=True, ondelete='cascade', index=True)
    partner_id = fields.Many2one(
        related='request_id.partner_id', store=True, index=True)
    company_id = fields.Many2one(related='request_id.company_id', store=True, index=True)
    document_type_id = fields.Many2one(
        'esglobal.kyc.document.type', required=True, ondelete='restrict')
    sequence = fields.Integer(default=10)
    parent_document_id = fields.Many2one(
        'esglobal.kyc.document', string='Composite Parent',
        ondelete='cascade', index=True)
    component_ids = fields.One2many(
        'esglobal.kyc.document', 'parent_document_id', string='Components')
    attachment_ids = fields.Many2many(
        'ir.attachment', 'esg_kyc_document_attachment_rel',
        'document_id', 'attachment_id', string='Evidence Files')
    issuer = fields.Char(help="Issuing authority / issuer of the evidence.")
    reference = fields.Char(help="Document reference (never logged in chatter).")
    expiry_date = fields.Date()
    defines_validity = fields.Boolean(related='document_type_id.defines_validity')
    has_expiry = fields.Boolean(related='document_type_id.has_expiry')
    is_composite = fields.Boolean(related='document_type_id.is_composite')
    review_state = fields.Selection([
        ('pending', 'Pending review'),
        ('accepted', 'Accepted'),
        ('rejected', 'Rejected'),
    ], default='pending', required=True)
    review_note = fields.Text()

    @api.model_create_multi
    def create(self, vals_list):
        docs = super().create(vals_list)
        for doc in docs:
            doc._check_evidence_locked()
            doc._link_attachments_private()
        return docs

    def write(self, vals):
        if 'request_id' in vals or 'parent_document_id' in vals or 'document_type_id' in vals:
            self._check_evidence_locked()
        if 'review_state' in vals or 'review_note' in vals:
            self._check_can_review()
        self._check_evidence_locked()
        res = super().write(vals)
        if 'attachment_ids' in vals:
            self._link_attachments_private()
        return res

    def unlink(self):
        self._check_evidence_locked()
        return super().unlink()

    def _link_attachments_private(self):
        """Force every evidence attachment onto this secured record."""
        for doc in self:
            for att in doc.attachment_ids:
                att.check_access('read')
                if att.res_model and not (att.res_model == self._name and att.res_id == doc.id) and att.res_model not in ('esglobal.kyc.submit.line', 'esglobal.kyc.submit'):
                    raise UserError(_('Upload a new file for this evidence; an unrelated record attachment cannot be moved.'))
                if att.create_uid != self.env.user and not self.env.su and att.res_model != self._name:
                    raise UserError(_('You can only upload evidence files you own.'))
                if att.res_model != self._name or att.res_id != doc.id:
                    att.sudo().write({'res_model': self._name, 'res_id': doc.id, 'public': False, 'access_token': False})

    def _check_evidence_locked(self):
        """Submitted/approved evidence is locked: corrections go through
        reopen/revision so a valid clearance can never silently survive an
        evidence change."""
        if self.env.context.get('esg_kyc_flow') is _KYC_FLOW_TOKEN:
            return
        for doc in self:
            req = doc.request_id
            if req.state != 'draft':
                raise UserError(_(
                    "Evidence of KYC request %(ref)s is locked while it is "
                    "%(state)s.\nUse 'Reopen' (draft correction) or "
                    "'Create Revision' to change evidence, so that any existing "
                    "approval is invalidated.", ref=req.display_name, state=req.state))

    def action_accept(self):
        self._check_can_review()
        super(EsglobalKycDocument, self).write({'review_state': 'accepted'})

    def action_reject_review(self):
        self._check_can_review()
        super(EsglobalKycDocument, self).write({'review_state': 'rejected'})

    def _check_can_review(self):
        if not self.env.user.has_group('esglobal_kyc.esg_kyc_approver') and \
                not self.env.user.has_group('esglobal_kyc.esg_kyc_manager'):
            raise UserError(_("Only KYC approvers can review evidence."))


class IrAttachment(models.Model):
    _inherit = 'ir.attachment'

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('res_model') == 'esglobal.kyc.document':
                document = self.env['esglobal.kyc.document'].browse(vals.get('res_id'))
                document.check_access('write')
                document._check_evidence_locked()
                vals.update(public=False, access_token=False)
        return super().create(vals_list)

    def write(self, vals):
        self.check_access('write')
        if {'public', 'access_token', 'res_model', 'res_id'} & vals.keys() and not self.env.su:
            documents = self.env['esglobal.kyc.document'].sudo().search_count([('attachment_ids', 'in', self.ids)])
            if documents or any(attachment.res_model == 'esglobal.kyc.document' for attachment in self):
                raise UserError(_('KYC files must remain private and attached to their evidence record.'))
        self._esg_kyc_check_evidence_lock()
        return super().write(vals)

    def unlink(self):
        self.check_access('unlink')
        self._esg_kyc_check_evidence_lock()
        return super().unlink()

    def _esg_kyc_check_evidence_lock(self):
        if self.env.context.get('esg_kyc_flow') is _KYC_FLOW_TOKEN:
            return
        docs = self.env['esglobal.kyc.document'].sudo().search([
            ('attachment_ids', 'in', self.ids),
        ])
        docs._check_evidence_locked()
