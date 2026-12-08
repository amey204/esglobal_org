from datetime import timedelta
import logging

from markupsafe import Markup
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError

_logger = logging.getLogger(__name__)


class ApprovalLevelTiming(models.Model):
    _inherit = 'dynamic.approval.config.line'

    approval_hours = fields.Float(string='Approval Time (Hours)', default=0,
        help='Time from activation of this level. Zero leaves it without a deadline. All approvers in this level share this duration and deadline.')
    escalation_delay_hours = fields.Float(string='Escalation Delay (Hours)', default=0,
        help='Grace period after the deadline. Zero transfers authority immediately when overdue, if a next level exists.')
    approver_timing_ids = fields.One2many('dynamic.approval.approver.timing', 'config_line_id', string='Individual Timelines')

    @api.constrains('approval_hours', 'escalation_delay_hours')
    def _check_timeline_hours(self):
        for rec in self:
            if rec.approval_hours < 0 or rec.escalation_delay_hours < 0:
                raise ValidationError(_('Approval and escalation hours cannot be negative.'))

    def action_open_individual_timelines(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Approval Level Timeline'),
            'res_model': self._name, 'res_id': self.id,
            'views': [(self.env.ref('dynamic_approval_workflow.approval_level_timing_form').id, 'form')],
            'target': 'new',
        }


class ApprovalPersonTiming(models.Model):
    _name = 'dynamic.approval.approver.timing'
    _description = 'Individual Approver Timing'
    _rec_name = 'user_id'

    config_line_id = fields.Many2one('dynamic.approval.config.line', required=True, ondelete='cascade')
    user_id = fields.Many2one('res.users', string='Approver', required=True)
    approval_hours = fields.Float(string='Approval Time (Hours)', required=True, default=24)
    escalation_delay_hours = fields.Float(string='Escalation Delay (Hours)', default=0)
    _level_user_unique = models.Constraint(
        'UNIQUE(config_line_id, user_id)',
        'Only one timing per approver and level is allowed.',
    )

    @api.constrains('approval_hours', 'escalation_delay_hours', 'user_id', 'config_line_id')
    def _check_values(self):
        for rec in self:
            if rec.approval_hours <= 0 or rec.escalation_delay_hours < 0:
                raise ValidationError(_('Individual approval time must be positive and escalation delay cannot be negative.'))
            users = rec.config_line_id.approver_ids | rec.config_line_id.group_ids.mapped('all_user_ids')
            if rec.user_id not in users:
                raise ValidationError(_('Select a user assigned to this approval level, directly or through a group.'))


