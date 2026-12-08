from odoo import api, fields, models, _
from odoo.exceptions import UserError
import threading

# Thread-local flag to prevent recursion in _check_group_access
_group_check_lock = threading.local()


class DynamicApprovalMixin(models.AbstractModel):
    """Mixin to add dynamic approval workflow to any Odoo model.

    Two modes
    ---------
    1. **Manual submit** (SO, PO, Invoice):
       User clicks "Submit for Approval" explicitly.

    2. **Auto-trigger on create** (Product, Partner):
       Approval fires automatically on record creation.
       Override ``_approval_auto_trigger()`` → True.
       Override ``_approval_on_create_vals()`` → e.g. ``{'active': False}``.
    """
    _name = 'dynamic.approval.mixin'
    _description = 'Dynamic Approval Workflow Mixin'

    dyn_approval_request_id = fields.Many2one(
        comodel_name='dynamic.approval.request',
        string='Approval Request',
        copy=False,
        readonly=True,
    )
    dyn_approval_state = fields.Selection(
        selection=[
            ('draft', 'Draft'),
            ('pending', 'Pending Approval'),
            ('changes_required', 'Changes Required'),
            ('approved', 'Approved'),
            ('rejected', 'Rejected'),
        ],
        string='Approval Status',
        default='draft',
        copy=False,
        readonly=True,
    )
    can_submit_dyn_approval = fields.Boolean(
        string='Can Submit for Approval',
        compute='_compute_dyn_approval_flags',
    )
    can_dyn_approve_current = fields.Boolean(
        string='Can Approve',
        compute='_compute_dyn_approval_flags',
    )
    dyn_approval_level_display = fields.Char(
        string='Current Approval Level',
        compute='_compute_dyn_approval_flags',
    )
    dyn_is_creator_in_approvers = fields.Boolean(
        string='Creator Is Also Approver',
        compute='_compute_dyn_approval_flags',
        help='True when the current user created the approval request '
             'and is also listed as an approver at the current level.',
    )
    # ------------------------------------------------------------------
    # Approval tab related fields
    # ------------------------------------------------------------------
    dyn_approval_history_ids = fields.One2many(
        related='dyn_approval_request_id.line_ids',
        string='Approval History',
    )
    dyn_pending_approver_ids = fields.Many2many(
        related='dyn_approval_request_id.current_approver_ids',
        string='Pending Approvers',
    )
    dyn_is_escalated = fields.Boolean(
        related='dyn_approval_request_id.is_escalated',
        string='Escalated',
    )
    dyn_escalated_at = fields.Datetime(
        related='dyn_approval_request_id.escalated_at',
        string='Escalated At',
    )
    dyn_escalation_approver_ids = fields.Many2many(
        related='dyn_approval_request_id.escalation_approver_ids',
        string='Escalation Approvers',
    )
    dyn_request_user_id = fields.Many2one(
        related='dyn_approval_request_id.request_user_id',
        string='Requested By',
    )
    dyn_request_date = fields.Datetime(
        related='dyn_approval_request_id.request_date',
        string='Requested On',
    )
    dyn_can_escalate = fields.Boolean(
        related='dyn_approval_request_id.can_escalate',
        string='Can Escalate',
    )
    dyn_escalation_remark = fields.Text(
        related='dyn_approval_request_id.escalation_remark',
        string='Escalation Remark',
    )
    dyn_rejection_remark = fields.Text(
        related='dyn_approval_request_id.rejection_remark',
        string='Rejection Remark',
    )
    dyn_changes_required_remark = fields.Text(
        related='dyn_approval_request_id.changes_required_remark',
        string='Changes Requested',
    )
    # ------------------------------------------------------------------
    # Dashboard / SLA fields
    # ------------------------------------------------------------------
    dyn_request_number = fields.Char(
        related='dyn_approval_request_id.request_number',
        string='Request Number',
    )
    dyn_due_date = fields.Datetime(
        related='dyn_approval_request_id.due_date',
        string='Due Date',
    )
    dyn_pending_days = fields.Integer(
        related='dyn_approval_request_id.pending_days',
        string='Pending Days',
    )
    dyn_is_overdue = fields.Boolean(
        related='dyn_approval_request_id.is_overdue',
        string='Overdue',
    )
    dyn_department_id = fields.Many2one(
        related='dyn_approval_request_id.department_id',
        string='Department',
    )
    dyn_overall_status = fields.Selection(
        related='dyn_approval_request_id.overall_status',
        string='Overall Status',
    )
    dyn_signature_status = fields.Selection(
        related='dyn_approval_request_id.signature_status',
        string='Signature Status',
    )
    dyn_signature_progress = fields.Char(
        related='dyn_approval_request_id.signature_progress',
        string='Signature Progress',
    )
    dyn_is_restrict_edit = fields.Boolean(
        string='Restrict Edit Configured',
        compute='_compute_dyn_is_restrict_edit',
    )
    approval_configured = fields.Boolean(
        string='Approval Configured',
        default=lambda self: self._default_approval_configured(),
        copy=False,
        help='Set to True when an active approval configuration '
             'record exists for this model. Driven by the create / '
             'write of dynamic.approval.config and used to show or '
             'hide the approval fields and buttons on this model.',
    )

    @api.model
    def _default_approval_configured(self):
        """Default value for ``approval_configured`` so records
        created after a configuration already exists start with the
        correct flag (the config create/write only updates existing
        records)."""
        return bool(self.env['dynamic.approval.config'].sudo().search_count([
            ('model_name', '=', self._name),
            ('active', '=', True),
        ]))

    # ------------------------------------------------------------------
    # Override points
    # ------------------------------------------------------------------

    # Fields exempt from write-blocking (approval machinery + ORM +
    # standard Odoo state/workflow fields that should never trigger
    # re-approval or block confirmation/posting)
    _APPROVAL_WRITABLE_FIELDS = {
        'dyn_approval_state',
        'dyn_approval_request_id',
        'can_submit_dyn_approval',
        'can_dyn_approve_current',
        'dyn_approval_level_display',
        'dyn_approval_history_ids',
        'dyn_pending_approver_ids',
        'dyn_is_escalated',
        'dyn_escalated_at',
        'dyn_escalation_approver_ids',
        'dyn_request_user_id',
        'dyn_request_date',
        'dyn_can_escalate',
        'dyn_escalation_remark',
        'dyn_rejection_remark',
        'dyn_is_restrict_edit',
        'approval_configured',
        'is_edit_request',
        # Mail / activity
        'message_follower_ids',
        'message_ids',
        'message_main_attachment_id',
        'activity_ids',
        'activity_state',
        'activity_user_id',
        'activity_type_id',
        'activity_date_deadline',
        'activity_summary',
        # ORM internals
        '__last_update',
        'write_date',
        'write_uid',
        'active',
        # Standard Odoo state/workflow fields — these are changed
        # by confirm/post/lock/cancel actions and must NOT trigger
        # re-approval or be blocked
        'state',
        'locked',
        'invoice_status',
        'delivery_status',
        'receipt_status',
        'payment_state',
        'move_type',
        'auto_post',
        'checked',
        'to_check',
        'is_move_sent',
        'is_storno',
        'always_tax_exigible',
        'hide_post_button',
        'show_reset_to_draft_button',
        'restrict_mode_hash_table',
        'access_token',
        'access_url',
        'access_warning',
        'currency_rate',
    }

    def _approval_auto_trigger(self):
        """Return True to auto-submit for approval on create."""
        return False

    def _approval_on_create_vals(self):
        """Return dict merged into vals after create for auto-trigger
        models, e.g. ``{'active': False}``."""
        return {}

    def _approval_override_only_approve(self):
        """Return True to restrict approve/reject to only Admin and
        users in the configured override groups.
        Regular approvers configured in levels cannot approve."""
        return False

    def _dyn_approval_company(self):
        """The company whose approval rules govern this record.

        The record's own company when it has one, otherwise the active company.
        ES Global users are allowed into all group companies simultaneously, so
        the active company in session is frequently not the company the document
        belongs to; keying the rule lookup on ``self.env.company`` let a
        document be approved under another company's rules, or skip approval
        entirely when that company had no rule.
        """
        if 'company_id' in self._fields:
            company = self[:1].company_id if self else self.env['res.company']
            if company:
                return company
        return self.env.company

    def _get_dyn_approval_config(self, config_type_filter=None):
        """Find the active approval config for this model + company
        whose record_domain matches the current record.

        config_type_filter: optional list of config_type values to
        filter by (e.g. ['approval', 'both'] for approval-only
        lookups). If None, returns any matching config.
        """
        domain = [
            ('model_name', '=', self._name),
            ('active', '=', True),
            ('company_id', '=', self._dyn_approval_company().id),
        ]
        if config_type_filter:
            domain.append(('config_type', 'in', config_type_filter))

        configs = self.env['dynamic.approval.config'].search(
            domain, order='record_domain desc, id',
        )
        # Configs with a non-empty domain are checked first (sorted
        # desc so '[]' comes last). Return the first match.
        for config in configs:
            if config._matches_record(self):
                return config
        return self.env['dynamic.approval.config']

    @api.model
    def _dyn_approval_is_configured(self):
        """Return True when approval is configured for this model in
        the current company, i.e. an active ``dynamic.approval.config``
        record exists for it. This is the model-level equivalent of the
        per-record ``approval_configured`` flag and is the single gate
        that decides whether any approval-module logic runs on create
        or write. When it returns False, the mixin runs nothing from the
        approval module and behaves like a plain Odoo model."""
        companies = self.env.company
        if 'company_id' in self._fields and self:
            companies = self.mapped('company_id') or companies
        return bool(self.env['dynamic.approval.config'].sudo().search_count([
            ('model_name', '=', self._name),
            ('active', '=', True),
            ('company_id', 'in', companies.ids),
        ]))

    # ------------------------------------------------------------------
    # Compute
    # ------------------------------------------------------------------

    @api.depends(
        'dyn_approval_state',
        'dyn_approval_request_id',
        'dyn_approval_request_id.current_level',
        'dyn_approval_request_id.line_ids.state',
        'dyn_approval_request_id.line_ids.approver_id',
        'dyn_approval_request_id.line_ids.level',
        'dyn_approval_request_id.state',
        'dyn_approval_request_id.request_user_id',
        'dyn_approval_request_id.is_escalated',
        'dyn_approval_request_id.escalation_approver_ids',
    )
    @api.depends_context('uid')
    def _compute_dyn_approval_flags(self):
        user = self.env.user
        for rec in self:
            rec.can_submit_dyn_approval = False
            rec.can_dyn_approve_current = False
            rec.dyn_approval_level_display = ''
            rec.dyn_is_creator_in_approvers = False

            if rec.dyn_approval_state in ('draft', 'changes_required'):
                config = rec._get_dyn_approval_config()
                rec.can_submit_dyn_approval = bool(
                    config and config.has_approval and config.line_ids
                )

            elif (
                rec.dyn_approval_state == 'pending'
                and rec.dyn_approval_request_id
            ):
                req = rec.dyn_approval_request_id
                if req.current_level_name:
                    rec.dyn_approval_level_display = _(
                        '%(level)s (Level %(num)d of %(total)d)',
                        level=req.current_level_name,
                        num=req.current_level + 1,
                        total=req.total_levels,
                    )

                # Compute can_approve directly for the current user
                rec.can_dyn_approve_current = (
                    rec._check_user_can_approve(req, user)
                )

                # Check if current user is the creator AND in approvers
                # AND config restricts creator approval
                if (
                    req.config_id.restrict_creator_approval
                    and req.request_user_id == user
                    and user in req._get_all_current_approvers()
                ):
                    rec.dyn_is_creator_in_approvers = True

    def _compute_dyn_is_restrict_edit(self):
        """Check if the approval config for this record has
        restrict_edit enabled."""
        for rec in self:
            config = rec._get_dyn_approval_config()
            rec.dyn_is_restrict_edit = bool(
                config and config.has_approval and config.restrict_edit
            )

    def action_dyn_reset_to_draft(self):
        """Reset approval status to draft so the record can be
        edited. Only available when restrict_edit is configured."""
        self.ensure_one()
        if self.dyn_approval_state not in ('approved', 'pending', 'rejected'):
            raise UserError(_(
                'Only approved, pending, or rejected records can '
                'be reset to draft.'
            ))

        # Cancel any pending request
        if (
            self.dyn_approval_request_id
            and self.dyn_approval_request_id.state == 'pending'
        ):
            self.dyn_approval_request_id.write({'state': 'cancelled'})

        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'draft',
        })

        self._safe_message_post(
            body=_('Approval reset to draft by %s. '
                   'Record is now editable.') % self.env.user.name,
            message_type='notification',
            subtype_xmlid='mail.mt_note',
        )
        return True

    def _check_user_can_approve(self, req, user):
        """Check if the current user can approve the given request.
        Computed directly on the source model to avoid caching
        issues with delegation inheritance."""
        if req.state != 'pending':
            return False

        # Check override rights (Admin or config override groups)
        has_override = req._user_has_override_rights(user)

        # Check if model restricts to override-only
        if self._approval_override_only_approve() and not has_override:
            return False

        # Override rights do not replace another user's assigned approval.
        if user not in req._get_all_current_approvers() or req.line_ids.filtered(
            lambda line: line.approval_cycle == req.timeline_cycle and line.level == req.current_level
            and line.approver_id == user and line.state == 'approved'
        ):
            return False

        # Creator cannot approve their own request (if configured)
        if (
            req.config_id.restrict_creator_approval
            and req.request_user_id == user
        ):
            return False

        # Check if user is in current approvers
        return user in req._get_all_current_approvers()

    # ------------------------------------------------------------------
    # Group-based access control (Create / Edit / Delete)
    # ------------------------------------------------------------------

    def _check_group_access(self, operation):
        """Check if the current user has the required group for the
        given operation ('create', 'edit', 'delete').
        Admins and override groups always pass.
        Uses raw SQL to avoid ORM recursion."""
        # Thread-local recursion guard
        if getattr(_group_check_lock, 'active', False):
            return
        _group_check_lock.active = True
        try:
            self._do_check_group_access(operation)
        except RecursionError:
            pass
        finally:
            _group_check_lock.active = False

    def _do_check_group_access(self, operation):
        """Actual group access check. Finds the matching approval
        config by evaluating record_domain per-record, then checks
        the user's group membership via SQL to avoid ORM recursion.

        For 'create' operation self is empty — we match configs
        without a domain (catch-all) or the first access config found.
        For 'edit'/'delete' we evaluate domain per-record.
        """
        uid = self.env.uid
        # Superuser always passes
        if uid == 1:  # SUPERUSER_ID
            return

        # Check admin via SQL (avoids user._is_admin() ORM calls)
        self.env.cr.execute("""
            SELECT 1 FROM res_groups_users_rel
            WHERE uid = %s AND gid = (
                SELECT res_id FROM ir_model_data
                WHERE module = 'base' AND name = 'group_system'
                LIMIT 1
            ) LIMIT 1
        """, (uid,))
        if self.env.cr.fetchone():
            return  # Admin

        # Fetch ALL access configs for this model
        self.env.cr.execute("""
            SELECT c.id, c.record_domain,
                EXISTS(SELECT 1 FROM dyn_approval_config_create_groups_rel
                       WHERE config_id = c.id) AS has_create,
                EXISTS(SELECT 1 FROM dyn_approval_config_edit_groups_rel
                       WHERE config_id = c.id) AS has_edit,
                EXISTS(SELECT 1 FROM dyn_approval_config_delete_groups_rel
                       WHERE config_id = c.id) AS has_delete
            FROM dynamic_approval_config c
            WHERE c.model_name = %s
              AND c.active = TRUE
              AND c.company_id = %s
              AND c.config_type IN ('access', 'both')
            ORDER BY c.record_domain DESC NULLS LAST, c.id
        """, (self._name, self.env.company.id))
        config_rows = self.env.cr.fetchall()
        if not config_rows:
            return  # No access configs

        from odoo.tools.safe_eval import safe_eval

        def _is_empty_domain(domain_str):
            d = (domain_str or '').strip()
            return not d or d == '[]'

        def _match_config_for_record(rec):
            """Find the first config whose domain matches rec."""
            for row in config_rows:
                _cid, domain_str, _hc, _he, _hd = row
                if _is_empty_domain(domain_str):
                    # Catch-all — matches everything
                    return row
                try:
                    parsed = safe_eval(domain_str)
                    if not parsed:
                        return row  # Empty parsed = catch-all
                    if rec.filtered_domain(parsed):
                        return row  # Domain matched this record
                except Exception:
                    # Domain eval failed — skip this config,
                    # try the next one (don't falsely match)
                    continue
            return None

        def _check_access_for_config(matched_row):
            """Given a matched config row, check if user has access."""
            config_id, _domain, has_create, has_edit, has_delete = matched_row

            # Check override groups for this config
            self.env.cr.execute("""
                SELECT 1 FROM res_groups_users_rel gur
                WHERE gur.uid = %s
                  AND gur.gid IN (
                      SELECT group_id
                      FROM dyn_approval_config_override_groups_rel
                      WHERE config_id = %s
                  )
                LIMIT 1
            """, (uid, config_id))
            if self.env.cr.fetchone():
                return  # Override group — allowed

            # Check if restriction applies for this operation
            if operation == 'create' and not has_create:
                return
            if operation == 'edit' and not has_edit:
                return
            if operation == 'delete' and not has_delete:
                return

            # Map operation to relation table
            rel_table = {
                'create': 'dyn_approval_config_create_groups_rel',
                'edit': 'dyn_approval_config_edit_groups_rel',
                'delete': 'dyn_approval_config_delete_groups_rel',
            }.get(operation)
            if not rel_table:
                return

            # Check if user belongs to any allowed group
            self.env.cr.execute("""
                SELECT 1 FROM res_groups_users_rel gur
                WHERE gur.uid = %%s
                  AND gur.gid IN (
                      SELECT group_id FROM %s WHERE config_id = %%s
                  )
                LIMIT 1
            """ % rel_table, (uid, config_id))

            if not self.env.cr.fetchone():
                op_label = {
                    'create': 'create',
                    'edit': 'edit',
                    'delete': 'delete',
                }.get(operation, operation)
                raise UserError(
                    'You do not have permission to %s '
                    'this record.\n\n'
                    'Please contact your administrator.' % op_label
                )

        if not self:
            # CREATE is handled by _check_create_group_access
            return

        # EDIT / DELETE — evaluate domain per-record
        for rec in self:
            matched = _match_config_for_record(rec)
            if matched:
                _check_access_for_config(matched)

    # ------------------------------------------------------------------
    # Write-blocking / re-approval on edit (config-driven)
    # ------------------------------------------------------------------

    def _get_dyn_ui_context_keys(self):
        """Return list of context keys that indicate a UI edit
        for this model. Override to add parent model keys for
        models using delegation inheritance."""
        return ['dyn_from_ui_%s' % self._name.replace('.', '_')]

    def _is_dyn_from_ui(self):
        """Check if the write originates from this model's form."""
        model_keys = self._get_dyn_ui_context_keys()
        return any(self.env.context.get(k) for k in model_keys)

    def write(self, vals):
        """Handle edit restrictions based on approval configuration.
        - config.restrict_edit: block all writes when not draft
          (only enforced on UI edits)
        - config.approval_on_edit: auto trigger approval on edit
          (including draft → pending, and approved → pending)
          Triggers for ALL edits, not just UI — any user editing
          the record will trigger the approval process.
        Bypassed when skip_dyn_approval_check is in context."""
        if self.env.context.get('skip_dyn_approval_check'):
            return super().write(vals)

        # Gate: only engage the approval module when it is configured
        # for this model. Otherwise nothing from the approval module
        # runs — this behaves like a plain write.
        if not self._dyn_approval_is_configured():
            return super().write(vals)

        from_ui = self._is_dyn_from_ui()

        # Check edit group access (only for UI edits)
        if from_ui:
            self._check_group_access('edit')

        # Categorize records by their config behavior
        restrict_recs = self.env[self._name]
        re_approve_recs = self.env[self._name]
        normal_recs = self.env[self._name]

        for rec in self:
            config = rec._get_dyn_approval_config()
            if not config:
                normal_recs |= rec
                continue

            # Only enforce approval-related edit restrictions
            # when config is set up for approval
            if not config.has_approval:
                normal_recs |= rec
                continue

            state = rec.dyn_approval_state

            if config.restrict_edit and from_ui:
                # Mode 1: block unless draft, or changes_required so
                # the requester can fix and resubmit (UI edits only)
                if state in ('draft', 'changes_required'):
                    normal_recs |= rec
                else:
                    restrict_recs |= rec
            elif state == 'changes_required':
                # Corrections remain editable until the requester explicitly resubmits.
                normal_recs |= rec
            elif config.approval_on_edit:
                # Mode 2: trigger/re-trigger approval on edit
                # Fires for ALL edits (UI, API, code) by any user
                if state == 'pending':
                    if from_ui:
                        restrict_recs |= rec  # block pending on UI
                    else:
                        normal_recs |= rec  # allow programmatic writes on pending
                elif state in ('draft', 'approved', 'rejected',
                               'changes_required'):
                    re_approve_recs |= rec
                else:
                    normal_recs |= rec
            else:
                normal_recs |= rec

        # Mode 1: block
        if restrict_recs:
            names = ', '.join(restrict_recs.mapped('display_name'))
            raise UserError(_(
                'The following records cannot be edited in their '
                'current approval status:\n%s\n\n'
                'Editing is only allowed in Draft status.',
                names,
            ))

        # Normal records — write through
        if normal_recs:
            write_ctx = {'skip_dyn_approval_check': True}
            write_ctx.update(self._mail_safe_context())
            super(
                type(self),
                normal_recs.with_context(**write_ctx),
            ).write(vals)

        # Mode 2: re-approve
        if re_approve_recs:
            # Capture previous approval states before write
            prev_states = {
                rec.id: rec.dyn_approval_state for rec in re_approve_recs
            }
            write_ctx = {'skip_dyn_approval_check': True}
            write_ctx.update(self._mail_safe_context())
            super(
                type(self),
                re_approve_recs.with_context(**write_ctx),
            ).write(vals)
            for rec in re_approve_recs:
                config = rec._get_dyn_approval_config()
                if config:
                    prev_state = prev_states.get(rec.id, 'approved')
                    try:
                        rec._trigger_re_approval(config, prev_state=prev_state)
                    except Exception:
                        rec._trigger_re_approval_safe(config, prev_state=prev_state)

        return True

    def _has_mail_thread(self):
        """Check if this model properly supports mail.thread."""
        return 'message_ids' in self._fields

    def message_subscribe(self, partner_ids=None, subtype_ids=None):
        """Override PUBLIC subscribe method to silently skip
        partners already following. This is the entry point for
        ALL subscription paths (message_post, activity_schedule,
        manual subscribe) so it catches every case.
        Overriding the public method instead of _message_subscribe
        ensures correct MRO precedence over mail.thread."""
        if not self._has_mail_thread():
            return True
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

    # ------------------------------------------------------------------
    # Safe notification helpers (dedup followers / activities / posts)
    # ------------------------------------------------------------------

    def _safe_activity_schedule_for_users(self, users, act_type_xmlid,
                                          summary='', note=''):
        """Schedule activities for the given users, skipping users
        who already have a pending activity of the same type on
        this record."""
        self.ensure_one()
        if not self._has_mail_thread():
            return
        existing = self.env['mail.activity'].sudo().search([
            ('res_model', '=', self._name),
            ('res_id', '=', self.id),
            ('activity_type_id', '=',
             self.env.ref(act_type_xmlid, raise_if_not_found=False).id
             if isinstance(act_type_xmlid, str) else act_type_xmlid),
            ('user_id', 'in', users.ids),
        ]).mapped('user_id').ids
        for user in users:
            if user.id in existing:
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

    def _safe_post(self, body, partner_ids=None, **kwargs):
        """Post a chatter message without duplicating followers.
        Always uses mail_create_nosubscribe context and deduplicates
        partner_ids before posting."""
        self.ensure_one()
        if not self._has_mail_thread():
            return
        # Deduplicate partner_ids
        if partner_ids:
            partner_ids = list(set(partner_ids))
        ctx = {'mail_create_nosubscribe': True}
        try:
            with self.env.cr.savepoint():
                self.with_context(**ctx).message_post(
                    body=body,
                    partner_ids=partner_ids or [],
                    **kwargs,
                )
        except Exception:
            pass

    def _mail_safe_context(self):
        """Return context dict to suppress mail operations.
        Returns empty dict for models without mail.thread."""
        if self._has_mail_thread():
            return {
                'mail_create_nosubscribe': True,
                'mail_create_nolog': True,
                'mail_auto_subscribe_no_notify': True,
                'tracking_disable': True,
            }
        return {}

    def _approval_write_context(self):
        """Return context dict for approval-internal writes on self.
        Combines skip_dyn_approval_check with mail-safe keys."""
        ctx = {'skip_dyn_approval_check': True}
        ctx.update(self._mail_safe_context())
        return ctx

    def _safe_message_post(self, request=None, **kwargs):
        """Post a chatter message on self if possible, otherwise
        fall back to the approval request record.
        Uses savepoint to protect the transaction."""
        self.ensure_one()
        req = request or self.dyn_approval_request_id
        if self._has_mail_thread():
            try:
                with self.env.cr.savepoint():
                    self.with_context(
                        mail_create_nosubscribe=True,
                    ).message_post(**kwargs)
                return
            except Exception:
                pass
        if req:
            try:
                with self.env.cr.savepoint():
                    req.with_context(
                        mail_create_nosubscribe=True,
                    ).message_post(**kwargs)
            except Exception:
                pass

    def _trigger_re_approval(self, config, prev_state='approved'):
        """Create a new approval request after an edit on a draft or
        approved record. Optionally archives the record based on config."""
        self.ensure_one()
        ctx = self._approval_write_context()

        # Cancel any lingering pending request
        if (
            self.dyn_approval_request_id
            and self.dyn_approval_request_id.state == 'pending'
        ):
            self.dyn_approval_request_id.write({'state': 'cancelled'})

        # Archive if configured (skip for draft — nothing to archive)
        if config.archive_on_edit and prev_state == 'approved':
            self.with_context(**ctx).write({'active': False})

        # Create new approval request
        request = self.env['dynamic.approval.request'].with_context(
            mail_create_nolog=True,
        ).create({
            'config_id': config.id,
            'res_model': self._name,
            'res_id': self.id,
            'request_user_id': self.env.user.id,
        })

        self.with_context(**ctx).write({
            'dyn_approval_request_id': request.id,
            'dyn_approval_state': 'pending',
        })

        # Post audit trail on the APPROVAL REQUEST
        from markupsafe import Markup
        archive_text = (
            ' and has been archived' if config.archive_on_edit else ''
        )
        was_draft = prev_state == 'draft'
        was_rejected = prev_state == 'rejected'
        if was_draft:
            action_text = 'Record was edited — approval triggered'
        elif was_rejected:
            action_text = 'Record was edited after rejection — new approval triggered'
        else:
            action_text = (
                'Record was edited%s — pending re-approval' % archive_text
            )
        try:
            with self.env.cr.savepoint():
                request.with_context(mail_create_nosubscribe=True).message_post(
                    body=Markup(
                        '%s. '
                        'Edited by <strong>%s</strong>.'
                    ) % (action_text, self.env.user.name),
                    message_type='notification',
                    subtype_xmlid='mail.mt_note',
                )
        except Exception:
            pass

        try:
            with self.env.cr.savepoint():
                request.with_context(
                    mail_create_nosubscribe=True,
                )._notify_current_approvers()
        except Exception:
            pass

    def _trigger_re_approval_safe(self, config, prev_state='approved'):
        """Minimal fallback — creates the approval request without
        any message_post or activity operations."""
        self.ensure_one()
        ctx = self._approval_write_context()

        # Cancel any lingering pending request
        if (
            self.dyn_approval_request_id
            and self.dyn_approval_request_id.state == 'pending'
        ):
            self.dyn_approval_request_id.write({'state': 'cancelled'})

        # Archive if configured (skip for draft — nothing to archive)
        if config.archive_on_edit and prev_state == 'approved':
            self.with_context(**ctx).write({'active': False})

        # Create new approval request (no log)
        request = self.env['dynamic.approval.request'].with_context(
            mail_create_nolog=True,
        ).create({
            'config_id': config.id,
            'res_model': self._name,
            'res_id': self.id,
            'request_user_id': self.env.user.id,
        })

        self.with_context(**ctx).write({
            'dyn_approval_request_id': request.id,
            'dyn_approval_state': 'pending',
        })

    # ------------------------------------------------------------------
    # Create override — auto-trigger
    # ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        skip = self.env.context.get('skip_dyn_approval_check')

        # Gate: only engage the approval module when it is configured
        # for this model. When unconfigured, fall straight through to a
        # normal create so nothing from the approval module runs (no
        # access checks, no mail suppression, no auto-trigger).
        if not skip and not self._dyn_approval_is_configured():
            return super().create(vals_list)

        # Check create group access against vals_list
        if not skip:
            self._check_create_group_access(vals_list)

        # Suppress mail operations during create to prevent
        # duplicate follower errors (only for mail.thread models)
        mail_ctx = self._mail_safe_context()
        if mail_ctx:
            self = self.with_context(**mail_ctx)

        records = super().create(vals_list)

        if skip:
            return records

        for rec in records:
            config = rec._get_dyn_approval_config()
            if not config or not config.has_approval or not config.line_ids:
                continue

            # Always apply on-create vals (e.g. archive product)
            create_vals = rec._approval_on_create_vals()
            if create_vals:
                rec.with_context(**rec._approval_write_context()).write(
                    create_vals)

            # When approval_on_edit is configured, do NOT auto-trigger
            # on create — approval will start either via "Submit for
            # Approval" button or automatically on the first edit.
            if config.approval_on_edit:
                continue

            # Auto-trigger approval only if configured
            if rec._approval_auto_trigger():
                try:
                    with self.env.cr.savepoint():
                        rec._auto_trigger_approval(config)
                except Exception:
                    try:
                        rec._auto_trigger_approval_safe(config)
                    except Exception:
                        pass

        return records

    # ------------------------------------------------------------------
    # Create access check — evaluates domain against vals
    # ------------------------------------------------------------------

    @api.model
    def _check_create_group_access(self, vals_list):
        """Check create access by evaluating approval config domains
        against vals_list. Each vals dict is matched against configs
        to find the applicable access rules."""
        if getattr(_group_check_lock, 'active', False):
            return
        _group_check_lock.active = True
        try:
            self._do_check_create_group_access(vals_list)
        except RecursionError:
            pass
        finally:
            _group_check_lock.active = False

    @api.model
    def _do_check_create_group_access(self, vals_list):
        """Actual create access check. Evaluates record_domain from
        each config against the vals dict to find the matching config,
        then checks the user's group membership."""
        uid = self.env.uid
        if uid == 1:
            return

        # Admin check
        self.env.cr.execute("""
            SELECT 1 FROM res_groups_users_rel
            WHERE uid = %s AND gid = (
                SELECT res_id FROM ir_model_data
                WHERE module = 'base' AND name = 'group_system'
                LIMIT 1
            ) LIMIT 1
        """, (uid,))
        if self.env.cr.fetchone():
            return

        # Fetch all access configs for this model
        self.env.cr.execute("""
            SELECT c.id, c.record_domain,
                EXISTS(SELECT 1 FROM dyn_approval_config_create_groups_rel
                       WHERE config_id = c.id) AS has_create
            FROM dynamic_approval_config c
            WHERE c.model_name = %s
              AND c.active = TRUE
              AND c.company_id = %s
              AND c.config_type IN ('access', 'both')
            ORDER BY c.record_domain DESC NULLS LAST, c.id
        """, (self._name, self.env.company.id))
        config_rows = self.env.cr.fetchall()
        if not config_rows:
            return

        from odoo.tools.safe_eval import safe_eval

        if not isinstance(vals_list, list):
            vals_list = [vals_list]

        for vals in vals_list:
            matched_config_id = None
            has_create = False

            for row in config_rows:
                config_id, domain_str, row_has_create = row
                domain_str = (domain_str or '').strip()

                if not domain_str or domain_str == '[]':
                    matched_config_id = config_id
                    has_create = row_has_create
                    break

                try:
                    parsed = safe_eval(domain_str)
                    if not parsed:
                        matched_config_id = config_id
                        has_create = row_has_create
                        break
                    if self._match_domain_against_vals(parsed, vals):
                        matched_config_id = config_id
                        has_create = row_has_create
                        break
                except Exception:
                    continue

            if not matched_config_id:
                continue

            if not has_create:
                continue

            # Check override groups
            self.env.cr.execute("""
                SELECT 1 FROM res_groups_users_rel gur
                WHERE gur.uid = %s
                  AND gur.gid IN (
                      SELECT group_id
                      FROM dyn_approval_config_override_groups_rel
                      WHERE config_id = %s
                  )
                LIMIT 1
            """, (uid, matched_config_id))
            if self.env.cr.fetchone():
                continue

            # Check if user belongs to any allowed create group
            self.env.cr.execute("""
                SELECT 1 FROM res_groups_users_rel gur
                WHERE gur.uid = %s
                  AND gur.gid IN (
                      SELECT group_id
                      FROM dyn_approval_config_create_groups_rel
                      WHERE config_id = %s
                  )
                LIMIT 1
            """, (uid, matched_config_id))

            if not self.env.cr.fetchone():
                raise UserError(
                    'You do not have permission to create '
                    'this record.\n\n'
                    'Please contact your administrator.'
                )

    @api.model
    def _match_domain_against_vals(self, domain, vals):
        """Evaluate an Odoo domain against a vals dict.
        Supports basic operators: =, !=, >, <, >=, <=, in, not in,
        ilike, like, not ilike, not like.
        Returns True if the vals match the domain, False otherwise.
        Only handles simple leaf conditions (no dotted paths)."""
        import operator as op

        OP_MAP = {
            '=': lambda a, b: a == b,
            '!=': lambda a, b: a != b,
            '>': lambda a, b: a is not None and b is not None and a > b,
            '<': lambda a, b: a is not None and b is not None and a < b,
            '>=': lambda a, b: a is not None and b is not None and a >= b,
            '<=': lambda a, b: a is not None and b is not None and a <= b,
            'in': lambda a, b: a in b if isinstance(b, (list, tuple)) else a == b,
            'not in': lambda a, b: a not in b if isinstance(b, (list, tuple)) else a != b,
            'ilike': lambda a, b: (
                b.lower() in (a or '').lower() if isinstance(a, str) and isinstance(b, str) else False
            ),
            'like': lambda a, b: (
                b in (a or '') if isinstance(a, str) and isinstance(b, str) else False
            ),
            'not ilike': lambda a, b: (
                b.lower() not in (a or '').lower() if isinstance(a, str) and isinstance(b, str) else True
            ),
            'not like': lambda a, b: (
                b not in (a or '') if isinstance(a, str) and isinstance(b, str) else True
            ),
        }

        # Parse domain into a stack (handle &, |, ! operators)
        # Simplified: treat as AND unless | is found
        stack = []
        i = 0
        while i < len(domain):
            item = domain[i]
            if item == '&':
                i += 1
                continue
            elif item == '|':
                # Evaluate next two leaves as OR
                if i + 2 < len(domain):
                    left = domain[i + 1]
                    right = domain[i + 2]
                    left_res = self._eval_domain_leaf(left, vals, OP_MAP)
                    right_res = self._eval_domain_leaf(right, vals, OP_MAP)
                    stack.append(left_res or right_res)
                    i += 3
                    continue
            elif item == '!':
                if i + 1 < len(domain):
                    leaf = domain[i + 1]
                    stack.append(not self._eval_domain_leaf(leaf, vals, OP_MAP))
                    i += 2
                    continue
            elif isinstance(item, (list, tuple)) and len(item) == 3:
                stack.append(self._eval_domain_leaf(item, vals, OP_MAP))
            i += 1

        return all(stack) if stack else True

    @api.model
    def _eval_domain_leaf(self, leaf, vals, op_map):
        """Evaluate a single domain leaf (field, operator, value)
        against a vals dict."""
        if not isinstance(leaf, (list, tuple)) or len(leaf) != 3:
            return True  # Can't evaluate, assume match
        field_name, operator, value = leaf
        # Skip dotted paths (relational) — can't eval from vals
        if '.' in str(field_name):
            return True  # Can't evaluate, assume match
        record_val = vals.get(field_name)
        func = op_map.get(operator)
        if not func:
            return True  # Unknown operator, assume match
        try:
            return func(record_val, value)
        except Exception:
            return True  # Eval error, assume match

    def _auto_trigger_approval(self, config):
        """Create approval request and notify after record creation.
        Note: _approval_on_create_vals is applied in create() before
        this method is called."""
        request = self.env['dynamic.approval.request'].with_context(
            mail_create_nosubscribe=True,
            mail_create_nolog=True,
            mail_auto_subscribe_no_notify=True,
            tracking_disable=True,
        ).create({
            'config_id': config.id,
            'res_model': self._name,
            'res_id': self.id,
            'request_user_id': self.env.user.id,
        })
        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_request_id': request.id,
            'dyn_approval_state': 'pending',
        })
        try:
            with self.env.cr.savepoint():
                request.with_context(
                    mail_create_nosubscribe=True,
                )._notify_current_approvers()
        except Exception:
            pass

    def _auto_trigger_approval_safe(self, config):
        """Minimal fallback: create approval request with zero mail
        operations. Used when _auto_trigger_approval fails.
        Note: _approval_on_create_vals is applied in create() before
        this method is called."""
        self_ctx = self._approval_write_context()
        # Request model always has mail.thread — suppress its mail ops
        request_ctx = {
            'skip_dyn_approval_check': True,
            'tracking_disable': True,
            'mail_create_nosubscribe': True,
            'mail_create_nolog': True,
            'mail_auto_subscribe_no_notify': True,
            'no_reset_password': True,
        }

        request = self.env['dynamic.approval.request'].with_context(
            **request_ctx
        ).create({
            'config_id': config.id,
            'res_model': self._name,
            'res_id': self.id,
            'request_user_id': self.env.user.id,
        })
        self.with_context(**self_ctx).write({
            'dyn_approval_request_id': request.id,
            'dyn_approval_state': 'pending',
        })

    def unlink(self):
        """Check delete group access before deleting."""
        if not self.env.context.get('skip_dyn_approval_check'):
            self._check_group_access('delete')
        return super().unlink()

    # ------------------------------------------------------------------
    # Manual actions
    # ------------------------------------------------------------------

    def action_submit_for_dyn_approval(self):
        """Manually submit the record for approval."""
        self.ensure_one()
        if (
            self.dyn_approval_state == 'changes_required'
            and self.dyn_approval_request_id
        ):
            self.dyn_approval_request_id.action_resubmit()
            self.with_context(**self._approval_write_context()).write({
                'dyn_approval_state': 'pending',
            })
            return True
        if self.dyn_approval_state != 'draft':
            raise UserError(_('This record is not in draft state.'))

        config = self._get_dyn_approval_config()
        if not config or not config.has_approval:
            raise UserError(_(
                'No approval configuration found for this model. '
                'Please contact your administrator.'
            ))
        if not config.line_ids:
            raise UserError(_(
                'The approval configuration has no approval levels.'
            ))

        request = self.env['dynamic.approval.request'].with_context(
            mail_create_nosubscribe=True,
            mail_create_nolog=True,
        ).create({
            'config_id': config.id,
            'res_model': self._name,
            'res_id': self.id,
            'request_user_id': self.env.user.id,
        })

        if request.res_model == 'tk.material.requisition':
            mr = self.action_send_for_approval()

        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_request_id': request.id,
            'dyn_approval_state': 'pending',
        })
        try:
            with self.env.cr.savepoint():
                request.with_context(
                    mail_create_nosubscribe=True,
                )._notify_current_approvers()
        except Exception:
            pass
        return True

    def action_dyn_approve(self):
        self.ensure_one()
        if not self.dyn_approval_request_id:
            raise UserError(_('No approval request found.'))
        self.dyn_approval_request_id.action_approve()

    def action_dyn_reject(self):
        """Open the rejection wizard to capture remark."""
        self.ensure_one()
        if not self.dyn_approval_request_id:
            raise UserError(_('No approval request found.'))
        wizard = self.env['dynamic.approval.reject.wizard'].create({
            'request_id': self.dyn_approval_request_id.id,
        })
        return {
            'type': 'ir.actions.act_window',
            'name': _('Reject Approval'),
            'res_model': 'dynamic.approval.reject.wizard',
            'res_id': wizard.id,
            'view_mode': 'form',
            'target': 'new',
        }

    def action_dyn_request_changes(self):
        """Open the 'Request Changes' wizard to return the record to
        the requester for correction (distinct from Reject)."""
        self.ensure_one()
        if not self.dyn_approval_request_id:
            raise UserError(_('No approval request found.'))
        return self.dyn_approval_request_id.action_open_changes_wizard()

    def action_dyn_send_for_signature(self):
        """Open the Sign app's send wizard, pre-linked to this
        record, so the resulting document is tracked as this
        request's required signature."""
        self.ensure_one()
        if not self.dyn_approval_request_id:
            raise UserError(_('No approval request found.'))
        return self.dyn_approval_request_id.action_send_for_signature()

    def action_dyn_escalate(self):
        """Open the escalation wizard to capture remark."""
        self.ensure_one()
        if not self.dyn_approval_request_id:
            raise UserError(_('No approval request found.'))
        wizard = self.env['dynamic.approval.escalate.wizard'].create({
            'request_id': self.dyn_approval_request_id.id,
        })
        return {
            'type': 'ir.actions.act_window',
            'name': _('Escalate Approval'),
            'res_model': 'dynamic.approval.escalate.wizard',
            'res_id': wizard.id,
            'view_mode': 'form',
            'target': 'new',
        }

    def action_cancel_dyn_approval(self):
        self.ensure_one()
        if not self.dyn_approval_request_id:
            raise UserError(_('No approval request found.'))
        self.dyn_approval_request_id.action_cancel()
        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'draft',
        })

    def action_view_dyn_approval_request(self):
        self.ensure_one()
        if not self.dyn_approval_request_id:
            raise UserError(_('No approval request exists.'))
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'dynamic.approval.request',
            'res_id': self.dyn_approval_request_id.id,
            'view_mode': 'form',
            'target': 'current',
        }

    # ------------------------------------------------------------------
    # Callbacks from dynamic.approval.request
    # ------------------------------------------------------------------

    def _on_approval_approved(self, request):
        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'approved',
        })

    def _on_approval_rejected(self, request):
        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'rejected',
        })

    def _on_approval_changes_requested(self, request):
        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'changes_required',
        })

    def _on_approval_cancelled(self, request):
        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'draft',
        })
