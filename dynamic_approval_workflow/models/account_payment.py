from markupsafe import Markup

from odoo import api, fields, models, _
from odoo.exceptions import UserError


class AccountPayment(models.Model):
    _inherit = ['account.payment', 'dynamic.approval.mixin']
    _name = 'account.payment'

    is_dyn_approval_required = fields.Boolean(
        string='Approval Required',
        compute='_compute_is_dyn_approval_required',
    )

    def _compute_is_dyn_approval_required(self):
        for rec in self:
            config = rec._get_dyn_approval_config()
            rec.is_dyn_approval_required = bool(config and config.has_approval and config.line_ids)

    # ------------------------------------------------------------------
    # Auto-trigger on create + restrict edits when not draft
    # ------------------------------------------------------------------

    def _approval_auto_trigger(self):
        return True

    def _approval_on_create_vals(self):
        return {}


    # ------------------------------------------------------------------
    # Block posting until approved
    # ------------------------------------------------------------------

    def action_post(self):
        for payment in self:
            if (
                payment.is_dyn_approval_required
                and payment.dyn_approval_state != 'approved'
            ):
                raise UserError(_(
                    'Payment "%(payment)s" requires approval before '
                    'posting.\n\nCurrent approval status: %(status)s.',
                    payment=payment.display_name,
                    status=dict(
                        payment._fields['dyn_approval_state'].selection
                    ).get(payment.dyn_approval_state,
                          payment.dyn_approval_state),
                ))
        self = self.with_context(skip_dyn_approval_check=True)
        return super().action_post()

    # ------------------------------------------------------------------
    # Reset to Draft → triggers fresh approval
    # ------------------------------------------------------------------

    def action_draft(self):
        """Override Reset to Draft. After Odoo resets the payment to
        draft, trigger a fresh approval process."""
        self = self.with_context(skip_dyn_approval_check=True)
        res = super().action_draft()
        for payment in self:
            if not payment.is_dyn_approval_required:
                continue
            config = payment._get_dyn_approval_config()
            if not config or not config.has_approval or not config.line_ids:
                continue

            # Cancel any old pending request
            if (
                payment.dyn_approval_request_id
                and payment.dyn_approval_request_id.state == 'pending'
            ):
                payment.dyn_approval_request_id.action_cancel()

            # Create new approval request
            request = self.env['dynamic.approval.request'].with_context(mail_create_nosubscribe=True, mail_create_nolog=True).create({
                'config_id': config.id,
                'res_model': payment._name,
                'res_id': payment.id,
                'request_user_id': self.env.user.id,
            })
            payment.with_context(skip_dyn_approval_check=True, tracking_disable=True).write({
                'dyn_approval_request_id': request.id,
                'dyn_approval_state': 'pending',
            })
            try:
                with self.env.cr.savepoint():
                    request.with_context(mail_create_nosubscribe=True)._notify_current_approvers()
            except Exception:
                pass

            payment._safe_message_post(
                body=Markup(
                    'Payment reset to draft — a fresh approval '
                    'process has been triggered by '
                    '<strong>%s</strong>.'
                ) % self.env.user.name,
                message_type='notification',
                subtype_xmlid='mail.mt_note',
            )
        return res

    # ------------------------------------------------------------------
    # Callbacks
    # ------------------------------------------------------------------

    def _on_approval_approved(self, request):
        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'approved',
        })
        self._safe_message_post(request=request, 
            body=Markup(
                'This payment has been <strong>approved</strong> '
                'and is ready to be posted.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
        )

    def _on_approval_rejected(self, request):
        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'rejected',
        })
        self._safe_message_post(request=request, 
            body=Markup(
                'The approval for this payment has been '
                '<strong>rejected</strong>.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
        )

    def _on_approval_cancelled(self, request):
        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'draft',
        })
