from datetime import timedelta

from markupsafe import Markup

from odoo import api, fields, models, _
from odoo.exceptions import UserError, AccessError


class DynamicApprovalRequest(models.Model):
    _name = 'dynamic.approval.request'
    _description = 'Dynamic Approval Request'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'create_date desc'
    _rec_name = 'name'

    config_id = fields.Many2one(
        comodel_name='dynamic.approval.config',
        string='Approval Configuration',
        required=True,
        ondelete='cascade',
        readonly=True,
    )
    res_model = fields.Char(
        string='Related Model',
        required=True,
        readonly=True,
        index=True,
    )
    res_model_id = fields.Many2one(
        comodel_name='ir.model',
        string='Model',
        related='config_id.model_id',
        store=True,
    )
    res_id = fields.Many2oneReference(
        string='Record ID',
        model_field='res_model',
        required=True,
        readonly=True,
        index=True,
    )
    name = fields.Char(
        string='Name',
        compute='_compute_name',
        store=True,
    )
    state = fields.Selection(
        selection=[
            ('pending', 'Pending'),
            ('changes_required', 'Changes Required'),
            ('approved', 'Approved'),
            ('rejected', 'Rejected'),
            ('cancelled', 'Cancelled'),
        ],
        string='Status',
        default='pending',
        tracking=True,
        readonly=True,
    )
    current_level = fields.Integer(
        string='Current Approval Level',
        default=0,
        readonly=True,
    )
    current_level_name = fields.Char(
        string='Current Level Name',
        compute='_compute_current_level_info',
    )
    current_approver_ids = fields.Many2many(
        comodel_name='res.users',
        string='Current Approvers',
        compute='_compute_current_level_info',
    )
    # Expose current-level approvers under the conventional approvals
    # field name for mail/activity integrations that expect it.
    approver_ids = fields.Many2many(
        comodel_name='res.users',
        relation='dyn_approval_request_approver_rel',
        column1='request_id',
        column2='user_id',
        string='Approvers',
        compute='_compute_approver_ids',
        store=True,
    )
    total_levels = fields.Integer(
        string='Total Levels',
        related='config_id.total_levels',
    )
    line_ids = fields.One2many(
        comodel_name='dynamic.approval.request.line',
        inverse_name='request_id',
        string='Approval History',
        readonly=True,
    )
    request_user_id = fields.Many2one(
        comodel_name='res.users',
        string='Requested By',
        default=lambda self: self.env.user,
        readonly=True,
    )
    request_date = fields.Datetime(
        string='Requested On',
        default=fields.Datetime.now,
        readonly=True,
    )
    company_id = fields.Many2one(
        comodel_name='res.company',
        string='Company',
        default=lambda self: self.env.company,
    )
    can_approve = fields.Boolean(
        string='Can Current User Approve',
        compute='_compute_can_approve',
    )
    level_started_at = fields.Datetime(
        string='Current Level Started At',
        default=fields.Datetime.now,
        readonly=True,
        help='Timestamp when the current approval level began. '
             'Used to trigger reminders.',
    )
    last_reminder_sent = fields.Datetime(
        string='Last Reminder Sent',
        readonly=True,
    )
    # ------------------------------------------------------------------
    # Escalation
    # ------------------------------------------------------------------
    is_escalated = fields.Boolean(
        string='Escalated',
        default=False,
        readonly=True,
        copy=False,
    )
    escalated_at = fields.Datetime(
        string='Escalated At',
        readonly=True,
    )
    escalation_approver_ids = fields.Many2many(
        comodel_name='res.users',
        relation='dyn_approval_escalation_users_rel',
        column1='request_id',
        column2='user_id',
        string='Escalation Approvers',
        readonly=True,
        help='Next-level approvers who were given approval rights '
             'for the current level via escalation.',
    )
    escalation_remark = fields.Text(
        string='Escalation Remark',
        readonly=True,
    )
    rejection_remark = fields.Text(
        string='Rejection Remark',
        readonly=True,
    )
    can_escalate = fields.Boolean(
        string='Can Escalate',
        compute='_compute_can_escalate',
    )
    # ------------------------------------------------------------------
    # Runtime delegates
    # ------------------------------------------------------------------
    delegate_ids = fields.One2many(
        comodel_name='dynamic.approval.request.delegate',
        inverse_name='request_id',
        string='Delegates',
        readonly=True,
    )
    can_delegate = fields.Boolean(
        string='Can Assign Delegate',
        compute='_compute_can_delegate',
    )
    # ------------------------------------------------------------------
    # Changes Required (return to requester)
    # ------------------------------------------------------------------
    changes_required_remark = fields.Text(
        string='Changes Requested',
        readonly=True,
        help='Mandatory remark explaining what the requester must '
             'correct before resubmitting.',
    )
    # ------------------------------------------------------------------
    # Dashboard / SLA tracking
    # ------------------------------------------------------------------
    request_number = fields.Char(
        string='Request Number',
        copy=False,
        readonly=True,
        default=lambda self: _('New'),
        help='Sequential reference shown on the approval dashboard '
             'and pending lists, independent of the source record.',
    )
    request_type = fields.Char(
        string='Request Type',
        related='config_id.name',
        store=True,
        readonly=True,
    )
    department_id = fields.Many2one(
        comodel_name='hr.department',
        string='Department',
        compute='_compute_department_id',
        store=True,
        readonly=True,
    )
    due_date = fields.Datetime(
        string='Due Date',
        readonly=True,
        help='Computed at submission as Requested On + the '
             'configuration\'s "Due In (Days)". Used for the '
             'Overdue dashboard count and due-date reminders.',
    )
    pending_days = fields.Integer(
        string='Pending Days',
        compute='_compute_pending_days',
        help='Number of days since this request was submitted. '
             'Zero once the request has left the Pending state.',
    )
    is_overdue = fields.Boolean(
        string='Overdue',
        compute='_compute_pending_days',
        search='_search_is_overdue',
        help='True when the request is still Pending and the due '
             'date has passed.',
    )
    overdue_notified = fields.Boolean(
        string='Overdue Notice Sent',
        readonly=True,
        copy=False,
    )
    attachment_count = fields.Integer(
        string='Attachment Count',
        compute='_compute_attachment_count',
    )
    # ------------------------------------------------------------------
    # Signature tracking (Sign app integration)
    # ------------------------------------------------------------------
    sign_request_ids = fields.Many2many(
        comodel_name='sign.request',
        string='Signature Documents',
        compute='_compute_sign_request_ids',
        help='Sign documents (Sign app) linked to the same source '
             'record via their "Linked To" field.',
    )
    signature_status = fields.Selection(
        selection=[
            ('not_required', 'Not Required'),
            ('not_sent', 'Not Sent'),
            ('sent', 'Sent'),
            ('partially_signed', 'Partially Signed'),
            ('fully_signed', 'Fully Signed'),
            ('declined', 'Declined'),
            ('expired', 'Expired'),
        ],
        string='Signature Status',
        compute='_compute_sign_request_ids',
        help='Aggregate signature status across all Sign documents '
             'linked to the source record.',
    )
    signature_progress = fields.Char(
        string='Signature Progress',
        compute='_compute_sign_request_ids',
        help='Example: 2 of 3 signatures completed, across all '
             'linked Sign documents.',
    )
    overall_status = fields.Selection(
        selection=[
            ('submitted', 'Submitted'),
            ('under_approval', 'Under Approval'),
            ('changes_required', 'Changes Required'),
            ('approved', 'Approved'),
            ('pending_signature', 'Pending Signature'),
            ('completed', 'Completed'),
            ('rejected', 'Rejected'),
            ('cancelled', 'Cancelled'),
        ],
        string='Overall Status',
        compute='_compute_overall_status',
        store=True,
        help='Dashboard-facing status combining the internal '
             'approval state with the linked signature status, per '
             'the module\'s status vocabulary (Draft/Submitted/... '
             'source records show "Draft" themselves before a '
             'request exists).',
    )

    # ------------------------------------------------------------------
    # Compute
    # ------------------------------------------------------------------

    @api.depends('request_user_id.employee_ids.department_id',
                 'request_user_id.employee_ids.company_id', 'company_id')
    def _compute_department_id(self):
        for request in self:
            employee = request.request_user_id.employee_ids.filtered(
                lambda employee: employee.company_id == request.company_id
            )[:1]
            request.department_id = employee.department_id

    @api.depends('res_model', 'res_id', 'config_id.name')
    def _compute_name(self):
        for rec in self:
            record_name = ''
            if rec.res_model and rec.res_id:
                try:
                    target = self.env[rec.res_model].with_context(
                        active_test=False,
                    ).browse(rec.res_id)
                    if target.exists():
                        record_name = target.display_name or str(rec.res_id)
                except Exception:
                    record_name = str(rec.res_id)
            rec.name = _(
                '%(config)s — %(record)s',
                config=rec.config_id.name or '',
                record=record_name,
            )

    @api.depends('current_level', 'config_id.line_ids', 'state',
                 'delegate_ids.state', 'delegate_ids.delegate_user_id')
    def _compute_current_level_info(self):
        for rec in self:
            if rec.state != 'pending':
                rec.current_level_name = dict(
                    rec._fields['state'].selection
                ).get(rec.state, '')
                rec.current_approver_ids = False
                continue
            config_line = rec._get_current_config_line()
            if config_line:
                rec.current_level_name = config_line.name
                approvers = config_line.effective_approver_ids
                # Include active runtime delegates for current level
                active_delegates = rec.delegate_ids.filtered(
                    lambda d: (
                        d.state == 'active'
                        and d.level == rec.current_level
                    )
                ).mapped('delegate_user_id')
                if active_delegates:
                    approvers = approvers | active_delegates
                rec.current_approver_ids = approvers
            else:
                rec.current_level_name = _('Completed')
                rec.current_approver_ids = False

    @api.depends('current_level', 'config_id.line_ids.approver_ids',
                 'config_id.line_ids.alternate_ids.state', 'state',
                 'is_escalated', 'escalation_approver_ids',
                 'delegate_ids.state', 'delegate_ids.delegate_user_id')
    def _compute_approver_ids(self):
        """Stored Many2many for mail/activity integrations.
        Includes primary + alternate + escalation approvers."""
        for rec in self:
            if rec.state != 'pending':
                rec.approver_ids = False
                continue
            rec.approver_ids = rec._get_all_current_approvers()

    @api.depends('current_level', 'config_id.line_ids.approver_ids',
                 'config_id.line_ids.alternate_ids.state', 'state',
                 'is_escalated', 'escalation_approver_ids',
                 'request_user_id', 'res_model', 'res_id',
                 'delegate_ids.state', 'delegate_ids.delegate_user_id',
                 'line_ids.state', 'line_ids.approver_id', 'line_ids.level')
    @api.depends_context('uid')
    def _compute_can_approve(self):
        for rec in self:
            if rec.state != 'pending':
                rec.can_approve = False
                continue
            user = self.env.user
            has_override = rec._user_has_override_rights(user)

            # Check if source model restricts approval to override only
            source = rec._get_source_record()
            if not source.exists():
                rec.can_approve = False
                continue
            override_only = (
                hasattr(source, '_approval_override_only_approve')
                and source._approval_override_only_approve()
            )
            if override_only and not has_override:
                rec.can_approve = False
                continue

            # Approval belongs to the assigned current-level users only.
            if user not in rec._get_all_current_approvers() or rec.line_ids.filtered(
                lambda line: line.approval_cycle == rec.timeline_cycle and line.level == rec.current_level
                and line.approver_id == user and line.state == 'approved'
            ):
                rec.can_approve = False
                continue
            # Creator cannot approve their own request (if configured)
            if (
                rec.config_id.restrict_creator_approval
                and rec.request_user_id == user
            ):
                rec.can_approve = False
                continue
            rec.can_approve = bool(
                user in rec._get_all_current_approvers()
            )

    @api.depends('state', 'is_escalated', 'level_started_at',
                 'config_id.enable_escalation', 'config_id.escalation_hours',
                 'current_level', 'config_id.total_levels',
                 'request_user_id')
    def _compute_can_escalate(self):
        """Escalation is available when:
        - State is pending
        - Escalation is enabled on config
        - Not already escalated
        - Current user is the record creator OR has override rights
        - Enough time has passed (escalation_hours)
        - There IS a next level to escalate to
        """
        now = fields.Datetime.now()
        for rec in self:
            rec.can_escalate = False
            if rec.state != 'pending' or rec.is_escalated:
                continue
            config = rec.config_id
            if not config.enable_escalation:
                continue
            # Only creator or override groups can escalate
            user = self.env.user
            is_creator = rec.request_user_id == user
            has_override = rec._user_has_override_rights(user)
            if not is_creator and not has_override:
                continue
            sorted_lines = config.line_ids.sorted('sequence')
            if rec.current_level + 1 >= len(sorted_lines):
                continue
            level_started = rec.level_started_at or rec.request_date
            if not level_started:
                continue
            elapsed = (now - level_started).total_seconds() / 3600
            rec.can_escalate = elapsed >= (config.escalation_hours or 24)

    def _compute_can_delegate(self):
        """Current approvers and override users can assign delegates
        on pending requests."""
        user = self.env.user
        for rec in self:
            if rec.state != 'pending':
                rec.can_delegate = False
                continue
            rec.can_delegate = (
                user in rec._get_all_current_approvers()
                or rec._user_has_override_rights(user)
            )

    @api.depends('state', 'request_date', 'due_date')
    def _compute_pending_days(self):
        now = fields.Datetime.now()
        for rec in self:
            if rec.state == 'pending' and rec.request_date:
                rec.pending_days = (now - rec.request_date).days
            else:
                rec.pending_days = 0
            rec.is_overdue = bool(
                rec.state == 'pending'
                and rec.due_date
                and now > rec.due_date
            )

    @api.model
    def _search_is_overdue(self, operator, value):
        now = fields.Datetime.now()
        is_true = (operator == '=' and value) or (
            operator == '!=' and not value)
        domain = [('state', '=', 'pending'), ('due_date', '<', now)]
        if is_true:
            return domain
        return ['!'] + domain

    def _compute_attachment_count(self):
        for rec in self:
            source = rec._get_source_record()
            if not source.exists():
                rec.attachment_count = 0
                continue
            rec.attachment_count = self.env['ir.attachment'].search_count([
                ('res_model', '=', rec.res_model),
                ('res_id', '=', rec.res_id),
            ])

    @api.depends('res_model', 'res_id')
    def _compute_sign_request_ids(self):
        SignRequest = self.env['sign.request']
        for rec in self:
            if not (rec.res_model and rec.res_id):
                rec.sign_request_ids = False
                rec.signature_status = 'not_required'
                rec.signature_progress = ''
                continue
            linked = SignRequest.search([
                ('reference_doc', '=', '%s,%s' % (rec.res_model, rec.res_id)),
            ])
            rec.sign_request_ids = linked
            if not linked:
                rec.signature_status = (
                    'not_required' if not rec.config_id.requires_signature
                    else 'not_sent'
                )
                rec.signature_progress = ''
                continue

            total = sum(linked.mapped('nb_total'))
            closed = sum(linked.mapped('nb_closed'))
            rec.signature_progress = _(
                '%(closed)d of %(total)d signatures completed',
                closed=closed, total=total,
            )
            states = set(linked.mapped('state'))
            if states == {'signed'}:
                rec.signature_status = 'fully_signed'
            elif 'signed' in states or any(
                linked.mapped('start_sign')
            ):
                rec.signature_status = 'partially_signed'
            elif 'expired' in states:
                rec.signature_status = 'expired'
            elif 'canceled' in states:
                rec.signature_status = 'declined'
            elif 'pending_dyn_approval' in states:
                rec.signature_status = 'not_sent'
            else:
                rec.signature_status = 'sent'

    @api.depends(
        'state', 'current_level', 'line_ids',
        'config_id.requires_signature', 'signature_status',
    )
    def _compute_overall_status(self):
        for rec in self:
            if rec.state == 'pending':
                has_activity = bool(
                    rec.current_level > 0
                    or rec.line_ids.filtered(
                        lambda l: l.approval_cycle == rec.timeline_cycle and l.level == rec.current_level
                    )
                )
                rec.overall_status = (
                    'under_approval' if has_activity else 'submitted'
                )
            elif rec.state == 'changes_required':
                rec.overall_status = 'changes_required'
            elif rec.state == 'rejected':
                rec.overall_status = 'rejected'
            elif rec.state == 'cancelled':
                rec.overall_status = 'cancelled'
            elif rec.state == 'approved':
                if not rec.config_id.requires_signature:
                    rec.overall_status = 'completed'
                elif rec.signature_status == 'fully_signed':
                    rec.overall_status = 'completed'
                elif rec.signature_status in (
                    'sent', 'partially_signed', 'declined', 'expired',
                ):
                    rec.overall_status = 'pending_signature'
                else:
                    rec.overall_status = 'approved'
            else:
                rec.overall_status = False

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def message_subscribe(self, partner_ids=None, subtype_ids=None):
        """Skip partners already following to prevent duplicate error."""
        if partner_ids:
            existing = set(
                self.env['mail.followers'].sudo().search([
                    ('res_model', '=', self._name),
                    ('res_id', 'in', self.ids),
                    ('partner_id', 'in', list(partner_ids)),
                ]).mapped('partner_id').ids
            )
            partner_ids = [p for p in partner_ids if p not in existing]
            if not partner_ids:
                return True
        return super().message_subscribe(
            partner_ids=partner_ids, subtype_ids=subtype_ids,
        )

    def _safe_post(self, body, partner_ids=None, **kwargs):
        """Post chatter message with deduplication and no auto-subscribe."""
        self.ensure_one()
        if partner_ids:
            partner_ids = list(set(partner_ids))
        try:
            with self.env.cr.savepoint():
                self.with_context(
                    mail_create_nosubscribe=True,
                ).message_post(
                    body=body,
                    partner_ids=partner_ids or [],
                    **kwargs,
                )
        except Exception:
            pass

    def _safe_activity_schedule_for_users(self, users, act_type_xmlid,
                                          summary='', note=''):
        """Schedule activities, skipping users who already have one."""
        self.ensure_one()
        act_type = self.env.ref(act_type_xmlid, raise_if_not_found=False)
        if not act_type:
            return
        existing_user_ids = self.env['mail.activity'].sudo().search([
            ('res_model', '=', self._name),
            ('res_id', '=', self.id),
            ('activity_type_id', '=', act_type.id),
            ('user_id', 'in', users.ids),
        ]).mapped('user_id').ids
        for user in users:
            if user.id in existing_user_ids:
                continue
            try:
                self.activity_schedule(
                    act_type_xmlid,
                    user_id=user.id,
                    summary=summary,
                    note=note,
                )
            except Exception:
                pass

    def _safe_post_on_record(self, record, body, **kwargs):
        """Post on a source record safely (dedup + no subscribe)."""
        if (
            not record.exists()
            or 'message_ids' not in record._fields
        ):
            return
        if hasattr(record, '_safe_post'):
            record._safe_post(body=body, **kwargs)
        else:
            try:
                with self.env.cr.savepoint():
                    record.with_context(
                        mail_create_nosubscribe=True,
                    ).message_post(body=body, **kwargs)
            except Exception:
                pass

    def _safe_activity_on_record(self, record, users, act_type_xmlid,
                                 summary='', note=''):
        """Schedule activities on source record with dedup."""
        if (
            not record.exists()
            or 'message_ids' not in record._fields
        ):
            return
        if hasattr(record, '_safe_activity_schedule_for_users'):
            record._safe_activity_schedule_for_users(
                users, act_type_xmlid,
                summary=summary, note=note,
            )
        else:
            act_type = self.env.ref(
                act_type_xmlid, raise_if_not_found=False)
            if not act_type:
                return
            existing_user_ids = self.env['mail.activity'].sudo().search([
                ('res_model', '=', record._name),
                ('res_id', '=', record.id),
                ('activity_type_id', '=', act_type.id),
                ('user_id', 'in', users.ids),
            ]).mapped('user_id').ids
            for user in users:
                if user.id in existing_user_ids:
                    continue
                try:
                    record.activity_schedule(
                        act_type_xmlid,
                        user_id=user.id,
                        summary=summary,
                        note=note,
                    )
                except Exception:
                    pass

    def _user_has_override_rights(self, user=None):
        """Check if the user belongs to any of the override groups
        configured on this request's approval config, or is an admin."""
        user = user or self.env.user
        if user._is_admin():
            return True
        override_groups = self.config_id.override_group_ids
        if not override_groups:
            return False
        return user in override_groups.mapped('all_user_ids')

    def _get_current_config_line(self):
        """Return the config line for the current level."""
        self.ensure_one()
        sorted_lines = self.config_id.line_ids.sorted('sequence')
        if self.current_level < len(sorted_lines):
            return sorted_lines[self.current_level]
        return False

    def _get_source_record(self):
        """Return the source record (active_test=False for
        inactive products / partners)."""
        self.ensure_one()
        # Onchange can run before the required source fields are populated.
        # Keep a recordset return value for callers that use exists().
        if not self.res_model or self.res_model not in self.env:
            return self.env['base']
        return self.env[self.res_model].with_context(
            active_test=False,
        ).browse(self.res_id)

    def _get_all_current_approvers(self):
        """Return combined set of effective approvers + escalation
        approvers + active delegates for the current level."""
        self.ensure_one()
        config_line = self._get_current_config_line()
        if not config_line:
            return self.env['res.users']
        approvers = config_line.effective_approver_ids
        if self.is_escalated and self.escalation_approver_ids:
            approvers = approvers | self.escalation_approver_ids
        # Include active runtime delegates for the current level
        active_delegates = self.delegate_ids.filtered(
            lambda d: d.state == 'active' and d.level == self.current_level
        ).mapped('delegate_user_id')
        if active_delegates:
            approvers = approvers | active_delegates
        return approvers

    # ------------------------------------------------------------------
    # Create — request number + due date
    # ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('request_number') or vals['request_number'] == _('New'):
                vals['request_number'] = self.env['ir.sequence'].next_by_code(
                    'dynamic.approval.request') or _('New')
        records = super().create(vals_list)
        for rec in records:
            if not rec.due_date:
                due_days = rec.config_id.due_days or 3
                rec.due_date = (rec.request_date or fields.Datetime.now()) \
                    + timedelta(days=due_days)
        return records

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def action_approve(self):
        """Approve the current level."""
        self.ensure_one()
        if self.state != 'pending':
            raise UserError(_('This request is not pending approval.'))

        has_override = self._user_has_override_rights()

        # Check if source model restricts to override groups only
        source = self._get_source_record()
        if (
            source.exists()
            and hasattr(source, '_approval_override_only_approve')
            and source._approval_override_only_approve()
            and not has_override
        ):
            raise AccessError(_(
                'Only administrators and users in the configured '
                'override groups can approve this record.'
            ))

        # Creator cannot approve unless override or config allows it
        if (
            self.config_id.restrict_creator_approval
            and self.request_user_id == self.env.user
        ):
            raise AccessError(_(
                'You are the creator of this document, hence '
                'not allowed to approve it.'
            ))

        config_line = self._get_current_config_line()
        if not config_line:
            raise UserError(_('No approval level found.'))

        # Require assignment even for administrators and override users.
        if (
            self.env.user not in self._get_all_current_approvers()
        ):
            raise AccessError(_(
                'You are not authorised to approve at this level.'
            ))

        already = self.line_ids.filtered(
            lambda l: (
                l.approval_cycle == self.timeline_cycle and l.level == self.current_level
                and l.approver_id == self.env.user
                and l.state == 'approved'
            )
        )
        if already:
            raise UserError(_('You have already approved at this level.'))

        self.env['dynamic.approval.request.line'].create({
            'request_id': self.id,
            'level': self.current_level,
            'level_name': config_line.name,
            'approver_id': self.env.user.id,
            'state': 'approved',
        })

        if self._is_level_approved(config_line):
            self._advance_to_next_level()

        if self.state == 'pending':
            body = Markup('<p>%s approved <strong>%s</strong> at <strong>%s</strong>. Further approval is still required.</p>') % (
                self.env.user.name, self.name, config_line.name,
            )
            self._notify_approval_participants(body, _('Approval Recorded: %s', self.name))

    def action_open_reject_wizard(self):
        """Open the rejection wizard to capture remark."""
        self.ensure_one()
        wizard = self.env['dynamic.approval.reject.wizard'].create({
            'request_id': self.id,
        })
        return {
            'type': 'ir.actions.act_window',
            'name': _('Reject Approval'),
            'res_model': 'dynamic.approval.reject.wizard',
            'res_id': wizard.id,
            'view_mode': 'form',
            'target': 'new',
        }

    def action_reject(self, remark=''):
        """Reject the approval request. Remark is mandatory."""
        self.ensure_one()
        if not (remark or '').strip():
            raise UserError(_(
                'Rejection remark is required. '
                'Please provide a reason for the rejection.'
            ))
        if self.state != 'pending':
            raise UserError(_('This request is not pending approval.'))

        has_override = self._user_has_override_rights()

        # Check if source model restricts to override groups only
        source = self._get_source_record()
        if (
            source.exists()
            and hasattr(source, '_approval_override_only_approve')
            and source._approval_override_only_approve()
            and not has_override
        ):
            raise AccessError(_(
                'Only administrators and users in the configured '
                'override groups can reject this record.'
            ))

        # Creator cannot reject unless override or config allows it
        if (
            not has_override
            and self.config_id.restrict_creator_approval
            and self.request_user_id == self.env.user
        ):
            raise AccessError(_(
                'You are the creator of this document, hence '
                'not allowed to reject it.'
            ))

        config_line = self._get_current_config_line()
        if not config_line:
            raise UserError(_('No approval level found.'))

        # Check approver authorization (override groups skip this)
        if (
            not has_override
            and self.env.user not in self._get_all_current_approvers()
        ):
            raise AccessError(_(
                'You are not authorised to reject at this level.'
            ))

        self.env['dynamic.approval.request.line'].create({
            'request_id': self.id,
            'level': self.current_level,
            'level_name': config_line.name,
            'approver_id': self.env.user.id,
            'state': 'rejected',
            'note': remark or False,
        })

        self.write({
            'state': 'rejected',
            'rejection_remark': remark or False,
        })
        self._notify_rejection(remark=remark)

        source = self._get_source_record()
        if source.exists() and hasattr(source, '_on_approval_rejected'):
            source._on_approval_rejected(self)

    def action_open_changes_wizard(self):
        """Open the wizard to capture the mandatory 'changes required'
        remark before returning the request to the requester."""
        self.ensure_one()
        wizard = self.env['dynamic.approval.changes.wizard'].create({
            'request_id': self.id,
        })
        return {
            'type': 'ir.actions.act_window',
            'name': _('Request Changes'),
            'res_model': 'dynamic.approval.changes.wizard',
            'res_id': wizard.id,
            'view_mode': 'form',
            'target': 'new',
        }

    def action_request_changes(self, remark=''):
        """Return the request to the requester for correction.
        Remark is mandatory, mirrors action_reject's authorization
        checks but leaves the request resumable via action_resubmit."""
        self.ensure_one()
        if not (remark or '').strip():
            raise UserError(_(
                'A remark is required explaining what needs to be '
                'corrected.'
            ))
        if self.state != 'pending':
            raise UserError(_('This request is not pending approval.'))

        has_override = self._user_has_override_rights()
        if (
            not has_override
            and self.env.user not in self._get_all_current_approvers()
        ):
            raise AccessError(_(
                'You are not authorised to act on this request at '
                'this level.'
            ))

        config_line = self._get_current_config_line()
        self.env['dynamic.approval.request.line'].create({
            'request_id': self.id,
            'level': self.current_level,
            'level_name': config_line.name if config_line else '',
            'approver_id': self.env.user.id,
            'state': 'rejected',
            'note': _('Changes requested: %s', remark),
        })
        self.write({
            'state': 'changes_required',
            'changes_required_remark': remark or False,
        })
        self._notify_changes_required(remark=remark)

        source = self._get_source_record()
        if source.exists() and hasattr(source, '_on_approval_changes_requested'):
            source._on_approval_changes_requested(self)

    def action_resubmit(self):
        """Resubmit a 'Changes Required' request back to level 0
        without creating a brand-new approval request, so history
        and chatter stay on the same record. Only the original
        requester or an override user may resubmit."""
        self.ensure_one()
        if self.state != 'changes_required':
            raise UserError(_(
                'Only requests in "Changes Required" can be resubmitted.'
            ))
        user = self.env.user
        if (
            self.request_user_id != user
            and not self._user_has_override_rights(user)
        ):
            raise AccessError(_(
                'Only the requester or an override user can '
                'resubmit this request.'
            ))
        self._cleanup_approval_activities()
        self.write({
            'state': 'pending',
            'current_level': 0,
            'level_started_at': fields.Datetime.now(),
            'last_reminder_sent': False,
            'overdue_notified': False,
            'due_date': fields.Datetime.now() + timedelta(
                days=self.config_id.due_days or 3),
            'is_escalated': False,
            'escalated_at': False,
            'escalation_approver_ids': [(5, 0, 0)],
            'escalation_remark': False,
            'changes_required_remark': False,
        })
        source = self._get_source_record()
        if source.exists() and hasattr(source, '_approval_write_context'):
            source.with_context(**source._approval_write_context()).write({'dyn_approval_state': 'pending'})
        try:
            with self.env.cr.savepoint():
                self._notify_current_approvers()
        except Exception:
            pass
        return True

    def action_open_attachments(self):
        """Open the source record's attachments (View Attachment)."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Attachments'),
            'res_model': 'ir.attachment',
            'view_mode': 'list,form',
            'domain': [
                ('res_model', '=', self.res_model),
                ('res_id', '=', self.res_id),
            ],
            'context': {'default_res_model': self.res_model,
                         'default_res_id': self.res_id},
        }

    def action_send_for_signature(self):
        """Open the Sign app's send wizard, pre-linked to this
        request's source record, so the resulting sign.request is
        picked up by signature_status / sign_request_ids above."""
        self.ensure_one()
        source = self._get_source_record()
        if not source.exists():
            raise UserError(_('The source record no longer exists.'))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Send for Signature'),
            'res_model': 'sign.send.request',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_reference_doc': '%s,%s' % (self.res_model, self.res_id),
                'default_subject': source.display_name,
            },
        }

    def action_cancel(self):
        """Cancel a pending request."""
        self.ensure_one()
        if self.state != 'pending':
            raise UserError(_('Only pending requests can be cancelled.'))
        # Revoke any active delegates
        self.delegate_ids.filtered(
            lambda d: d.state == 'active'
        ).write({'state': 'revoked'})
        self.write({'state': 'cancelled'})

        source = self._get_source_record()
        if source.exists() and hasattr(source, '_on_approval_cancelled'):
            source._on_approval_cancelled(self)
        body = Markup('<p>The approval request <strong>%s</strong> was cancelled by %s.</p>') % (self.name, self.env.user.name)
        self._notify_approval_participants(body, _('Approval Cancelled: %s', self.name))
        self._cleanup_approval_activities()

    def action_reset(self):
        """Reset a rejected / cancelled request back to pending."""
        self.ensure_one()
        if self.state not in ('rejected', 'cancelled'):
            raise UserError(_(
                'Only rejected or cancelled requests can be reset.'
            ))
        self.line_ids.unlink()
        # Revoke any active delegates
        self.delegate_ids.filtered(
            lambda d: d.state == 'active'
        ).write({'state': 'revoked'})
        self.write({
            'state': 'pending',
            'current_level': 0,
            'level_started_at': fields.Datetime.now(),
            'last_reminder_sent': False,
            'is_escalated': False,
            'escalated_at': False,
            'escalation_approver_ids': [(5, 0, 0)],
            'escalation_remark': False,
        })
        try:
            with self.env.cr.savepoint():
                self._notify_current_approvers()
        except Exception:
            pass

    def action_open_source_record(self):
        """Navigate to the source record."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': self.res_model,
            'res_id': self.res_id,
            'view_mode': 'form',
            'target': 'current',
            'context': {'active_test': False},
        }

    # ------------------------------------------------------------------
    # Level advancement & notification
    # ------------------------------------------------------------------

    def _is_level_approved(self, config_line):
        approved_users = self.line_ids.filtered(
            lambda l: l.approval_cycle == self.timeline_cycle and l.level == self.current_level and l.state == 'approved'
        ).mapped('approver_id')

        if config_line.approval_type == 'any':
            return bool(approved_users)
        # 'all': require as many distinct approvals as there are
        # primary approvers. Alternates can fill in for absent ones.
        required_count = len(config_line.approver_ids)
        return len(approved_users) >= required_count

    def _advance_to_next_level(self):
        sorted_lines = self.config_id.line_ids.sorted('sequence')
        next_level = self.current_level + 1

        # Mark active delegates for current level as completed
        active_delegates = self.delegate_ids.filtered(
            lambda d: d.state == 'active' and d.level == self.current_level
        )
        if active_delegates:
            active_delegates.write({'state': 'completed'})

        # Clean up previous-level activities on both request and source
        self._cleanup_approval_activities()

        if next_level >= len(sorted_lines):
            self.write({'state': 'approved', 'current_level': next_level})
            self._notify_fully_approved()

            source = self._get_source_record()
            if source.exists() and hasattr(source, '_on_approval_approved'):
                source._on_approval_approved(self)
        else:
            self.write({
                'current_level': next_level,
                'level_started_at': fields.Datetime.now(),
                'last_reminder_sent': False,
                'is_escalated': False,
                'escalated_at': False,
                'escalation_approver_ids': [(5, 0, 0)],
                'escalation_remark': False,
            })
            try:
                with self.env.cr.savepoint():
                    self._notify_current_approvers()
            except Exception:
                pass

    def _cleanup_approval_activities(self):
        """Mark done all approval-related activities on both the
        approval request and the source record."""
        # On approval request
        try:
            with self.env.cr.savepoint():
                self.activity_ids.action_done()
        except Exception:
            pass

        # On source record
        source = self._get_source_record()
        if source.exists() and hasattr(source, 'activity_ids'):
            try:
                with self.env.cr.savepoint():
                    approval_activities = source.activity_ids.filtered(
                        lambda a: 'Approval needed' in (a.summary or '')
                    )
                    if approval_activities:
                        approval_activities.action_done()
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Escalation
    # ------------------------------------------------------------------

    def action_open_escalate_wizard(self):
        """Open the escalation wizard to capture remark."""
        self.ensure_one()
        wizard = self.env['dynamic.approval.escalate.wizard'].create({
            'request_id': self.id,
        })
        return {
            'type': 'ir.actions.act_window',
            'name': _('Escalate Approval'),
            'res_model': 'dynamic.approval.escalate.wizard',
            'res_id': wizard.id,
            'view_mode': 'form',
            'target': 'new',
        }

    def action_open_delegate_wizard(self):
        """Open the delegate wizard so the current approver
        can assign an alternate for this request."""
        self.ensure_one()
        if self.state != 'pending':
            raise UserError(_('Only pending requests can have delegates.'))
        user = self.env.user
        if (
            user not in self._get_all_current_approvers()
            and not self._user_has_override_rights(user)
        ):
            raise AccessError(_(
                'Only current approvers or override users can '
                'assign a delegate.'
            ))
        wizard = self.env['dynamic.approval.delegate.wizard'].create({
            'request_id': self.id,
        })
        return {
            'type': 'ir.actions.act_window',
            'name': _('Assign Delegate Approver'),
            'res_model': 'dynamic.approval.delegate.wizard',
            'res_id': wizard.id,
            'view_mode': 'form',
            'target': 'new',
        }

    def action_escalate(self, remark=''):
        """Manually escalate: grant the next level's approvers the
        right to approve at the current level for this request."""
        self.ensure_one()
        if self.state != 'pending':
            raise UserError(_('Only pending requests can be escalated.'))
        if self.is_escalated:
            raise UserError(_('This request has already been escalated.'))

        config = self.config_id
        if not config.enable_escalation:
            raise UserError(_(
                'Escalation is not enabled for this approval '
                'configuration.'
            ))

        # Only record creator or override groups can escalate
        user = self.env.user
        is_creator = self.request_user_id == user
        has_override = self._user_has_override_rights(user)
        if not is_creator and not has_override:
            raise AccessError(_(
                'Only the record creator or users in the configured '
                'override groups can escalate.'
            ))

        sorted_lines = config.line_ids.sorted('sequence')
        if self.current_level + 1 >= len(sorted_lines):
            raise UserError(_(
                'There is no next level to escalate to.'
            ))

        next_line = sorted_lines[self.current_level + 1]
        next_approvers = next_line.effective_approver_ids

        self.write({
            'is_escalated': True,
            'escalated_at': fields.Datetime.now(),
            'escalation_approver_ids': [(6, 0, next_approvers.ids)],
            'escalation_remark': remark or False,
        })

        source = self._get_source_record()
        record_name = (
            source.display_name if source.exists() else str(self.res_id)
        )
        current_line = self._get_current_config_line()

        # Build body with remark
        remark_html = ''
        if remark:
            remark_html = '<br/><strong>Reason:</strong> %s' % remark

        body = Markup(
            '<p><strong>Escalated:</strong> Approval for '
            '<strong>%s</strong> at <strong>%s</strong> (Level %d) '
            'has been escalated by %s. <strong>%s</strong> (Level %d) '
            'approvers can now also approve at this level.%s</p>'
        ) % (
            record_name,
            current_line.name if current_line else '?',
            self.current_level + 1,
            self.env.user.name,
            next_line.name,
            self.current_level + 2,
            Markup(remark_html) if remark_html else '',
        )

        self._queue_approval_email(self._get_all_current_approvers(), _('Approval Escalated: %s', record_name), body)

        if config.send_notification and config.notify_by_chatter:
            self._safe_post(
                body=body,
                subject=_('Escalated: %s', record_name),
                message_type='notification',
                subtype_xmlid='mail.mt_comment',
            )

        if (
            config.send_notification
            and config.notify_by_chatter
            and config.notify_source_record
        ):
            self._safe_post_on_record(
                source,
                body=body,
                subject=_('Escalated: %s', record_name),
                message_type='notification',
                subtype_xmlid='mail.mt_comment',
            )

        if config.send_notification and config.notify_by_activity:
            remark_text = (
                (' Reason: %s.' % remark) if remark else ''
            )
            activity_note = _(
                'Escalated: Approval for %(record)s at %(level)s '
                '(Level %(num)d) has been escalated to you by '
                '%(user)s.%(remark)s '
                'Please review and take action.',
                record=record_name,
                level=current_line.name if current_line else '?',
                num=self.current_level + 1,
                user=self.env.user.name,
                remark=remark_text,
            )
            activity_summary = _(
                'Escalated: %(record)s — %(level)s',
                record=record_name,
                level=current_line.name if current_line else '?',
            )
            self._safe_activity_schedule_for_users(
                next_approvers,
                'mail.mail_activity_data_todo',
                summary=activity_summary,
                note=activity_note,
            )
            self._safe_activity_on_record(
                source,
                next_approvers,
                'mail.mail_activity_data_todo',
                summary=activity_summary,
                note=activity_note,
            )

        # Notify creator about escalation
        if config.send_notification:
            self._notify_creator(body, _('Escalated: %s', record_name))

        return True

    @api.model
    def _cron_auto_escalate(self):
        """Called by scheduled action. Auto-escalates pending requests
        where the configured escalation hours have passed."""
        now = fields.Datetime.now()
        pending = self.search([
            ('state', '=', 'pending'),
            ('is_escalated', '=', False),
        ])
        for req in pending:
            config = req.config_id
            if not config.enable_escalation or not config.auto_escalate:
                continue
            sorted_lines = config.line_ids.sorted('sequence')
            if req.current_level + 1 >= len(sorted_lines):
                continue
            level_started = req.level_started_at or req.request_date
            if not level_started:
                continue
            elapsed = (now - level_started).total_seconds() / 3600
            if elapsed >= (config.escalation_hours or 24):
                req.action_escalate()
        return True

    def _queue_approval_email(self, users, subject, body):
        """Queue email transactionally; never send while saving a request."""
        self.ensure_one()
        if not (self.config_id.send_notification and self.config_id.notify_by_email):
            return
        partners = users.mapped('partner_id').filtered(lambda p: p.email)
        if not partners:
            return
        self.env['mail.mail'].sudo().create({
            'subject': subject,
            'body_html': str(body),
            'email_from': self.config_id.company_id.partner_id.email_formatted or self.env.user.email_formatted,
            'recipient_ids': [(6, 0, partners.ids)],
            'auto_delete': False,
        })

    def _notify_creator(self, body, subject=''):
        """Notify the record creator about an approval event
        (approval, rejection, escalation) if configured."""
        self.ensure_one()
        config = self.config_id
        if not config.send_notification or not config.notify_creator:
            return
        creator = self.request_user_id
        if not creator or creator == self.env.user:
            # Don't notify creator about their own actions
            return
        partner = creator.partner_id
        if not partner:
            return

        self._queue_approval_email(creator, subject or _('Approval Update'), body)

        # Chatter notification with creator as recipient
        if config.notify_by_chatter:
            self._safe_post(
                body=body,
                subject=subject,
                partner_ids=partner.ids,
                message_type='notification',
                subtype_xmlid='mail.mt_comment',
            )

        # Activity for creator
        if config.notify_by_activity:
            self._safe_activity_schedule_for_users(
                creator,
                'mail.mail_activity_data_todo',
                summary=subject or _('Approval update'),
                note=body,
            )

    def _notify_current_approvers(self):
        """Chatter message + activity to current level approvers.
        Respects the notification settings on the approval config."""
        # Skip all notifications if not enabled
        if not self.config_id.send_notification:
            return

        config_line = self._get_current_config_line()
        if not config_line:
            return

        source = self._get_source_record()
        record_name = (
            source.display_name if source.exists() else str(self.res_id)
        )
        all_approvers = self._get_all_current_approvers()
        all_approvers -= self.env.user

        if self.current_level == 0:
            subject = _(
                'Approval Required: %(record)s',
                record=record_name,
            )
            body = Markup(
                '<p>A new approval request has been submitted for '
                '<strong>%s</strong>.</p>'
                '<p>Waiting for <strong>%s</strong> '
                '(Level %d).</p>'
                '<p>Please review and take action.</p>'
            ) % (record_name, config_line.name, self.current_level + 1)
            activity_note = _(
                'A new approval request has been submitted for '
                '%(record)s. Waiting for %(level)s (Level %(num)d). '
                'Please review and take action.',
                record=record_name,
                level=config_line.name,
                num=self.current_level + 1,
            )
        else:
            prev_level_name = (
                self.config_id.line_ids.sorted('sequence')[
                    self.current_level - 1
                ].name
            )
            subject = _(
                'Approval Required (Level %(num)d): %(record)s',
                num=self.current_level + 1,
                record=record_name,
            )
            body = Markup(
                '<p><strong>%s</strong> (Level %d) '
                'has been approved for <strong>%s</strong>.</p>'
                '<p>This record is now waiting for '
                '<strong>%s</strong> (Level %d).</p>'
                '<p>Please review and take action.</p>'
            ) % (
                prev_level_name, self.current_level,
                record_name,
                config_line.name, self.current_level + 1,
            )
            activity_note = _(
                '%(prev_level)s (Level %(prev_num)d) has been approved '
                'for %(record)s. This record is now waiting for '
                '%(level)s (Level %(num)d). '
                'Please review and take action.',
                prev_level=prev_level_name,
                prev_num=self.current_level,
                record=record_name,
                level=config_line.name,
                num=self.current_level + 1,
            )

        # Chatter on approval request
        self._queue_approval_email(all_approvers, subject, body)

        if self.config_id.notify_by_chatter:
            self._safe_post(
                body=body,
                subject=subject,
                message_type='notification',
                subtype_xmlid='mail.mt_comment',
            )

        # Chatter on source record
        if (
            self.config_id.notify_by_chatter
            and self.config_id.notify_source_record
        ):
            self._safe_post_on_record(
                source,
                body=body,
                subject=subject,
                message_type='notification',
                subtype_xmlid='mail.mt_comment',
            )

        # Activities on approval request
        activity_summary = _(
            'Approval needed: %(record)s — %(level)s',
            record=record_name,
            level=config_line.name,
        )
        if self.config_id.notify_by_activity:
            self._safe_activity_schedule_for_users(
                all_approvers,
                'mail.mail_activity_data_todo',
                summary=activity_summary,
                note=activity_note,
            )

        # Activities on source record
        if self.config_id.notify_by_activity:
            self._safe_activity_on_record(
                source,
                all_approvers,
                'mail.mail_activity_data_todo',
                summary=activity_summary,
                note=activity_note,
            )

        # Notify creator
        self._notify_creator(body, subject)

    def _notify_approval_participants(self, body, subject):
        """Notify the requester and all configured/participating approvers."""
        self.ensure_one()
        if not self.config_id.send_notification:
            return
        users = (self.request_user_id
                 | self.config_id.line_ids.mapped('effective_approver_ids')
                 | self.line_ids.mapped('approver_id')
                 | self.delegate_ids.mapped('delegate_user_id')
                 | self.escalation_approver_ids)
        self._queue_approval_email(users, subject, body)
        if self.config_id.notify_by_chatter:
            self._safe_post(
                body=body, subject=subject,
                partner_ids=users.mapped('partner_id').ids,
                message_type='notification', subtype_xmlid='mail.mt_comment',
            )

    def _notify_fully_approved(self):
        """Notify requester that all levels are done."""
        if not self.config_id.send_notification:
            return

        source = self._get_source_record()
        record_name = (
            source.display_name if source.exists() else str(self.res_id)
        )
        body = Markup(
            '<p>All approval levels have been completed for '
            '<strong>%s</strong>.</p>'
            '<p>The record is now <strong>fully approved</strong>.</p>'
        ) % record_name

        self._notify_approval_participants(body, _('Fully Approved: %s', record_name))

        # Clean up all approval activities
        self._cleanup_approval_activities()

    def _notify_rejection(self, remark=''):
        """Notify requester that the request was rejected."""
        if not self.config_id.send_notification:
            self._cleanup_approval_activities()
            return

        source = self._get_source_record()
        record_name = (
            source.display_name if source.exists() else str(self.res_id)
        )
        config_line = self._get_current_config_line()

        remark_html = ''
        if remark:
            remark_html = '<br/><strong>Reason:</strong> %s' % remark

        body = Markup(
            '<p>The approval for <strong>%s</strong> has been '
            '<strong>rejected</strong> at <strong>%s</strong> '
            '(Level %d) by %s.%s</p>'
        ) % (
            record_name,
            config_line.name if config_line else '?',
            self.current_level + 1,
            self.env.user.name,
            Markup(remark_html) if remark_html else '',
        )

        self._notify_approval_participants(body, _('Rejected: %s', record_name))

        self._cleanup_approval_activities()

    def _notify_changes_required(self, remark=''):
        """Notify the requester that the request was returned to them
        for correction ('returned' per the notifications spec)."""
        self._cleanup_approval_activities()
        if not self.config_id.send_notification:
            return

        source = self._get_source_record()
        record_name = (
            source.display_name if source.exists() else str(self.res_id)
        )
        config_line = self._get_current_config_line()

        remark_html = ''
        if remark:
            remark_html = Markup('<br/><strong>Requested changes:</strong> %s') % remark

        body = Markup(
            '<p><strong>%s</strong> has been <strong>returned</strong> '
            'to the requester for correction at <strong>%s</strong> '
            '(Level %d) by %s.%s</p>'
        ) % (
            record_name,
            config_line.name if config_line else '?',
            self.current_level + 1,
            self.env.user.name,
            Markup(remark_html) if remark_html else '',
        )

        # Always notify the requester about a return, even when
        # "Notify Record Creator" is off, since action is required
        # from them for the request to move forward again.
        creator = self.request_user_id
        self._queue_approval_email(creator, _('Changes Required: %s', record_name), body)
        if creator and creator.partner_id:
            if self.config_id.notify_by_chatter:
                self._safe_post(
                    body=body,
                    subject=_('Changes Required: %s', record_name),
                    partner_ids=creator.partner_id.ids,
                    message_type='notification',
                    subtype_xmlid='mail.mt_comment',
                )
            if self.config_id.notify_by_activity:
                self._safe_activity_schedule_for_users(
                    creator,
                    'mail.mail_activity_data_todo',
                    summary=_('Changes Required: %s', record_name),
                    note=body,
                )


    # ------------------------------------------------------------------
    # Reminder cron
    # ------------------------------------------------------------------

    @api.model
    def _cron_send_approval_reminders(self):
        """Called by scheduled action. Sends reminders to approvers
        when an approval has been pending at a level longer than the
        configured interval."""
        now = fields.Datetime.now()
        pending_requests = self.search([('state', '=', 'pending')])

        for req in pending_requests:
            config = req.config_id
            if not config.send_notification or not config.enable_reminder:
                continue

            interval_hours = config.reminder_interval_hours or 24
            level_started = req.level_started_at or req.request_date

            # Check if enough time has passed since the level started
            elapsed = (now - level_started).total_seconds() / 3600
            if elapsed < interval_hours:
                continue

            # Check if enough time has passed since the last reminder
            if req.last_reminder_sent:
                since_last = (
                    (now - req.last_reminder_sent).total_seconds() / 3600
                )
                if since_last < interval_hours:
                    continue

            # Send reminder
            config_line = req._get_current_config_line()
            if not config_line:
                continue

            source = req._get_source_record()
            record_name = (
                source.display_name if source.exists()
                else str(req.res_id)
            )

            subject = _(
                'Reminder: Approval pending for %(record)s',
                record=record_name,
            )
            body = Markup(
                '<p><strong>Reminder:</strong> The approval for '
                '<strong>%s</strong> has been pending at '
                '<strong>%s</strong> (Level %d) for over %d hours.</p>'
                '<p>Please review and take action.</p>'
            ) % (
                record_name,
                config_line.name,
                req.current_level + 1,
                interval_hours,
            )
            activity_note = _(
                'Reminder: The approval for %(record)s has been '
                'pending at %(level)s (Level %(num)d) for over '
                '%(hours)d hours. Please review and take action.',
                record=record_name,
                level=config_line.name,
                num=req.current_level + 1,
                hours=interval_hours,
            )

            all_approvers = req._get_all_current_approvers()

            activity_summary = _(
                'Reminder: %(record)s — %(level)s',
                record=record_name,
                level=config_line.name,
            )

            req._queue_approval_email(all_approvers, subject, body)

            # Chatter on approval request
            if config.notify_by_chatter:
                req._safe_post(
                    body=body,
                    subject=subject,
                    message_type='notification',
                    subtype_xmlid='mail.mt_comment',
                )

            # Chatter on source record
            if (
                config.notify_by_chatter
                and config.notify_source_record
            ):
                req._safe_post_on_record(
                    source,
                    body=body,
                    subject=subject,
                    message_type='notification',
                    subtype_xmlid='mail.mt_comment',
                )

            # Activities on approval request
            if config.notify_by_activity:
                req._safe_activity_schedule_for_users(
                    all_approvers,
                    'mail.mail_activity_data_todo',
                    summary=activity_summary,
                    note=activity_note,
                )

            # Activities on source record
            if config.notify_by_activity:
                req._safe_activity_on_record(
                    source,
                    all_approvers,
                    'mail.mail_activity_data_todo',
                    summary=activity_summary,
                    note=activity_note,
                )

            # Update last reminder timestamp
            req.write({'last_reminder_sent': now})

        return True

    @api.model
    def _cron_send_due_date_reminders(self):
        """Called by scheduled action. Sends a reminder to approvers
        the day before the due date, and a "delayed" notice to the
        requester once a request has actually gone overdue (sent
        once per request via overdue_notified)."""
        now = fields.Datetime.now()
        pending_requests = self.search([
            ('state', '=', 'pending'),
            ('due_date', '!=', False),
        ])

        for req in pending_requests:
            config = req.config_id
            if not config.send_notification:
                continue

            source = req._get_source_record()
            record_name = (
                source.display_name if source.exists()
                else str(req.res_id)
            )

            if req.is_overdue:
                if req.overdue_notified:
                    continue
                body = Markup(
                    '<p><strong>Overdue:</strong> The approval for '
                    '<strong>%s</strong> was due on %s and is still '
                    'pending at <strong>%s</strong> (Level %d).</p>'
                ) % (
                    record_name,
                    req.due_date,
                    req._get_current_config_line().name
                    if req._get_current_config_line() else '?',
                    req.current_level + 1,
                )
                req._queue_approval_email(req._get_all_current_approvers(), _('Approval Overdue: %s', record_name), body)
                if config.notify_by_chatter:
                    req._safe_post(
                        body=body,
                        subject=_('Overdue: %s', record_name),
                        message_type='notification',
                        subtype_xmlid='mail.mt_comment',
                    )
                # "delayed" notice to the requester
                req._notify_creator(body, _('Overdue: %s', record_name))
                if config.notify_by_activity:
                    req._safe_activity_schedule_for_users(
                        req._get_all_current_approvers(),
                        'mail.mail_activity_data_todo',
                        summary=_('Overdue: %s', record_name),
                        note=body,
                    )
                req.write({'overdue_notified': True})
            elif (req.due_date - now).total_seconds() <= 86400:
                # Due within 24 hours — one heads-up, reusing
                # last_reminder_sent so it doesn't collide with the
                # interval-based reminder cron's own bookkeeping.
                if req.last_reminder_sent and (
                    now - req.last_reminder_sent
                ).total_seconds() < 86400:
                    continue
                body = Markup(
                    '<p><strong>Due soon:</strong> The approval for '
                    '<strong>%s</strong> is due on %s.</p>'
                ) % (record_name, req.due_date)
                req._queue_approval_email(req._get_all_current_approvers(), _('Approval Due Soon: %s', record_name), body)
                if config.notify_by_chatter:
                    req._safe_post(
                        body=body,
                        subject=_('Due Soon: %s', record_name),
                        message_type='notification',
                        subtype_xmlid='mail.mt_comment',
                    )
                if config.notify_by_activity:
                    req._safe_activity_schedule_for_users(
                        req._get_all_current_approvers(),
                        'mail.mail_activity_data_todo',
                        summary=_('Due Soon: %s', record_name),
                        note=body,
                    )
                req.write({'last_reminder_sent': now})

        return True


class DynamicApprovalRequestLine(models.Model):
    _name = 'dynamic.approval.request.line'
    _description = 'Dynamic Approval Request Line'
    _order = 'create_date'

    request_id = fields.Many2one(
        comodel_name='dynamic.approval.request',
        string='Approval Request',
        required=True,
        ondelete='cascade',
    )
    level = fields.Integer(string='Level', readonly=True)
    level_name = fields.Char(string='Level Name', readonly=True)
    approver_id = fields.Many2one(
        comodel_name='res.users',
        string='Approver',
        required=True,
        readonly=True,
    )
    state = fields.Selection(
        selection=[
            ('approved', 'Approved'),
            ('rejected', 'Rejected'),
        ],
        string='Decision',
        required=True,
        readonly=True,
    )
    note = fields.Text(string='Comments')
    date = fields.Datetime(
        string='Date',
        default=fields.Datetime.now,
        readonly=True,
    )
