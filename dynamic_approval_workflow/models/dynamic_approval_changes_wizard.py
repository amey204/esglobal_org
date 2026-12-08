from odoo import api, fields, models, _
from odoo.exceptions import UserError


class DynamicApprovalChangesWizard(models.TransientModel):
    _name = 'dynamic.approval.changes.wizard'
    _description = 'Request Changes Remark Wizard'

    request_id = fields.Many2one(
        comodel_name='dynamic.approval.request',
        string='Approval Request',
        required=True,
        ondelete='cascade',
    )
    remark = fields.Text(
        string='Changes Required',
        help='Explain what the requester needs to correct before '
             'resubmitting this request.',
    )

    def action_confirm(self):
        """Validate remark and return the request to the requester."""
        self.ensure_one()
        if not (self.remark or '').strip():
            raise UserError(_(
                'Please describe what needs to be corrected.'
            ))
        return self.request_id.action_request_changes(
            remark=self.remark.strip(),
        )
