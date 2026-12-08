# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class EsglobalKycDocumentType(models.Model):
    """Evidence document/component definition for KYC checklists."""
    _name = 'esglobal.kyc.document.type'
    _description = 'KYC Evidence Document Type'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(
        required=True,
        help="Stable technical code. Do not change it once data exists: "
             "checklists and tests reference codes, not names.")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    applicability = fields.Selection([
        ('all', 'All customers'),
        ('company', 'Companies only'),
        ('individual', 'Individuals only'),
    ], default='all', required=True)
    has_expiry = fields.Boolean(
        help="This evidence normally carries an expiry date.")
    defines_validity = fields.Boolean(
        help="The expiry of this evidence drives the KYC valid-until date "
             "(e.g. the trade licence).")
    component_ids = fields.Many2many(
        'esglobal.kyc.document.type', 'esg_kyc_doctype_component_rel',
        'parent_id', 'component_id',
        string='Component Types',
        help="For composite evidence: the component document types that must "
             "be uploaded as components of the composite document.")
    is_composite = fields.Boolean(compute='_compute_is_composite')
    description = fields.Text()

    @api.depends('component_ids')
    def _compute_is_composite(self):
        for rec in self:
            rec.is_composite = bool(rec.component_ids)

    @api.constrains('code')
    def _check_code_unique(self):
        for rec in self:
            if rec.code:
                dup = self.search([('code', '=', rec.code), ('id', '!=', rec.id)], limit=1)
                if dup:
                    raise ValidationError(_(
                        "Document type code '%s' is already used by '%s'.",
                        rec.code, dup.name))

    @api.constrains('component_ids')
    def _check_no_component_cycle(self):
        for rec in self:
            if rec in rec.component_ids:
                raise ValidationError(_(
                    "Document type '%s' cannot be a component of itself.", rec.name))


class EsglobalKycType(models.Model):
    """Configurable KYC type (checklist) with ordered evidence requirements."""
    _name = 'esglobal.kyc.type'
    _description = 'KYC Type'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(
        required=True,
        help="Stable technical code for this KYC type (e.g. mainland, "
             "free_zone, government, foreign). Do not rename once data exists.")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        'res.company', string='Company',
        help="Leave empty to make the type available to all companies.")
    description = fields.Text()
    requirement_ids = fields.One2many(
        'esglobal.kyc.type.requirement', 'kyc_type_id', string='Evidence Requirements')

    @api.constrains('code')
    def _check_code_unique(self):
        for rec in self:
            if rec.code:
                dup = self.search([('code', '=', rec.code), ('id', '!=', rec.id)], limit=1)
                if dup:
                    raise ValidationError(_(
                        "KYC type code '%s' is already used by '%s'.",
                        rec.code, dup.name))


class EsglobalKycTypeRequirement(models.Model):
    """Ordered requirement line: which evidence a KYC type demands."""
    _name = 'esglobal.kyc.type.requirement'
    _description = 'KYC Type Evidence Requirement'
    _order = 'sequence, id'

    kyc_type_id = fields.Many2one(
        'esglobal.kyc.type', required=True, ondelete='cascade', index=True)
    document_type_id = fields.Many2one(
        'esglobal.kyc.document.type', required=True, ondelete='restrict')
    sequence = fields.Integer(default=10)
    required = fields.Boolean(
        default=True,
        help="When unchecked the evidence is shown on the checklist as optional.")
    required_condition = fields.Selection([
        ('always', 'Always'),
        ('if_vat_registered', 'Only when registered for VAT'),
        ('if_vat_present', 'Only when the customer has a Tax ID (TRN)'),
        ('if_vat_absent', 'Only when the customer has no Tax ID (TRN)'),
    ], default='always', required=True,
        help="Conditional requiredness. Example: a free-zone VAT certificate "
             "is required only when the customer has a TRN.")

    def requirement_applies(self, partner):
        self.ensure_one()
        if not self.required:
            return False
        if self.required_condition == 'if_vat_registered':
            return bool(partner.esg_kyc_vat_registered)
        if self.required_condition == 'if_vat_present':
            return bool(partner.vat)
        if self.required_condition == 'if_vat_absent':
            return not bool(partner.vat)
        return True
