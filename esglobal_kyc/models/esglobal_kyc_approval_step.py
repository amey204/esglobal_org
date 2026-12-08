# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError


class EsglobalKycApprovalStep(models.Model):
    """One routing step of a KYC credit decision.

    Owned by this module (not by the optional ``dynamic_approval_workflow``
    engine) so that decisions stay bound to the KYC evidence version and the
    credit-threshold routing, and so that no optional module field can break
    view validation when the engine is absent.
    """
    _name = 'esglobal.kyc.approval.step'
    _description = 'KYC Approval Step'
    _order = 'sequence, id'

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise UserError(_('Approval steps are created by the KYC workflow.'))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            raise UserError(_('Approval steps are decided through KYC actions.'))
        return super().write(vals)

    request_id = fields.Many2one(
        'esglobal.kyc.request', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    role = fields.Selection([
        ('first', 'Finance / KYC Approver'),
        ('second', 'Second Approver'),
        ('third', 'Third Approver'),
    ], required=True, index=True)
    required = fields.Boolean(default=True)
    state = fields.Selection([
        ('pending', 'Pending'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
        ('cancelled', 'Cancelled'),
    ], default='pending', required=True, index=True)
    approver_user_id = fields.Many2one('res.users', string='Decided By', readonly=True)
    decision_date = fields.Datetime(readonly=True)
    decision_reason = fields.Text(readonly=True)
    basis_amount = fields.Monetary(
        currency_field='currency_id', readonly=True,
        help="Credit amount that was compared against the authority limit when "
             "this step was routed.")
    basis = fields.Selection(
        [('requested', 'Requested credit'), ('proposed', 'Proposed approved credit')],
        readonly=True)
    limit_snapshot = fields.Monetary(
        currency_field='currency_id', readonly=True,
        help="Authority limit in force when this step was routed.")
    evidence_version = fields.Integer(
        default=1, readonly=True,
        help="Evidence version this step was routed for. A decision is refused "
             "if the evidence changed since routing.")
    currency_id = fields.Many2one(related='request_id.currency_id')

    def name_get(self):
        result = []
        for step in self:
            label = _("First approval") if step.role == 'first' else _("Second approval")
            result.append((step.id, "%s / %s / %s" % (
                step.request_id.display_name, label, step.state)))
        return result
