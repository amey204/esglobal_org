from markupsafe import Markup

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError


class AccountMove(models.Model):
    _inherit = ['account.move', 'dynamic.approval.mixin']
    _name = 'account.move'

    # Block edits when not in draft

    is_dyn_approval_required = fields.Boolean(
        string='Approval Required',
        compute='_compute_is_dyn_approval_required',
    )
    hide_post_button = fields.Boolean(
        compute='_compute_hide_post_button',
        readonly=True,
    )

    def action_submit_for_dyn_approval(self):
        validation_fields = [
            ('dispatch_doc_no', _("Dispatch Doc No")),
            ('dispatched_through', _("Dispatched Through")),
            ('terms_of_delivery', _("Terms of Delivery")),
        ]
        validation_fields = [
            (field_name, label)
            for field_name, label in validation_fields
            if field_name in self._fields
        ]
        for rec in self:
            if rec.move_type == 'out_invoice':
                missing = []
                for field_name, label in validation_fields:
                    if not rec[field_name]:
                        missing.append(label)

                if missing:
                    raise ValidationError(
                        _("Please fill in the following required fields before confirming:\n\n• %s")
                        % "\n• ".join(missing)
                    )

        return super().action_submit_for_dyn_approval()

    @api.depends('company_id')
    def _compute_is_dyn_approval_required(self):
        for rec in self:
            config = rec._get_dyn_approval_config()
            rec.is_dyn_approval_required = bool(config and config.has_approval and config.line_ids)

    @api.depends(
        'date',
        'auto_post',
        'state',
        'is_dyn_approval_required',
        'dyn_approval_state',
    )
    def _compute_hide_post_button(self):
        super()._compute_hide_post_button()
        for rec in self:
            rec.hide_post_button = rec.hide_post_button or bool(
                rec.is_dyn_approval_required
                and rec.dyn_approval_state != 'approved'
            )

    # ------------------------------------------------------------------
    # Block posting until approved
    # ------------------------------------------------------------------

    def action_post(self):
        for move in self:
            if (
                move.is_dyn_approval_required
                and move.dyn_approval_state != 'approved'
            ):
                raise UserError(_(
                    'Journal Entry "%(move)s" requires approval before '
                    'posting.\n\nCurrent approval status: %(status)s.\n'
                    'Please submit for approval first.',
                    move=move.name or move.ref or str(move.id),
                    status=dict(
                        move._fields['dyn_approval_state'].selection
                    ).get(move.dyn_approval_state,
                          move.dyn_approval_state),
                ))
        self = self.with_context(skip_dyn_approval_check=True)
        return super().action_post()

    # ------------------------------------------------------------------
    # Reset to Draft → triggers fresh approval
    # ------------------------------------------------------------------

    def button_draft(self):
        """Override Reset to Draft. After Odoo resets the entry to
        draft state, trigger a fresh approval process."""
        self = self.with_context(skip_dyn_approval_check=True)
        res = super().button_draft()
        for move in self:
            if not move.is_dyn_approval_required:
                continue
            config = move._get_dyn_approval_config()
            if not config or not config.has_approval or not config.line_ids:
                continue

            # Cancel any old pending request
            if (
                move.dyn_approval_request_id
                and move.dyn_approval_request_id.state == 'pending'
            ):
                move.dyn_approval_request_id.action_cancel()

            # Create new approval request
            request = self.env['dynamic.approval.request'].with_context(mail_create_nosubscribe=True, mail_create_nolog=True).create({
                'config_id': config.id,
                'res_model': move._name,
                'res_id': move.id,
                'request_user_id': self.env.user.id,
            })
            move.with_context(skip_dyn_approval_check=True, tracking_disable=True).write({
                'dyn_approval_request_id': request.id,
                'dyn_approval_state': 'pending',
            })
            try:
                with self.env.cr.savepoint():
                    request.with_context(mail_create_nosubscribe=True)._notify_current_approvers()
            except Exception:
                pass

            move._safe_message_post(
                body=Markup(
                    'Entry reset to draft — a fresh approval '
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
                'This entry has been <strong>fully approved</strong> '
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
                'The approval for this entry has been '
                '<strong>rejected</strong>.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
        )

    def _on_approval_cancelled(self, request):
        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'draft',
        })
