from odoo import api, fields, models, _
from odoo.exceptions import UserError


class DynamicApprovalRejectWizard(models.TransientModel):
    _name = 'dynamic.approval.reject.wizard'
    _description = 'Rejection Remark Wizard'

    request_id = fields.Many2one(
        comodel_name='dynamic.approval.request',
        string='Approval Request',
        required=True,
        ondelete='cascade',
    )
    remark = fields.Text(
        string='Rejection Remark',
        help='Provide the reason for rejecting this approval.',
    )

    def action_confirm_reject(self):
        """Validate remark and trigger rejection."""
        self.ensure_one()
        if not (self.remark or '').strip():
            raise UserError(_(
                'Please provide a remark for the rejection.'
            ))
        return self.request_id.action_reject(
            remark=self.remark.strip(),
        )