class ApprovalTimeline(models.Model):
    _name = 'dynamic.approval.timeline'
    _description = 'Per Approver Request Timeline'
    _order = 'cycle, level, id'
    _rec_name = 'original_user_id'

    request_id = fields.Many2one('dynamic.approval.request', required=True, ondelete='cascade', index=True)
    cycle = fields.Integer(readonly=True)
    level = fields.Integer(readonly=True)
    level_name = fields.Char(readonly=True)
    config_line_id = fields.Many2one('dynamic.approval.config.line', ondelete='set null', readonly=True)
    original_user_id = fields.Many2one('res.users', string='Assigned Approver', required=True, readonly=True)
    takeover_user_ids = fields.Many2many('res.users', 'dyn_timeline_takeover_rel', string='Next Approvers', readonly=True)
    approval_hours = fields.Float(string='Allowed Hours', readonly=True)
    escalation_delay_hours = fields.Float(string='Grace Hours', readonly=True)
    started_at = fields.Datetime(string='Started On', readonly=True)
    deadline = fields.Datetime(string='Approval Deadline', readonly=True)
    escalation_at = fields.Datetime(string='Escalation Time', readonly=True)
    overdue_notified_at = fields.Datetime(readonly=True)
    handed_over_at = fields.Datetime(string='Handover Recorded On', readonly=True)
    approved_by_id = fields.Many2one('res.users', string='Actually Approved By', readonly=True)
    approved_at = fields.Datetime(string='Approved On', readonly=True)
    state = fields.Selection([('waiting', 'Waiting'), ('pending', 'Under Approval'),
        ('approved', 'Approved'), ('not_required', 'Not Required'), ('closed', 'Closed')], default='waiting', readonly=True)
    due_status = fields.Selection([('waiting', 'Waiting'), ('pending', 'Under Approval'),
        ('overdue', 'Overdue'), ('escalated', 'Overdue / Escalated'), ('approved', 'Approved'),
        ('not_required', 'Not Required'), ('closed', 'Closed')], compute='_compute_timeline_status', string='Due Status')
    responsible_user_ids = fields.Many2many('res.users', compute='_compute_timeline_status', string='Pending With')
    can_approve = fields.Boolean(compute='_compute_timeline_status')

    # Keep individual decision records for authorization and audit; display one
    # aggregate row per level, with a common clock for all its assignments.
    level_assigned_user_ids = fields.Many2many('res.users', compute='_compute_level_display', string='Assigned Approvers')
    level_approved_user_ids = fields.Many2many('res.users', compute='_compute_level_display', string='Approved By')
    level_pending_user_ids = fields.Many2many('res.users', compute='_compute_level_display', string='Pending With')
    level_due_status = fields.Selection(related=False, selection=[('waiting', 'Waiting'), ('pending', 'Under Approval'),
        ('overdue', 'Overdue'), ('escalated', 'Overdue / Escalated'), ('approved', 'Approved'),
        ('closed', 'Closed')], compute='_compute_level_display', string='Level Status')

    @api.depends('request_id.timeline_ids.state', 'request_id.timeline_ids.deadline',
                 'request_id.timeline_ids.escalation_at', 'request_id.timeline_ids.approved_by_id',
                 'request_id.delegate_ids.state', 'request_id.state')
    def _compute_level_display(self):
        for row in self:
            siblings = row.request_id.timeline_ids.filtered(lambda r: r.cycle == row.cycle and r.level == row.level)
            pending = siblings.filtered(lambda r: r.state == 'pending')
            statuses = pending.mapped('due_status')
            row.level_assigned_user_ids = siblings.mapped('original_user_id')
            row.level_approved_user_ids = siblings.mapped('approved_by_id')
            row.level_pending_user_ids = pending.mapped('responsible_user_ids')
            row.level_due_status = ('escalated' if 'escalated' in statuses else 'overdue' if 'overdue' in statuses
                else 'pending' if pending else 'waiting' if any(r.state == 'waiting' for r in siblings)
                else 'approved' if all(r.state in ('approved', 'not_required') for r in siblings) else 'closed')

    def _is_transferred(self, now=None):
        self.ensure_one()
        return bool(self.state == 'pending' and self.escalation_at
                    and self.takeover_user_ids and (now or fields.Datetime.now()) >= self.escalation_at)

    def _responsible_users(self):
        self.ensure_one()
        if self.state != 'pending' or self.request_id.state != 'pending':
            return self.env['res.users']
        if self._is_transferred():
            return self.takeover_user_ids
        users = self.original_user_id
        today = fields.Date.context_today(self)
        users |= self.config_line_id.alternate_ids.filtered(
            lambda a: a.state == 'active' and a.date_from <= today and (not a.date_to or a.date_to >= today)
        ).mapped('user_id')
        users |= self.request_id.delegate_ids.filtered(
            lambda d: d.state == 'active' and d.level == self.level and d.delegated_by_id == self.original_user_id
        ).mapped('delegate_user_id')
        return users

    @api.depends('state', 'deadline', 'escalation_at', 'takeover_user_ids', 'request_id.state',
                 'request_id.delegate_ids.state', 'approved_by_id')
    @api.depends_context('uid')
    def _compute_timeline_status(self):
        now = fields.Datetime.now()
        for row in self:
            row.due_status = row.state
            if row.state == 'pending':
                if row._is_transferred(now):
                    row.due_status = 'escalated'
                elif row.deadline and now >= row.deadline:
                    row.due_status = 'overdue'
            row.responsible_user_ids = row._responsible_users()
            row.can_approve = row.request_id._timeline_user_allowed(self.env.user, row)

    def action_approve(self):
        self.ensure_one()
        self.request_id.check_access('write')
        return self.request_id._approve_timeline_slot(self.id)


