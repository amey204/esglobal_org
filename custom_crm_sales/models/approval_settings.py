# -*- coding: utf-8 -*-
"""The prototype's "Approvals, limits & KYC" configuration window.

Everything this screen gathers existed, but scattered: the KYC toggles and
approvers on res.company, the value bands as one dynamic.approval.config record
per band per company (six rows each, edited in a generic list), and the margin
policy on each service type. Nobody could see a company's approval rules in one
place, which is how three companies came to have no bands at all and how every
company ended up with a duplicate "margin exception" set that filters on
nothing.

Two settings the prototype defines did not exist at all and are added here: the
approval BASIS (ES Global Manpower's own matrix says every quotation and every
revision goes to the GM with no threshold, while the other companies work by
value band) and the credit-limit BASIS (one limit per company, or a limit per
service line -- a client approved for AED 500,000 of manpower is not thereby
approved for AED 2,000,000 of equipment).
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class ServiceLineCreditLimit(models.Model):
    _name = 'esg.crm.credit.limit'
    _description = 'Credit Limit per Service Line'
    _order = 'company_id, service_line_id'

    company_id = fields.Many2one(
        'res.company', required=True, ondelete='cascade', index=True,
        default=lambda self: self.env.company)
    service_line_id = fields.Many2one(
        'esg.crm.service.line', string='Service Line', required=True,
        ondelete='cascade')
    currency_id = fields.Many2one(related='company_id.currency_id', readonly=True)
    limit_amount = fields.Monetary(
        string='Default Limit', currency_field='currency_id',
        help='The limit a customer carries for this service line unless '
             'finance sets a different one on the customer.')
    approver_id = fields.Many2one(
        'res.users', string='Approved By',
        help='Who signs the limit off for this service line.')
    above_limit_approver_id = fields.Many2one(
        'res.users', string='Above the Limit',
        help='Who is asked when an order would take the customer past this '
             'limit. Leave empty to block instead of escalating.')

    _unique_line = models.Constraint(
        'UNIQUE(company_id, service_line_id)',
        'One credit limit per service line in each company.')

    @api.constrains('service_line_id', 'company_id')
    def _check_line_belongs_to_company(self):
        for row in self:
            companies = row.service_line_id.company_ids
            if companies and row.company_id not in companies:
                raise ValidationError(_(
                    '"%(line)s" is not a service line of %(company)s.',
                    line=row.service_line_id.display_name,
                    company=row.company_id.display_name))


class ApprovalSettingsCompany(models.Model):
    _inherit = 'res.company'

    esg_revert_approval_required = fields.Boolean(
        string='Approval to Reverse a Conversion', default=True,
        help='On: turning an opportunity back into a lead needs an approval '
             'through the approval matrix. A conversion moves the record between '
             'pipelines and changes its reporting, and anything quoted against it '
             'stops making sense, so reversing one is a decision somebody should '
             'be answerable for. Off: anyone who can edit the record can reverse '
             'it silently.')

    esg_approval_basis = fields.Selection(
        [('band', 'By order value band'), ('every', 'Every quotation and every revision')],
        string='Approval Basis', default='band', required=True,
        help='ES Global Manpower\'s own approval matrix says every quotation '
             'and every revision goes to the General Manager with no '
             'threshold. The other companies approve by order value band. '
             'Set per company.')
    esg_credit_limit_basis = fields.Selection(
        [('company', 'One limit per company'), ('line', 'Limit per service line')],
        string='Credit Limit Basis', default='company', required=True)
    esg_default_credit_limit = fields.Monetary(
        string='Default Credit Limit', currency_field='currency_id',
        help='Applied when finance has not set a limit on the customer.')
    esg_credit_limit_ids = fields.One2many(
        'esg.crm.credit.limit', 'company_id', string='Service Line Limits')
    esg_approval_band_ids = fields.One2many(
        'dynamic.approval.config', 'company_id', string='Order Value Bands',
        domain=[('model_id.model', '=', 'sale.order')],
        help='Bands are read in order; the first band containing the order '
             'value decides who approves it.')
    esg_service_type_count = fields.Integer(compute='_compute_esg_service_type_count')

    def _compute_esg_service_type_count(self):
        ServiceType = self.env['esg.crm.service.type']
        for company in self:
            company.esg_service_type_count = ServiceType.search_count(
                company._esg_service_type_domain())

    def _esg_service_type_domain(self):
        """Service types this company sells, reached through its service lines.

        A service type has no company of its own -- it belongs to a line, and
        the line names its companies -- so the margin policy is opened filtered
        rather than embedded in this form.
        """
        self.ensure_one()
        return ['|', ('service_line.company_ids', '=', False),
                ('service_line.company_ids', 'in', self.ids)]

    def action_esg_open_margin_policy(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Margin policy — %s', self.display_name),
            'res_model': 'esg.crm.service.type',
            'view_mode': 'list,form',
            'domain': self._esg_service_type_domain(),
            'context': {'create': False},
        }

    def action_esg_apply_approval_basis(self):
        """Make the basis real in the approval engine.

        The engine matches on value bands, so "every quotation" is expressed as
        one unbounded band to the company's approver. Rewriting the bands is
        done on an explicit press rather than silently on save: approval rules
        are not something to change as a side effect of ticking a radio.
        """
        self.ensure_one()
        self.check_access('write')
        if self.esg_approval_basis != 'every':
            raise UserError(_(
                'This button collapses the bands to a single rule for "Every '
                'quotation and every revision". Switch the basis first, or '
                'edit the bands directly.'))
        approver = self.esg_kyc_primary_approver_id
        if not approver:
            raise UserError(_(
                'Set the approver for %s first; the single rule needs somebody '
                'to sign it.', self.display_name))
        model = self.env['ir.model']._get('sale.order')
        bands = self.esg_approval_band_ids
        keep = bands[:1]
        (bands - keep).write({'active': False})
        values = {
            'name': _('Every quotation - %s', self.display_name),
            'model_id': model.id, 'company_id': self.id, 'active': True,
            'config_type': 'approval', 'esg_amount_field': 'amount_untaxed',
            'esg_amount_min': 0.0, 'esg_amount_max': 0.0, 'record_domain': '[]',
            'line_ids': [(5, 0, 0), (0, 0, {
                'sequence': 10, 'name': _('Approver'),
                'approver_ids': [(6, 0, approver.ids)], 'approval_type': 'any'})],
        }
        if keep:
            keep.write(values)
        else:
            self.env['dynamic.approval.config'].create(values)
        return True
