from markupsafe import Markup

from odoo import api, fields, models, _
from odoo.exceptions import UserError


class BudgetAnalytic(models.Model):
    _inherit = ['budget.analytic', 'dynamic.approval.mixin']
    _name = 'budget.analytic'

    is_dyn_approval_required = fields.Boolean(
        string='Approval Required',
        compute='_compute_is_dyn_approval_required',
    )

    def _compute_is_dyn_approval_required(self):
        for rec in self:
            config = rec._get_dyn_approval_config()
            rec.is_dyn_approval_required = bool(
                config and config.has_approval and config.line_ids
            )

    # ------------------------------------------------------------------
    # Auto-trigger on create + block edits when approved
    # ------------------------------------------------------------------

    def _approval_auto_trigger(self):
        return True

    def _approval_on_create_vals(self):
        return {}

    # ------------------------------------------------------------------
    # Block edits when approval state is not draft
    # ------------------------------------------------------------------

    def write(self, vals):
        """Block edits on budget records unless approval state is
        draft. Approval-internal writes are always allowed."""
        if self.env.context.get('skip_dyn_approval_check'):
            return super().write(vals)

        for rec in self:
            if (
                rec.is_dyn_approval_required
                and rec.dyn_approval_state != 'draft'
            ):
                raise UserError(_(
                    'Budget "%(budget)s" cannot be edited because '
                    'its approval status is "%(status)s".\n\n'
                    'Use "Reset to Draft" to make changes.',
                    budget=rec.display_name,
                    status=dict(
                        rec._fields['dyn_approval_state'].selection
                    ).get(rec.dyn_approval_state,
                          rec.dyn_approval_state),
                ))
        return super().write(vals)

    # ------------------------------------------------------------------
    # Block confirm / draft when pending
    # ------------------------------------------------------------------

    def action_budget_confirm(self):
        """Block confirm when approval is pending."""
        for rec in self:
            if (
                rec.is_dyn_approval_required
                and rec.dyn_approval_state == 'pending'
            ):
                raise UserError(_(
                    'Budget "%(budget)s" is pending approval and '
                    'cannot be confirmed.\n\n'
                    'Please wait for the approval process to complete.',
                    budget=rec.display_name,
                ))
        return super().action_budget_confirm()

    def action_budget_draft(self):
        """Block when pending. When approved, reset and trigger
        re-approval."""
        for rec in self:
            if (
                rec.is_dyn_approval_required
                and rec.dyn_approval_state == 'pending'
            ):
                raise UserError(_(
                    'Budget "%(budget)s" is pending approval and '
                    'cannot be reset to draft.\n\n'
                    'Please wait for the approval process to '
                    'complete, or cancel the approval request first.',
                    budget=rec.display_name,
                ))

        # Check which records were approved before the reset
        was_approved = {
            rec.id: rec.dyn_approval_state == 'approved'
            for rec in self
        }

        self_ctx = self.with_context(skip_dyn_approval_check=True)
        res = super(BudgetAnalytic, self_ctx).action_budget_draft()

        # Trigger re-approval for records that were approved
        for rec in self:
            if not was_approved.get(rec.id):
                continue
            if not rec.is_dyn_approval_required:
                continue
            config = rec._get_dyn_approval_config()
            if not config or not config.has_approval or not config.line_ids:
                continue

            # Cancel any old pending request
            if (
                rec.dyn_approval_request_id
                and rec.dyn_approval_request_id.state == 'pending'
            ):
                rec.dyn_approval_request_id.action_cancel()

            # Create new approval request
            request = self.env['dynamic.approval.request'].with_context(
                mail_create_nosubscribe=True,
                mail_create_nolog=True,
            ).create({
                'config_id': config.id,
                'res_model': rec._name,
                'res_id': rec.id,
                'request_user_id': self.env.user.id,
            })
            rec.with_context(**rec._approval_write_context()).write({
                'dyn_approval_request_id': request.id,
                'dyn_approval_state': 'pending',
            })
            try:
                with self.env.cr.savepoint():
                    request._notify_current_approvers()
            except Exception:
                pass

            rec._safe_message_post(
                body=Markup(
                    'Budget reset to draft — a fresh approval '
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
        self._safe_message_post(
            request=request,
            body=Markup(
                'This budget has been <strong>approved</strong>.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
        )

    def _on_approval_rejected(self, request):
        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'rejected',
        })
        self._safe_message_post(
            request=request,
            body=Markup(
                'The approval for this budget has been '
                '<strong>rejected</strong>.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
        )

    def _on_approval_cancelled(self, request):
        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'draft',
        })
