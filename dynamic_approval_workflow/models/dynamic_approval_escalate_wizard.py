from odoo import api, fields, models, _
from odoo.exceptions import UserError


class DynamicApprovalEscalateWizard(models.TransientModel):
    _name = 'dynamic.approval.escalate.wizard'
    _description = 'Escalation Remark Wizard'

    request_id = fields.Many2one(
        comodel_name='dynamic.approval.request',
        string='Approval Request',
        required=True,
        ondelete='cascade',
    )
    remark = fields.Text(
        string='Escalation Remark',
        help='Provide the reason for escalating this approval '
             'to the next level.',
    )

    def action_confirm_escalate(self):
        """Validate remark and trigger escalation."""
        self.ensure_one()
        if not (self.remark or '').strip():
            raise UserError(_(
                'Please provide a remark for the escalation.'
            ))
        return self.request_id.action_escalate(
            remark=self.remark.strip(),
        )
