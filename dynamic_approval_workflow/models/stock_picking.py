from markupsafe import Markup

from odoo import api, fields, models, _
from odoo.exceptions import UserError


class StockPicking(models.Model):
    _inherit = ['stock.picking', 'dynamic.approval.mixin']
    _name = 'stock.picking'

    is_dyn_approval_required = fields.Boolean(
        string='Approval Required',
        compute='_compute_is_dyn_approval_required',
    )

    @api.depends('company_id', 'picking_type_id')
    def _compute_is_dyn_approval_required(self):
        for rec in self:
            config = rec._get_dyn_approval_config()
            rec.is_dyn_approval_required = bool(
                config and config.has_approval and config.line_ids
            )

    # ------------------------------------------------------------------
    # Block validation until approved
    # ------------------------------------------------------------------

    def _check_dyn_approval_done(self, action_label):
        """Raise UserError if approval is required but not yet granted."""
        for picking in self:
            if (
                picking.is_dyn_approval_required
                and picking.dyn_approval_state != 'approved'
            ):
                raise UserError(_(
                    'Transfer "%(picking)s" requires approval before '
                    '%(action)s.\n\nCurrent approval status: %(status)s.\n'
                    'Please submit for approval first.',
                    picking=picking.name,
                    action=action_label,
                    status=dict(
                        picking._fields['dyn_approval_state'].selection
                    ).get(picking.dyn_approval_state,
                          picking.dyn_approval_state),
                ))

    def button_validate(self):
        self._check_dyn_approval_done(_('validation'))
        self = self.with_context(skip_dyn_approval_check=True)
        return super().button_validate()

    # ------------------------------------------------------------------
    # Callbacks
    # ------------------------------------------------------------------

    def _on_approval_approved(self, request):
        super()._on_approval_approved(request)
        self._safe_message_post(
            request=request,
            body=Markup(
                'This transfer has been <strong>fully approved'
                '</strong> and is ready to be validated.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
        )

    def _on_approval_rejected(self, request):
        super()._on_approval_rejected(request)
        self._safe_message_post(
            request=request,
            body=Markup(
                'The approval for this transfer has been '
                '<strong>rejected</strong>.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
        )
