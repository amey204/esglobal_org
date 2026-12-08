from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError


class DynamicApprovalDelegateWizard(models.TransientModel):
    _name = 'dynamic.approval.delegate.wizard'
    _description = 'Assign Delegate Approver'

    request_id = fields.Many2one(
        comodel_name='dynamic.approval.request',
        string='Approval Request',
        required=True,
        readonly=True,
    )
    delegate_user_id = fields.Many2one(
        comodel_name='res.users',
        string='Delegate To',
        help='Select a user to delegate your approval rights to '
             'for the current level of this request.',
    )
    reason = fields.Text(
        string='Reason',
        help='Explain why you are delegating this approval.',
    )
    current_level_name = fields.Char(
        string='Current Level',
        related='request_id.current_level_name',
        readonly=True,
    )

    def action_confirm(self):
        """Create the delegate record and trigger notifications."""
        self.ensure_one()
        request = self.request_id
        delegate = self.delegate_user_id

        if not delegate:
            raise UserError(_(
                'Please select a user to delegate to.'
            ))

        if not self.reason:
            raise UserError(_(
                'Please provide a reason for the delegation.'
            ))

        if request.state != 'pending':
            raise UserError(_(
                'This request is not pending approval.'
            ))

        # Validate the current user is a current approver
        user = self.env.user
        is_approver = (
            user in request._get_all_current_approvers()
            or request._user_has_override_rights(user)
        )
        if not is_approver:
            raise UserError(_(
                'Only current approvers or override users can '
                'assign a delegate.'
            ))

        # Prevent delegating to yourself
        if delegate == user:
            raise ValidationError(_(
                'You cannot delegate to yourself.'
            ))

        # Prevent delegating to someone who already can approve
        if delegate in request._get_all_current_approvers():
            raise ValidationError(_(
                '%(user)s is already an approver at this level. '
                'No need to delegate.',
                user=delegate.name,
            ))

        # Prevent delegating to the request creator (if configured)
        if (
            request.config_id.restrict_creator_approval
            and delegate == request.request_user_id
        ):
            raise ValidationError(_(
                'You cannot delegate to the user who submitted '
                'the approval request, as they are not allowed '
                'to approve it.'
            ))

        config_line = request._get_current_config_line()

        delegate_rec = self.env['dynamic.approval.request.delegate'].create({
            'request_id': request.id,
            'level': request.current_level,
            'level_name': config_line.name if config_line else '',
            'delegated_by_id': user.id,
            'delegate_user_id': delegate.id,
            'reason': self.reason or False,
        })

        # Post log and send notification
        delegate_rec._post_log('assigned', reason=self.reason)
        delegate_rec._notify_delegate_assigned()

        # Recompute stored approver_ids to include the new delegate
        request._compute_approver_ids()

        return {'type': 'ir.actions.act_window_close'}
