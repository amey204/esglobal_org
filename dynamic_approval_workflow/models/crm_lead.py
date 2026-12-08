from markupsafe import Markup

from odoo import api, fields, models, _
from odoo.exceptions import UserError


class CrmLead(models.Model):
    _inherit = ['crm.lead', 'dynamic.approval.mixin']
    _name = 'crm.lead'

    is_dyn_approval_required = fields.Boolean(
        string='Approval Required',
        compute='_compute_is_dyn_approval_required',
    )
    dyn_hide_crm_buttons = fields.Boolean(
        string='Hide CRM Action Buttons',
        compute='_compute_dyn_hide_crm_buttons',
    )

    @api.depends('company_id')
    def _compute_is_dyn_approval_required(self):
        for rec in self:
            config = rec._get_dyn_approval_config()
            rec.is_dyn_approval_required = bool(
                config and config.has_approval and config.line_ids
            )

    @api.depends('is_dyn_approval_required', 'dyn_approval_state')
    def _compute_dyn_hide_crm_buttons(self):
        for rec in self:
            rec.dyn_hide_crm_buttons = bool(
                rec.is_dyn_approval_required
                and rec.dyn_approval_state != 'approved'
            )

    # ------------------------------------------------------------------
    # Block Won / Lost / Convert to Opportunity until approved
    # ------------------------------------------------------------------

    def _check_dyn_approval_done(self, action_label):
        """Raise UserError if approval is required but not yet granted."""
        for lead in self:
            if (
                (lead.is_dyn_approval_required or lead.dyn_approval_request_id)
                and lead.dyn_approval_state != 'approved'
            ):
                raise UserError(_(
                    'Lead/Opportunity "%(lead)s" requires approval before '
                    '%(action)s.\n\nCurrent approval status: %(status)s.\n'
                    'Please submit for approval first.',
                    lead=lead.name,
                    action=action_label,
                    status=dict(
                        lead._fields['dyn_approval_state'].selection
                    ).get(lead.dyn_approval_state,
                          lead.dyn_approval_state),
                ))

    def _check_dyn_quotation_allowed(self):
        self._check_dyn_approval_done(_('creating a quotation'))
        for lead in self:
            if lead.type != 'opportunity' and lead.is_dyn_approval_required:
                raise UserError(_('Approve and convert the lead to an opportunity before creating a quotation.'))

    def action_sale_quotations_new(self):
        self._check_dyn_quotation_allowed()
        return super().action_sale_quotations_new()

    def action_new_quotation(self):
        self._check_dyn_quotation_allowed()
        return super().action_new_quotation()

    def _prepare_opportunity_quotation_context(self):
        self._check_dyn_quotation_allowed()
        return super()._prepare_opportunity_quotation_context()

    def action_set_won(self):
        self._check_dyn_approval_done(_('marking as won'))
        self = self.with_context(skip_dyn_approval_check=True)
        return super().action_set_won()

    def action_set_lost(self, **additional_values):
        self._check_dyn_approval_done(_('marking as lost'))
        self = self.with_context(skip_dyn_approval_check=True)
        return super().action_set_lost(**additional_values)

    def convert_opportunity(self, partner, user_ids=False, team_id=False):
        self._check_dyn_approval_done(_('converting to opportunity'))
        self = self.with_context(skip_dyn_approval_check=True)
        return super().convert_opportunity(
            partner, user_ids=user_ids, team_id=team_id,
        )

    def write(self, vals):
        """Close the bypasses that don't go through action_set_won /
        action_set_lost: dragging a kanban card straight into a "won"
        stage column, and archiving a lead from the list/kanban "..."
        menu (Lost = archive + probability 0, so a bare archive is the
        same shortcut)."""
        if not self.env.context.get('skip_dyn_approval_check'):
            if vals.get('stage_id'):
                stage = self.env['crm.stage'].browse(vals['stage_id'])
                if stage.is_won:
                    self._check_dyn_approval_done(_('marking as won'))
            if vals.get('active') is False:
                self._check_dyn_approval_done(
                    _('archiving (marking as lost)')
                )
            if vals.get('type') == 'opportunity':
                self.filtered(
                    lambda l: l.type != 'opportunity'
                )._check_dyn_approval_done(_('converting to opportunity'))
        return super().write(vals)

    # ------------------------------------------------------------------
    # Callbacks
    # ------------------------------------------------------------------

    def _on_approval_approved(self, request):
        super()._on_approval_approved(request)
        self._safe_message_post(
            request=request,
            body=Markup(
                'This lead/opportunity has been <strong>fully approved'
                '</strong> and is ready to be converted to an opportunity and quoted.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
        )

    def _on_approval_rejected(self, request):
        super()._on_approval_rejected(request)
        self._safe_message_post(
            request=request,
            body=Markup(
                'The approval for this lead/opportunity has been '
                '<strong>rejected</strong>.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
        )

    def _on_approval_cancelled(self, request):
        super()._on_approval_cancelled(request)
