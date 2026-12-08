from markupsafe import Markup

from odoo import api, fields, models, _


class UomUom(models.Model):
    _inherit = ['uom.uom', 'dynamic.approval.mixin',
                'mail.thread', 'mail.activity.mixin']
    _name = 'uom.uom'
    _mail_post_access = 'read'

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

    def _approval_auto_trigger(self):
        return True

    def _approval_on_create_vals(self):
        return {'active': False}

    # ------------------------------------------------------------------
    # Suppress all email sending from this model
    # ------------------------------------------------------------------

    def _notify_thread(self, message, msg_vals=False, **kwargs):
        """Override to suppress all email/inbox notifications
        from UoM records. Chatter logs are kept but no emails
        or push notifications are sent."""
        return []

    # ------------------------------------------------------------------
    # Callbacks — log only, no emails
    # ------------------------------------------------------------------

    def _on_approval_approved(self, request):
        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'approved',
            'active': True,
        })
        self.message_post(
            body=Markup(
                'This UoM has been <strong>approved</strong> '
                'and is now active.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_note',
        )

    def _on_approval_rejected(self, request):
        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'rejected',
            'active': False,
        })
        self.message_post(
            body=Markup(
                'The approval for this UoM has been '
                '<strong>rejected</strong>. It remains inactive.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_note',
        )

    def _on_approval_cancelled(self, request):
        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'draft',
            'active': False,
        })
