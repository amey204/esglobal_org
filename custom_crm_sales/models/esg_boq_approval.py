# -*- coding: utf-8 -*-
"""Recording a below-margin approval, and sending a BOQ back for revision.

Both are wizards rather than inline fields for the same reason: the reason text
is the point. A readonly field on the form would need a separate save and could
be left blank; a wizard cannot be completed without it.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError

APPROVER_GROUP = 'sales_team.group_sale_manager'


class EsgBoqMarginApproval(models.TransientModel):
    _name = 'esg.boq.margin.approval'
    _description = 'Approve a Below-Margin Service Price'

    product_tmpl_id = fields.Many2one(
        'product.template', string='Service', required=True, readonly=True)
    currency_id = fields.Many2one(related='product_tmpl_id.currency_id', readonly=True)
    esg_client_rate = fields.Monetary(
        related='product_tmpl_id.esg_client_rate', string='Client Rate', readonly=True)
    margin_percent = fields.Float(
        related='product_tmpl_id.esg_client_margin_percent', string='Margin %', readonly=True)
    margin_min_percent = fields.Float(
        related='product_tmpl_id.esg_margin_policy_min', string='Minimum Margin %', readonly=True)
    shortfall = fields.Float(
        string='Shortfall (pp)', compute='_compute_shortfall', digits=(16, 2),
        help='How far below the band this price sits, in percentage points.')
    reason = fields.Text(
        string='Reason', required=True,
        help='Why this price is acceptable below the band - a strategic account, '
             'a loss leader into a larger scope, a one-off volume. This is kept '
             'on the service and in its message history.')

    @api.depends('margin_percent', 'margin_min_percent')
    def _compute_shortfall(self):
        for wizard in self:
            wizard.shortfall = wizard.margin_min_percent - wizard.margin_percent

    def action_approve(self):
        self.ensure_one()
        if not self.env.user.has_group(APPROVER_GROUP):
            raise UserError(_(
                'Only the commercial team can approve a price below the margin '
                'band. Ask a Sales Manager to approve this service.'))
        product = self.product_tmpl_id
        if product.esg_margin_policy_ok:
            raise UserError(_(
                '"%s" is now within the margin band, so it needs no approval.',
                product.display_name))
        reason = (self.reason or '').strip()
        if not reason:
            raise UserError(_('Record why this price is acceptable.'))
        product.sudo().write({
            'esg_margin_approved': True,
            'esg_margin_approved_by': self.env.user.id,
            'esg_margin_approved_on': fields.Datetime.now(),
            'esg_margin_approval_reason': reason,
            'esg_margin_approval_margin': product.esg_client_margin_percent,
        })
        product.message_post(body=_(
            'Below-margin price approved by the commercial team (%(user)s). '
            'Margin %(got).2f%% against a minimum of %(min).2f%%.<br/>Reason: %(reason)s',
            user=self.env.user.display_name,
            got=product.esg_client_margin_percent,
            min=product.esg_margin_policy_min,
            reason=reason))
        return {'type': 'ir.actions.act_window_close'}


class EsgBoqRevise(models.TransientModel):
    _name = 'esg.boq.revise'
    _description = 'Send a BOQ Back for Revision'

    product_tmpl_id = fields.Many2one(
        'product.template', string='Service', required=True, readonly=True)
    reason = fields.Text(
        string='Reason', required=True,
        help='What no longer holds - an expired vendor rate, a changed scope, a '
             'wage revision.')
    clear_approval = fields.Boolean(
        string='Also withdraw the below-margin approval', default=True,
        help='On by default: an approval was given for a particular price, so '
             'revising the costing normally retires it too.')

    def action_revise(self):
        self.ensure_one()
        product = self.product_tmpl_id
        product.check_access('write')
        reason = (self.reason or '').strip()
        if not reason:
            raise UserError(_('Record why this BOQ needs revising.'))
        values = {'esg_boq_state': 'revise', 'esg_boq_revise_reason': reason}
        if self.clear_approval and product.esg_margin_approved:
            # Clearing the fields is right - the approval was for a price that
            # is being withdrawn - but it must not take the record with it.
            product.message_post(body=_(
                'Below-margin approval withdrawn. It was given by %(user)s on '
                '%(when)s at %(margin).2f%% margin, for this reason: %(why)s',
                user=product.esg_margin_approved_by.display_name or '-',
                when=product.esg_margin_approved_on or '-',
                margin=product.esg_margin_approval_margin,
                why=product.esg_margin_approval_reason or '-'))
        if self.clear_approval:
            values.update({
                'esg_margin_approved': False,
                'esg_margin_approved_by': False,
                'esg_margin_approved_on': False,
                'esg_margin_approval_reason': False,
                'esg_margin_approval_margin': 0.0,
            })
        product.with_context(esg_skip_boq_state=True).write(values)
        product.message_post(body=_('BOQ sent back for revision: %s', reason))
        return {'type': 'ir.actions.act_window_close'}


class EsgLeadMarginApproval(models.TransientModel):
    """The same below-margin decision, taken on a deal rather than a service.

    A deal is priced from its own BOQ, so a rate outside the band can be
    reached there without any one service being outside it. The reason is
    still the point, so it is still a wizard.
    """
    _name = 'esg.lead.margin.approval'
    _description = 'Approve a Below-Band Deal Rate'

    lead_id = fields.Many2one('crm.lead', string='Opportunity', required=True, readonly=True)
    currency_id = fields.Many2one(related='lead_id.esg_boq_currency_id', readonly=True)
    client_rate = fields.Monetary(
        related='lead_id.esg_boq_client_rate', string='Client Rate', readonly=True)
    margin_percent = fields.Float(
        related='lead_id.esg_boq_margin_on_client_rate', string='Margin %', readonly=True)
    policy_verdict = fields.Char(
        related='lead_id.esg_margin_policy_verdict', string='Policy', readonly=True)
    reason = fields.Text(
        string='Reason', required=True,
        help='Why this rate is acceptable outside the band. It is kept on the '
             'opportunity and in its message history.')

    def action_approve(self):
        self.ensure_one()
        if not self.env.user.has_group(APPROVER_GROUP):
            raise UserError(_(
                'Only the commercial team can approve a rate outside the margin '
                'band. Ask a Sales Manager to approve this deal.'))
        reason = (self.reason or '').strip()
        if not reason:
            raise UserError(_('Record why this rate is acceptable.'))
        lead = self.lead_id
        if lead.esg_rate_approval_state != 'pending':
            raise UserError(_('This rate is not waiting for approval.'))
        lead.sudo().write({
            'esg_rate_approval_state': 'approved',
            'esg_rate_approval_reason': reason,
        })
        lead.message_post(body=_(
            'Rate approved at margin %(margin).2f%% · %(verdict)s. Reason: %(reason)s',
            margin=lead.esg_boq_margin_on_client_rate,
            verdict=lead.esg_margin_policy_verdict, reason=reason))
        return {'type': 'ir.actions.act_window_close'}
