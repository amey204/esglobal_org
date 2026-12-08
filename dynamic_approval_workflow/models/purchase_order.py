from markupsafe import Markup

from odoo import api, fields, models, _
from odoo.exceptions import UserError


class PurchaseOrder(models.Model):
    _inherit = ['purchase.order', 'dynamic.approval.mixin']
    _name = 'purchase.order'

    is_dyn_approval_required = fields.Boolean(
        string='Approval Required',
        compute='_compute_is_dyn_approval_required',
    )

    @api.depends('company_id')
    def _compute_is_dyn_approval_required(self):
        for rec in self:
            config = rec._get_dyn_approval_config()
            rec.is_dyn_approval_required = bool(config and config.has_approval and config.line_ids)

    def _check_dyn_purchase_approval(self):
        for order in self:
            if (
                order.is_dyn_approval_required
                and order.dyn_approval_state != 'approved'
            ):
                raise UserError(_(
                    'Purchase Order "%(order)s" requires approval before '
                    'sending email, confirming, approving, or creating bills.\n\nCurrent approval status: %(status)s.\n'
                    'Please submit for approval first.',
                    order=order.name,
                    status=dict(
                        order._fields['dyn_approval_state'].selection
                    ).get(order.dyn_approval_state,
                          order.dyn_approval_state),
                ))
    def button_confirm(self):
        self._check_dyn_purchase_approval()
        self = self.with_context(skip_dyn_approval_check=True)
        return super().button_confirm()

    def button_approve(self, force=False):
        self._check_dyn_purchase_approval()
        return super().button_approve(force=force)

    def action_rfq_send(self):
        self._check_dyn_purchase_approval()
        return super().action_rfq_send()

    def action_create_invoice(self):
        self._check_dyn_purchase_approval()
        return super().action_create_invoice()

    def _on_approval_approved(self, request):
        super()._on_approval_approved(request)
        self._safe_message_post(request=request, 
            body=Markup(
                'This purchase order has been <strong>fully approved'
                '</strong> and is ready to be confirmed.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
        )

    def _on_approval_rejected(self, request):
        super()._on_approval_rejected(request)
        self._safe_message_post(request=request, 
            body=Markup(
                'The approval for this purchase order has been '
                '<strong>rejected</strong>.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
        )
