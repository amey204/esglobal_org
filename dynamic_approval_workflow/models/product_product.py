from markupsafe import Markup

from odoo import api, fields, models, _
from odoo.exceptions import UserError


class ProductProduct(models.Model):
    _inherit = ['product.product', 'dynamic.approval.mixin']
    _name = 'product.product'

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

    def _get_dyn_ui_context_keys(self):
        """Product variant form inherits from product template form,
        so accept both context keys."""
        return [
            'dyn_from_ui_product_product',
            'dyn_from_ui_product_template',
        ]

    def _approval_auto_trigger(self):
        return False

    def _approval_on_create_vals(self):
        return {'active': False}

    # ------------------------------------------------------------------
    # Block unarchive if not approved
    # ------------------------------------------------------------------

    def write(self, vals):
        if self.env.context.get('skip_dyn_approval_check'):
            return super().write(vals)

        if vals.get('active', None) is True:
            for rec in self:
                if (
                    rec.is_dyn_approval_required
                    and rec.dyn_approval_state != 'approved'
                ):
                    raise UserError(_(
                        'Product variant "%(product)s" cannot be '
                        'unarchived because it has not been '
                        'approved yet.\n\n'
                        'Current approval status: %(status)s.',
                        product=rec.display_name,
                        status=dict(
                            rec._fields['dyn_approval_state'].selection
                        ).get(rec.dyn_approval_state,
                              rec.dyn_approval_state),
                    ))
        return super().write(vals)

    def action_unarchive(self):
        for rec in self:
            if (
                rec.is_dyn_approval_required
                and rec.dyn_approval_state != 'approved'
            ):
                raise UserError(_(
                    'Product variant "%(product)s" cannot be '
                    'unarchived because it has not been '
                    'approved yet.\n\n'
                    'Current approval status: %(status)s.',
                    product=rec.display_name,
                    status=dict(
                        rec._fields['dyn_approval_state'].selection
                    ).get(rec.dyn_approval_state,
                          rec.dyn_approval_state),
                ))
        return super().action_unarchive()

    # ------------------------------------------------------------------
    # Reset to draft → archive the product variant
    # ------------------------------------------------------------------

    def action_dyn_reset_to_draft(self):
        """Reset approval and archive the variant so it can be
        edited safely while inactive."""
        self.ensure_one()
        if self.dyn_approval_state not in ('approved', 'pending', 'rejected'):
            raise UserError(_(
                'Only approved, pending, or rejected records can '
                'be reset to draft.'
            ))
        if (
            self.dyn_approval_request_id
            and self.dyn_approval_request_id.state == 'pending'
        ):
            self.dyn_approval_request_id.write({'state': 'cancelled'})

        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'draft',
            'active': False,
        })
        self._safe_message_post(
            body=_('Approval reset to draft by %s. '
                   'Product variant is now archived and editable.')
            % self.env.user.name,
            message_type='notification',
            subtype_xmlid='mail.mt_note',
        )

    # ------------------------------------------------------------------
    # Callbacks
    # ------------------------------------------------------------------

    def _on_approval_approved(self, request):
        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'approved',
            'active': True,
        })
        self._safe_message_post(
            request=request,
            body=Markup(
                'This product variant has been <strong>approved'
                '</strong> and is now active.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
        )

    def _on_approval_rejected(self, request):
        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'rejected',
            'active': False,
        })
        self._safe_message_post(
            request=request,
            body=Markup(
                'The approval for this product variant has been '
                '<strong>rejected</strong>. It remains inactive.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
        )

    def _on_approval_cancelled(self, request):
        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'draft',
            'active': False,
        })
