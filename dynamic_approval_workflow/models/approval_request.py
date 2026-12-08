from markupsafe import Markup

from odoo import api, fields, models, _
from odoo.exceptions import UserError


class ApprovalRequest(models.Model):
    _inherit = ['approval.request', 'dynamic.approval.mixin']
    _name = 'approval.request'

    is_dyn_approval_required = fields.Boolean(
        string='Dynamic Approval Required',
        compute='_compute_is_dyn_approval_required',
    )

    @api.depends('company_id', 'category_id')
    def _compute_is_dyn_approval_required(self):
        for rec in self:
            config = rec._get_dyn_approval_config()
            rec.is_dyn_approval_required = bool(
                config and config.has_approval and config.line_ids
            )

    # ------------------------------------------------------------------
    # Block native approve / refuse until dynamic approval is done
    # ------------------------------------------------------------------

    def action_approve(self, approver=None):
        """Block native approval if dynamic approval is pending."""
        for rec in self:
            if (
                rec.is_dyn_approval_required
                and rec.dyn_approval_state != 'approved'
            ):
                raise UserError(_(
                    'Approval Request "%(request)s" requires dynamic '
                    'approval before it can be approved.\n\n'
                    'Current dynamic approval status: %(status)s.\n'
                    'Please complete the dynamic approval process first.',
                    request=rec.name,
                    status=dict(
                        rec._fields['dyn_approval_state'].selection
                    ).get(rec.dyn_approval_state,
                          rec.dyn_approval_state),
                ))
        return super().action_approve(approver=approver)

    def action_refuse(self, approver=None):
        """Block native refuse if dynamic approval is pending."""
        for rec in self:
            if (
                rec.is_dyn_approval_required
                and rec.dyn_approval_state == 'pending'
            ):
                raise UserError(_(
                    'Approval Request "%(request)s" has a pending '
                    'dynamic approval process.\n\n'
                    'Please reject it through the dynamic approval '
                    'workflow instead.',
                    request=rec.name,
                ))
        return super().action_refuse(approver=approver)

    def action_withdraw(self):
        """When withdrawing, also cancel dynamic approval."""
        for rec in self:
            if (
                rec.dyn_approval_request_id
                and rec.dyn_approval_request_id.state == 'pending'
            ):
                rec.dyn_approval_request_id.action_cancel()
                rec.with_context(**rec._approval_write_context()).write({
                    'dyn_approval_state': 'draft',
                })
        return super().action_withdraw()

    def action_draft(self):
        """When resetting to draft, also reset dynamic approval."""
        for rec in self:
            if (
                rec.dyn_approval_request_id
                and rec.dyn_approval_request_id.state == 'pending'
            ):
                rec.dyn_approval_request_id.action_cancel()
            rec.with_context(**rec._approval_write_context()).write({
                'dyn_approval_state': 'draft',
            })
        return super().action_draft()

    # ------------------------------------------------------------------
    # Native approval auto-complete
    # ------------------------------------------------------------------

    def _complete_native_approval(self):
        """After dynamic approval is fully approved, automatically
        approve all pending native approvers so request_status
        becomes 'approved'."""
        self.ensure_one()
        try:
            # Find all pending/new native approvers
            pending_approvers = self.approver_ids.filtered(
                lambda a: a.status in ('new', 'pending')
            )
            for approver in pending_approvers:
                approver.sudo().write({'status': 'approved'})

            # If no approvers exist yet, create one for current user
            if not self.approver_ids:
                self.env['approval.approver'].sudo().create({
                    'request_id': self.id,
                    'user_id': self.env.user.id,
                    'status': 'approved',
                })

            # Force recompute of request_status
            self.sudo()._compute_request_status()
        except Exception:
            # Fallback: try calling native action_approve
            try:
                self.with_context(
                    skip_dyn_approval_check=True,
                ).action_approve()
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Callbacks
    # ------------------------------------------------------------------

    def _on_approval_approved(self, request):
        super()._on_approval_approved(request)
        self._safe_message_post(
            request=request,
            body=Markup(
                'This approval request has been <strong>fully '
                'approved</strong> through the dynamic approval '
                'process.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
        )
        # Auto-approve the native approval.request flow
        self._complete_native_approval()

    def _on_approval_rejected(self, request):
        super()._on_approval_rejected(request)
        self._safe_message_post(
            request=request,
            body=Markup(
                'The dynamic approval for this request has been '
                '<strong>rejected</strong>.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
        )
        # Also refuse the native approval
        try:
            self.with_context(
                skip_dyn_approval_check=True,
            ).action_refuse()
        except Exception:
            pass

    def _on_approval_cancelled(self, request):
        super()._on_approval_cancelled(request)
