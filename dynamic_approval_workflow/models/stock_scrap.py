from markupsafe import Markup

from odoo import api, fields, models, _
from odoo.exceptions import UserError


class StockScrap(models.Model):
    _inherit = ['stock.scrap', 'dynamic.approval.mixin']
    _name = 'stock.scrap'

    is_dyn_approval_required = fields.Boolean(
        string='Approval Required',
        compute='_compute_is_dyn_approval_required',
    )

    @api.depends('company_id', 'product_id')
    def _compute_is_dyn_approval_required(self):
        for rec in self:
            config = rec._get_dyn_approval_config()
            rec.is_dyn_approval_required = bool(
                config and config.has_approval and config.line_ids
            )

    # ------------------------------------------------------------------
    # Block validate until approved
    # ------------------------------------------------------------------

    def action_validate(self):
        """Block validation when approval is required but not approved."""
        for rec in self:
            if (
                rec.is_dyn_approval_required
                and rec.dyn_approval_state != 'approved'
            ):
                raise UserError(_(
                    'Scrap Order "%(scrap)s" requires approval '
                    'before validation.\n\n'
                    'Current approval status: %(status)s.\n'
                    'Please submit for approval first.',
                    scrap=rec.name,
                    status=dict(
                        rec._fields['dyn_approval_state'].selection
                    ).get(rec.dyn_approval_state,
                          rec.dyn_approval_state),
                ))
        return super(
            StockScrap,
            self.with_context(skip_dyn_approval_check=True),
        ).action_validate()

    # ------------------------------------------------------------------
    # Override create to keep draft state when from MRP + config exists
    # ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        """When a scrap is created from mrp.production and an
        approval config exists for stock.scrap, prevent auto-
        validation by keeping the record in draft."""
        records = super().create(vals_list)

        # Check if any created record needs approval — if so,
        # ensure it stays in draft (not auto-done)
        for rec in records:
            if rec.is_dyn_approval_required and rec.state == 'done':
                # The scrap was auto-validated on create (e.g. from
                # MRP button_scrap). Reverse it by resetting state.
                rec.with_context(
                    skip_dyn_approval_check=True,
                ).write({'state': 'draft'})

        return records

    # ------------------------------------------------------------------
    # Callbacks
    # ------------------------------------------------------------------

    def _on_approval_approved(self, request):
        super()._on_approval_approved(request)
        self._safe_message_post(
            request=request,
            body=Markup(
                'This scrap order has been <strong>fully '
                'approved</strong> and is ready to be validated.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
        )

    def _on_approval_rejected(self, request):
        super()._on_approval_rejected(request)
        self._safe_message_post(
            request=request,
            body=Markup(
                'The approval for this scrap order has been '
                '<strong>rejected</strong>.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
        )
