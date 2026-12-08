from markupsafe import Markup

from odoo import api, fields, models, _
from odoo.exceptions import UserError


class MrpBom(models.Model):
    _inherit = ['mrp.bom', 'dynamic.approval.mixin']
    _name = 'mrp.bom'

    is_dyn_approval_required = fields.Boolean(
        string='Approval Required',
        compute='_compute_is_dyn_approval_required',
    )

    def _compute_is_dyn_approval_required(self):
        for rec in self:
            config = rec._get_dyn_approval_config()
            rec.is_dyn_approval_required = bool(config and config.has_approval and config.line_ids)

    # ------------------------------------------------------------------
    # Auto-trigger on create + archive + block edits
    # ------------------------------------------------------------------

    def _approval_auto_trigger(self):
        return True

    def _approval_on_create_vals(self):
        return {'active': False}


    # ------------------------------------------------------------------
    # Reset Approval → archive + set to draft (editable)
    # ------------------------------------------------------------------

    def action_reset_approval(self):
        """Reset approval to draft and archive the BOM so it can
        be edited. After editing, click Submit for Approval."""
        self.ensure_one()
        if self.dyn_approval_state not in ('approved', 'rejected'):
            raise UserError(_(
                'Only approved or rejected BOMs can be reset.'
            ))

        # Cancel any old pending request
        if (
            self.dyn_approval_request_id
            and self.dyn_approval_request_id.state == 'pending'
        ):
            self.dyn_approval_request_id.action_cancel()

        try:
            self._safe_message_post(
                body=Markup(
                    'Approval reset — BOM is now archived and '
                    'editable. Reset by <strong>%s</strong>. '
                    'Click "Submit for Approval" when done editing.'
                ) % self.env.user.name,
                message_type='notification',
                subtype_xmlid='mail.mt_note',
            )
        except Exception:
            pass

        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'draft',
            'active': False,
        })

        return True

    # ------------------------------------------------------------------
    # Submit for Approval (after editing in draft)
    # ------------------------------------------------------------------

    def action_submit_bom_approval(self):
        """Submit the BOM for approval after editing."""
        self.ensure_one()
        if self.dyn_approval_state != 'draft':
            raise UserError(_(
                'Only draft BOMs can be submitted for approval.'
            ))
        return self.action_submit_for_dyn_approval()

    # ------------------------------------------------------------------
    # Callbacks
    # ------------------------------------------------------------------

    def _on_approval_approved(self, request):
        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'approved',
            'active': True,
        })
        try:
            self._safe_message_post(request=request, 
                body=Markup(
                    'This BOM has been <strong>approved</strong> '
                    'and is now active.'
                ),
                message_type='notification',
                subtype_xmlid='mail.mt_comment',
            )
        except Exception:
            pass

    def _on_approval_rejected(self, request):
        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'rejected',
            'active': False,
        })

    def _on_approval_cancelled(self, request):
        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'draft',
            'active': False,
        })