class ApprovalRequestTimeline(models.Model):
    _inherit = 'dynamic.approval.request'

    timeline_ids = fields.One2many('dynamic.approval.timeline', 'request_id', string='Approver Timeline', readonly=True)
    timeline_cycle = fields.Integer(default=1, readonly=True)
    timeline_status = fields.Selection([('waiting', 'Waiting'), ('pending', 'Under Approval'),
        ('overdue', 'Overdue'), ('escalated', 'Overdue / Escalated'), ('approved', 'Approved'),
        ('closed', 'Closed')], compute='_compute_timeline_summary', string='Approval Due Status')
    timeline_deadline = fields.Datetime(compute='_compute_timeline_summary', string='Next Approval Deadline')

    level_timing_applied = fields.Boolean(default=False, readonly=True)
    level_timeline_ids = fields.One2many('dynamic.approval.timeline', compute='_compute_level_timeline_ids', string='Level Timeline')

    @api.depends('timeline_ids', 'timeline_ids.cycle', 'timeline_ids.level')
    def _compute_level_timeline_ids(self):
        for req in self:
            seen = set()
            representatives = self.env['dynamic.approval.timeline']
            for row in req.timeline_ids.sorted(lambda r: (r.cycle, r.level, r.id)):
                key = (row.cycle, row.level)
                if key not in seen:
                    representatives |= row
                    seen.add(key)
            req.level_timeline_ids = representatives

    def _normalize_level_timing(self):
        # Existing pending requests adopt the configured level duration, measured
        # from their original activation. Completed cycles retain their audit data.
        for req in self.filtered(lambda r: not r.level_timing_applied and r.state == 'pending'):
            rows = req.timeline_ids.filtered(lambda r: r.cycle == req.timeline_cycle)
            for level_index in set(rows.mapped('level')):
                siblings = rows.filtered(lambda r: r.level == level_index)
                if not any(r.state in ('pending', 'waiting') for r in siblings):
                    continue
                config = siblings[:1].config_line_id
                starts = [r.started_at for r in siblings if r.started_at]
                started = min(starts) if starts else False
                hours = config.approval_hours
                grace = config.escalation_delay_hours
                deadline = started + timedelta(hours=hours) if started and hours else False
                siblings.sudo().write({'approval_hours': hours, 'escalation_delay_hours': grace,
                    'started_at': started, 'deadline': deadline,
                    'escalation_at': deadline + timedelta(hours=grace) if deadline else False})
            req.sudo().level_timing_applied = True

    def _active_timeline(self):
        self.ensure_one()
        return self.timeline_ids.filtered(lambda r: r.cycle == self.timeline_cycle and r.level == self.current_level)

    def _timeline_user_allowed(self, user, row=None):
        self.ensure_one()
        if self.state != 'pending' or (self.config_id.restrict_creator_approval and user == self.request_user_id):
            return False
        source = self._get_source_record()
        if source.exists() and hasattr(source, '_approval_override_only_approve') and source._approval_override_only_approve() and not self._user_has_override_rights(user):
            return False
        rows = row if row is not None else self._active_timeline()
        return any(r.cycle == self.timeline_cycle and r.level == self.current_level and user in r._responsible_users() for r in rows)

    @api.depends('timeline_ids.state', 'timeline_ids.deadline', 'timeline_ids.escalation_at', 'state', 'current_level', 'timeline_cycle')
    def _compute_timeline_summary(self):
        for req in self:
            rows = req._active_timeline().filtered(lambda r: r.state == 'pending')
            statuses = rows.mapped('due_status')
            req.timeline_status = ('approved' if req.state == 'approved' else 'closed' if req.state != 'pending'
                else 'escalated' if 'escalated' in statuses else 'overdue' if 'overdue' in statuses else 'pending')
            deadlines = [r.deadline for r in rows if r.deadline]
            req.timeline_deadline = min(deadlines) if deadlines else False

    def _initialize_timeline(self):
        self._normalize_level_timing()
        for req in self:
            if req.timeline_ids.filtered(lambda r: r.cycle == req.timeline_cycle):
                continue
            levels = req.config_id.line_ids.sorted('sequence')
            if not levels:
                continue
            values = []
            for index, level in enumerate(levels):
                users = level.approver_ids | level.group_ids.mapped('all_user_ids')
                next_users = levels[index + 1].effective_approver_ids if index + 1 < len(levels) else self.env['res.users']
                if req.config_id.restrict_creator_approval:
                    next_users -= req.request_user_id
                for user in users:
                    previous = req.line_ids.filtered(lambda h: h.approval_cycle == req.timeline_cycle and h.level == index and h.approver_id == user and h.state == 'approved')[:1]
                    values.append({'request_id': req.id, 'cycle': req.timeline_cycle, 'level': index,
                        'level_name': level.name, 'config_line_id': level.id, 'original_user_id': user.id,
                        'takeover_user_ids': [(6, 0, (next_users - user).ids)],
                        'approval_hours': level.approval_hours,
                        'escalation_delay_hours': level.escalation_delay_hours,
                        'approved_by_id': previous.approver_id.id if previous else False,
                        'approved_at': previous.date if previous else False,
                        'state': 'approved' if previous else 'closed' if index < req.current_level else 'waiting'})
            self.env['dynamic.approval.timeline'].sudo().create(values)
            req._activate_timeline()
            req.sudo().level_timing_applied = True

    def _activate_timeline(self):
        for req in self.filtered(lambda r: r.state == 'pending'):
            now = fields.Datetime.now()
            for row in req._active_timeline().filtered(lambda r: r.state == 'waiting'):
                deadline = now + timedelta(hours=row.approval_hours) if row.approval_hours else False
                row.sudo().write({'state': 'pending', 'started_at': now, 'deadline': deadline,
                    'escalation_at': deadline + timedelta(hours=row.escalation_delay_hours) if deadline else False})

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._initialize_timeline()
        return records

    def write(self, vals):
        restarting = self.filtered(lambda r: r.state != 'pending') if vals.get('state') == 'pending' else self.browse()
        result = super().write(vals)
        for req in restarting:
            req.timeline_ids.filtered(lambda r: r.state in ('pending', 'waiting')).sudo().write({'state': 'closed'})
            super(ApprovalRequestTimeline, req).write({'timeline_cycle': req.timeline_cycle + 1})
            req._initialize_timeline()
        if 'current_level' in vals:
            self._activate_timeline()
        if vals.get('state') and vals['state'] != 'pending':
            self.mapped('timeline_ids').filtered(lambda r: r.state in ('pending', 'waiting')).sudo().write({'state': 'closed'})
        return result

    def _get_all_current_approvers(self):
        if self._active_timeline():
            users = self.env['res.users']
            for row in self._active_timeline():
                users |= row._responsible_users()
            return users
        return super()._get_all_current_approvers()

    @api.depends('timeline_ids.state', 'timeline_ids.handed_over_at', 'timeline_cycle',
                 'delegate_ids.state', 'delegate_ids.delegate_user_id')
    def _compute_approver_ids(self):
        super()._compute_approver_ids()

    @api.depends('timeline_ids.state', 'timeline_ids.handed_over_at', 'current_level', 'state', 'timeline_cycle')
    @api.depends_context('uid')
    def _compute_can_approve(self):
        super()._compute_can_approve()
        for req in self.filtered(lambda r: r._active_timeline()):
            req.can_approve = req._timeline_user_allowed(self.env.user)

    @api.depends('timeline_ids.state', 'timeline_ids.handed_over_at', 'current_level', 'state', 'timeline_cycle')
    def _compute_current_level_info(self):
        super()._compute_current_level_info()
        for req in self.filtered(lambda r: r._active_timeline()):
            req.current_approver_ids = req._get_all_current_approvers()

    def action_approve(self):
        self.ensure_one()
        if not self._active_timeline():
            return super().action_approve()
        return self._approve_timeline_slot()

    def _approve_timeline_slot(self, row_id=None):
        self.ensure_one()
        self.check_access('write')
        # Serialize decisions and handovers for this request.
        self.env.cr.execute('SELECT id FROM dynamic_approval_request WHERE id = %s FOR UPDATE', [self.id])
        self.invalidate_recordset()
        self.timeline_ids.invalidate_recordset()
        rows = self._active_timeline().filtered(lambda r: self._timeline_user_allowed(self.env.user, r))
        row = rows.filtered(lambda r: r.id == row_id) if row_id else rows[:1]
        if not row:
            raise AccessError(_('This approval belongs to another approver or has already been completed.'))
        row.ensure_one()
        self._process_timeline_due()
        now = fields.Datetime.now()
        row.sudo().write({'state': 'approved', 'approved_by_id': self.env.uid, 'approved_at': now})
        level = self._get_current_config_line()
        self.env['dynamic.approval.request.line'].create({'request_id': self.id, 'level': self.current_level,
            'level_name': row.level_name, 'approver_id': self.env.uid, 'state': 'approved',
            'note': _('Approved for assigned approver %s.', row.original_user_id.name)})
        body = Markup('<p>%s approved the step assigned to <strong>%s</strong> at %s.</p>') % (self.env.user.name, row.original_user_id.name, now)
        self._notify_approval_participants(body, _('Approval Recorded: %s', self.name))
        active = self._active_timeline()
        if level.approval_type == 'any' or all(r.state == 'approved' for r in active):
            active.filtered(lambda r: r.state == 'pending').sudo().write({'state': 'not_required'})
            self._advance_to_next_level()
        return True

    def action_reject(self, remark=''):
        if self._active_timeline() and not self._timeline_user_allowed(self.env.user):
            raise AccessError(_('Only the currently responsible approver can reject this request.'))
        return super().action_reject(remark=remark)

    def action_request_changes(self, remark=''):
        if self._active_timeline() and not self._timeline_user_allowed(self.env.user):
            raise AccessError(_('Only the currently responsible approver can return this request.'))
        return super().action_request_changes(remark=remark)

    def action_escalate(self, remark=''):
        if self._active_timeline():
            self.check_access('write')
            if self.env.user != self.request_user_id and not self._user_has_override_rights():
                raise AccessError(_('Only the requester or an approval manager can request escalation.'))
            self.env.cr.execute('SELECT id FROM dynamic_approval_request WHERE id = %s FOR UPDATE', [self.id])
            self.invalidate_recordset()
            self.timeline_ids.invalidate_recordset()
            self._process_timeline_due()
            return True
        return super().action_escalate(remark=remark)

    def _process_timeline_due(self):
        for req in self.filtered(lambda r: r.state == 'pending'):
            now = fields.Datetime.now()
            changed = False
            for row in req._active_timeline().filtered(lambda r: r.state == 'pending' and r.deadline and r.deadline <= now):
                transfer = row._is_transferred(now)
                if transfer and not row.handed_over_at:
                    row.sudo().write({'handed_over_at': now, 'overdue_notified_at': row.overdue_notified_at or now})
                    body = Markup('<p><strong>Overdue / Escalated:</strong> %s missed the deadline %s for %s. Approval rights now belong to %s. The original assignment is retained.</p>') % (row.original_user_id.name, row.deadline, row.level_name, ', '.join(row.takeover_user_ids.mapped('name')))
                    changed = True
                elif not row.overdue_notified_at:
                    row.sudo().write({'overdue_notified_at': now})
                    body = Markup('<p><strong>Overdue:</strong> %s missed the deadline %s for %s.</p>') % (row.original_user_id.name, row.deadline, row.level_name)
                else:
                    continue
                req._notify_approval_participants(body, _('Approval Overdue: %s', req.name))
            if changed:
                req._cleanup_approval_activities()
                req._notify_current_approvers()
            req._compute_approver_ids()
        return True

    @api.model
    def _cron_approver_timelines(self):
        requests = self.search([('state', '=', 'pending')])
        for req in requests:
            try:
                with self.env.cr.savepoint():
                    self.env.cr.execute('SELECT id FROM dynamic_approval_request WHERE id = %s FOR UPDATE', [req.id])
                    req.invalidate_recordset()
                    req.timeline_ids.invalidate_recordset()
                    if req.state != 'pending':
                        continue
                    req._initialize_timeline()
                    req._process_timeline_due()
            except Exception:
                _logger.exception('Unable to process approval timeline for request %s', req.id)
        return True

