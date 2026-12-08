from markupsafe import Markup

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class DynamicApprovalRequestDelegate(models.Model):
    _name = 'dynamic.approval.request.delegate'
    _description = 'Runtime Approval Delegate'
    _order = 'create_date desc'
    _rec_name = 'delegate_user_id'

    request_id = fields.Many2one(
        comodel_name='dynamic.approval.request',
        string='Approval Request',
        required=True,
        ondelete='cascade',
        readonly=True,
    )
    level = fields.Integer(
        string='Level',
        readonly=True,
        help='The approval level at which the delegate was assigned.',
    )
    level_name = fields.Char(
        string='Level Name',
        readonly=True,
    )
    delegated_by_id = fields.Many2one(
        comodel_name='res.users',
        string='Delegated By',
        required=True,
        readonly=True,
        default=lambda self: self.env.user,
    )
    delegate_user_id = fields.Many2one(
        comodel_name='res.users',
        string='Delegate',
        required=True,
        readonly=True,
    )
    reason = fields.Text(
        string='Reason',
        readonly=True,
    )
    state = fields.Selection(
        selection=[
            ('active', 'Active'),
            ('revoked', 'Revoked'),
            ('completed', 'Completed'),
        ],
        string='Status',
        default='active',
        readonly=True,
    )
    revoked_by_id = fields.Many2one(
        comodel_name='res.users',
        string='Revoked By',
        readonly=True,
    )
    revoked_date = fields.Datetime(
        string='Revoked On',
        readonly=True,
    )
    revoke_reason = fields.Char(
        string='Revoke Reason',
        readonly=True,
    )

    # ------------------------------------------------------------------
    # Constraints
    # ------------------------------------------------------------------

    @api.constrains('delegate_user_id', 'request_id', 'level', 'state')
    def _check_duplicate_active(self):
        for rec in self:
            if rec.state != 'active':
                continue
            dup = self.search([
                ('request_id', '=', rec.request_id.id),
                ('level', '=', rec.level),
                ('delegate_user_id', '=', rec.delegate_user_id.id),
                ('state', '=', 'active'),
                ('id', '!=', rec.id),
            ], limit=1)
            if dup:
                raise ValidationError(_(
                    '%(user)s is already an active delegate for '
                    'this request at level "%(level)s".',
                    user=rec.delegate_user_id.name,
                    level=rec.level_name,
                ))

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def action_revoke(self, reason=''):
        """Revoke an active delegate."""
        for rec in self:
            if rec.state != 'active':
                continue
            rec.write({
                'state': 'revoked',
                'revoked_by_id': self.env.user.id,
                'revoked_date': fields.Datetime.now(),
                'revoke_reason': reason or _('Manually revoked'),
            })
            rec._post_log('revoked', reason=reason)
            rec._notify_delegate_revoked()

    # ------------------------------------------------------------------
    # Logging & notification helpers
    # ------------------------------------------------------------------

    def _post_log(self, action, reason=''):
        """Post a log message on the approval request chatter."""
        self.ensure_one()
        request = self.request_id
        if not request:
            return

        delegate_name = self.delegate_user_id.name or ''
        delegated_by = self.delegated_by_id.name or ''
        level_name = self.level_name or ''

        if action == 'assigned':
            body = Markup(
                '<strong>Delegate Assigned:</strong> '
                '<strong>%s</strong> delegated approval rights to '
                '<strong>%s</strong> for level <strong>%s</strong>.'
            ) % (delegated_by, delegate_name, level_name)
            if reason:
                body += Markup('<br/>Reason: %s') % reason
        elif action == 'revoked':
            body = Markup(
                '<strong>Delegate Revoked:</strong> '
                'Delegation of <strong>%s</strong> for level '
                '<strong>%s</strong> has been revoked by '
                '<strong>%s</strong>.'
            ) % (delegate_name, level_name, self.env.user.name)
            if reason:
                body += Markup('<br/>Reason: %s') % reason
        else:
            return

        request._safe_post(
            body=body,
            message_type='notification',
            subtype_xmlid='mail.mt_note',
        )

        # Also post on source record if possible
        try:
            source = request._get_source_record()
            request._safe_post_on_record(
                source,
                body=body,
                message_type='notification',
                subtype_xmlid='mail.mt_note',
            )
        except Exception:
            pass

    def _notify_delegate_assigned(self):
        """Notify the requester, delegator and newly assigned delegate."""
        self.ensure_one()
        request = self.request_id
        delegate = self.delegate_user_id
        if not request.config_id.send_notification:
            return
        recipients = request.request_user_id | self.delegated_by_id | delegate

        body = Markup(
            '<strong>%s</strong> has delegated approval of '
            '<strong>%s</strong> (level: <strong>%s</strong>) to <strong>%s</strong>.'
        ) % (
            self.delegated_by_id.name or '',
            request.name or '',
            self.level_name or '',
            delegate.name or '',
        )
        if self.reason:
            body += Markup('<br/>Reason: %s') % self.reason

        # Create activity for the delegate (dedup)
        if request.config_id.notify_by_activity:
            act_xmlid = 'dynamic_approval_workflow.mail_activity_data_dyn_approval'
            if not self.env.ref(act_xmlid, raise_if_not_found=False):
                act_xmlid = 'mail.mail_activity_data_todo'
            request._safe_activity_schedule_for_users(
                delegate,
                act_xmlid,
                summary=_(
                    'Delegated: Approval required for %s',
                    request.name or '',
                ),
                note=body,
            )

        subject = _('Approval Delegated: %s', request.name or '')
        request._queue_approval_email(recipients, subject, body)
        if request.config_id.notify_by_chatter:
            request._safe_post(
                body=body, subject=subject,
                message_type='notification',
                subtype_xmlid='mail.mt_comment',
                partner_ids=recipients.mapped('partner_id').ids,
                notify_author=True,
            )

    def _notify_delegate_revoked(self):
        """Notify the delegate that their delegation was revoked."""
        self.ensure_one()
        request = self.request_id
        delegate = self.delegate_user_id

        body = Markup(
            'Your delegation to approve <strong>%s</strong> '
            '(level: <strong>%s</strong>) has been revoked by '
            '<strong>%s</strong>.'
        ) % (
            request.name or '',
            self.level_name or '',
            self.env.user.name,
        )
        if self.revoke_reason:
            body += Markup('<br/>Reason: %s') % self.revoke_reason

        request._safe_post(
            body=body,
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
            partner_ids=delegate.partner_id.ids,
        )
