from markupsafe import Markup

from odoo import api, fields, models, _
from odoo.exceptions import UserError


class MrpProduction(models.Model):
    _inherit = ['mrp.production', 'dynamic.approval.mixin']
    _name = 'mrp.production'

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
    # Block ALL actions unless approved
    # ------------------------------------------------------------------

    def _check_dyn_approved(self, action_label=''):
        """Raise UserError if any record requires approval but
        is not yet approved. Skipped via context flag."""
        if self.env.context.get('skip_dyn_approval_check'):
            return
        for rec in self:
            if (
                rec.is_dyn_approval_required
                and rec.dyn_approval_state != 'approved'
            ):
                raise UserError(_(
                    'Manufacturing Order "%(mo)s" requires approval '
                    'before %(action)s.\n\n'
                    'Current approval status: %(status)s.\n'
                    'Please submit for approval first.',
                    mo=rec.name,
                    action=action_label or _('this action'),
                    status=dict(
                        rec._fields['dyn_approval_state'].selection
                    ).get(rec.dyn_approval_state,
                          rec.dyn_approval_state),
                ))

    def action_confirm(self):
        self._check_dyn_approved(_('confirmation'))
        return super(
            MrpProduction,
            self.with_context(skip_dyn_approval_check=True),
        ).action_confirm()

    def button_mark_done(self):
        self._check_dyn_approved(_('marking as done'))
        return super(
            MrpProduction,
            self.with_context(skip_dyn_approval_check=True),
        ).button_mark_done()

    def button_plan(self):
        self._check_dyn_approved(_('planning'))
        return super(
            MrpProduction,
            self.with_context(skip_dyn_approval_check=True),
        ).button_plan()

    def action_assign(self):
        self._check_dyn_approved(_('checking availability'))
        return super(
            MrpProduction,
            self.with_context(skip_dyn_approval_check=True),
        ).action_assign()

    def button_unplan(self):
        self._check_dyn_approved(_('unplanning'))
        return super(
            MrpProduction,
            self.with_context(skip_dyn_approval_check=True),
        ).button_unplan()

    def action_cancel(self):
        self._check_dyn_approved(_('cancellation'))
        return super(
            MrpProduction,
            self.with_context(skip_dyn_approval_check=True),
        ).action_cancel()

    def button_scrap(self):
        """Allow scrap creation from MRP — the scrap order itself
        will require approval via stock.scrap approval config."""
        return super(
            MrpProduction,
            self.with_context(skip_dyn_approval_check=True),
        ).button_scrap()

    def action_toggle_is_locked(self):
        self._check_dyn_approved(_('unlocking'))
        return super(
            MrpProduction,
            self.with_context(skip_dyn_approval_check=True),
        ).action_toggle_is_locked()

    # ------------------------------------------------------------------
    # Callbacks
    # ------------------------------------------------------------------

    def _on_approval_approved(self, request):
        super()._on_approval_approved(request)
        self._safe_message_post(
            request=request,
            body=Markup(
                'This manufacturing order has been <strong>fully '
                'approved</strong> and is ready to be confirmed.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
        )

    def _on_approval_rejected(self, request):
        super()._on_approval_rejected(request)
        self._safe_message_post(
            request=request,
            body=Markup(
                'The approval for this manufacturing order has '
                'been <strong>rejected</strong>.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
        )