class ApprovalMixinTimeline(models.AbstractModel):
    _inherit = 'dynamic.approval.mixin'

    dyn_level_timeline_ids = fields.One2many(related='dyn_approval_request_id.level_timeline_ids', string='Level Timeline')
    dyn_timeline_ids = fields.One2many(related='dyn_approval_request_id.timeline_ids', string='Approver Timeline')
    dyn_timeline_status = fields.Selection(related='dyn_approval_request_id.timeline_status', string='Approval Due Status')
    dyn_timeline_deadline = fields.Datetime(related='dyn_approval_request_id.timeline_deadline', string='Next Approval Deadline')

    @api.depends('dyn_approval_request_id.timeline_ids.state',
                 'dyn_approval_request_id.timeline_ids.handed_over_at',
                 'dyn_approval_request_id.timeline_cycle')
    @api.depends_context('uid')
    def _compute_dyn_approval_flags(self):
        super()._compute_dyn_approval_flags()

    def _check_user_can_approve(self, req, user):
        if req._active_timeline():
            return req._timeline_user_allowed(user)
        return super()._check_user_can_approve(req, user)


class ApprovalDecisionCycle(models.Model):
    _inherit = 'dynamic.approval.request.line'

    approval_cycle = fields.Integer(string='Approval Cycle', default=1, readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('request_id'):
                vals.setdefault('approval_cycle', self.env['dynamic.approval.request'].browse(vals['request_id']).timeline_cycle)
        return super().create(vals_list)
