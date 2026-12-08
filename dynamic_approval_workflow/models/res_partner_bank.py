from markupsafe import Markup

from odoo import api, fields, models, _
from odoo.exceptions import UserError


class ResPartnerBank(models.Model):
    _inherit = ['res.partner.bank', 'dynamic.approval.mixin',
                'mail.thread', 'mail.activity.mixin']
    _name = 'res.partner.bank'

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
    # Auto-trigger on create + re-approve on edit
    # ------------------------------------------------------------------

    def _approval_auto_trigger(self):
        return True

    def _approval_on_create_vals(self):
        return {}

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
                'This bank account has been <strong>approved</strong>.'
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
                'The approval for this bank account has been '
                '<strong>rejected</strong>.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
        )

    def _on_approval_cancelled(self, request):
        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'draft',
        })
