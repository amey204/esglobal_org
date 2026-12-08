from markupsafe import Markup

from odoo import api, fields, models, _
from odoo.exceptions import UserError


class StockQuant(models.Model):
    _inherit = ['stock.quant', 'dynamic.approval.mixin']
    _name = 'stock.quant'

    def _get_thread_with_access(self, thread_id, **kwargs):
        """stock.quant has no mail.thread — prevent controller crash."""
        from odoo.exceptions import AccessError
        raise AccessError('Model %s does not support mail threads.' % self._name)

    is_dyn_approval_required = fields.Boolean(
        string='Approval Required',
        compute='_compute_is_dyn_approval_required',
    )

    @api.depends('company_id', 'product_id', 'location_id')
    def _compute_is_dyn_approval_required(self):
        for rec in self:
            config = rec._get_dyn_approval_config()
            rec.is_dyn_approval_required = bool(
                config and config.has_approval and config.line_ids
            )

    # ------------------------------------------------------------------
    # Block Apply Inventory until approved
    # ------------------------------------------------------------------

    def action_apply_inventory(self):
        """Block apply when approval is required but not approved.
        Only enforced on records that match the configured domain."""
        for rec in self:
            if (
                rec.is_dyn_approval_required
                and rec.dyn_approval_state != 'approved'
            ):
                raise UserError(_(
                    'Inventory adjustment for product "%(product)s" '
                    'in location "%(location)s" requires approval '
                    'before applying.\n\n'
                    'Current approval status: %(status)s.\n'
                    'Please submit for approval first.',
                    product=rec.product_id.display_name,
                    location=rec.location_id.display_name,
                    status=dict(
                        rec._fields['dyn_approval_state'].selection
                    ).get(rec.dyn_approval_state,
                          rec.dyn_approval_state),
                ))
        return super(
            StockQuant,
            self.with_context(skip_dyn_approval_check=True),
        ).action_apply_inventory()

    # ------------------------------------------------------------------
    # Callbacks
    # ------------------------------------------------------------------

    def _on_approval_approved(self, request):
        super()._on_approval_approved(request)
        try:
            self._safe_message_post(
                request=request,
                body=Markup(
                    'Inventory adjustment for <strong>%s</strong> '
                    'at <strong>%s</strong> has been '
                    '<strong>approved</strong> and is ready to apply.'
                ) % (
                    self.product_id.display_name,
                    self.location_id.display_name,
                ),
                message_type='notification',
                subtype_xmlid='mail.mt_note',
            )
        except Exception:
            pass

    def _on_approval_rejected(self, request):
        super()._on_approval_rejected(request)
        try:
            self._safe_message_post(
                request=request,
                body=Markup(
                    'The inventory adjustment approval for '
                    '<strong>%s</strong> at <strong>%s</strong> '
                    'has been <strong>rejected</strong>.'
                ) % (
                    self.product_id.display_name,
                    self.location_id.display_name,
                ),
                message_type='notification',
                subtype_xmlid='mail.mt_note',
            )
        except Exception:
            pass

    def _on_approval_cancelled(self, request):
        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'draft',
        })
