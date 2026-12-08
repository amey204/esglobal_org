from datetime import timedelta

from markupsafe import Markup

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class DynamicApprovalAlternate(models.Model):
    _name = 'dynamic.approval.alternate'
    _description = 'Alternate Approver'
    _order = 'date_from desc, id desc'
    _rec_name = 'name'

    config_id = fields.Many2one(
        comodel_name='dynamic.approval.config',
        string='Approval Configuration',
        related='config_line_id.config_id',
        store=True,
        readonly=True,
    )
    config_line_id = fields.Many2one(
        comodel_name='dynamic.approval.config.line',
        string='Approval Level',
        required=True,
        ondelete='cascade',
    )
    level_name = fields.Char(
        string='Level',
        related='config_line_id.name',
        store=True,
        readonly=True,
    )
    user_id = fields.Many2one(
        comodel_name='res.users',
        string='Alternate Approver',
        required=True,
        ondelete='restrict',
    )
    date_from = fields.Date(
        string='Valid From',
        required=True,
        default=fields.Date.context_today,
    )
    date_to = fields.Date(
        string='Valid Until',
        compute='_compute_date_to',
        store=True,
        readonly=False,
        help='Auto-computed from the configuration validity days. '
             'Can be overridden manually.',
    )
    added_by_id = fields.Many2one(
        comodel_name='res.users',
        string='Added By',
        default=lambda self: self.env.user,
        readonly=True,
    )
    state = fields.Selection(
        selection=[
            ('active', 'Active'),
            ('expired', 'Expired'),
            ('removed', 'Manually Removed'),
        ],
        string='Status',
        default='active',
        readonly=True,
    )
    removed_by_id = fields.Many2one(
        comodel_name='res.users',
        string='Removed By',
        readonly=True,
    )
    removed_date = fields.Datetime(
        string='Removed On',
        readonly=True,
    )
    removal_reason = fields.Char(
        string='Removal Reason',
        readonly=True,
    )
    company_id = fields.Many2one(
        comodel_name='res.company',
        string='Company',
        related='config_id.company_id',
        store=True,
    )
    name = fields.Char(
        compute='_compute_name',
    )

    # ------------------------------------------------------------------
    # Compute
    # ------------------------------------------------------------------

    @api.depends('user_id', 'config_line_id.name')
    def _compute_name(self):
        for rec in self:
            rec.name = _(
                '%(user)s → %(level)s',
                user=rec.user_id.name or '',
                level=rec.level_name or '',
            )

    @api.depends('date_from', 'config_id.alternate_validity_days')
    def _compute_date_to(self):
        for rec in self:
            days = rec.config_id.alternate_validity_days or 0
            if days and rec.date_from:
                rec.date_to = rec.date_from + timedelta(days=days)
            elif not rec.date_to:
                rec.date_to = False

    # ------------------------------------------------------------------
    # Constraints
    # ------------------------------------------------------------------

    @api.constrains('user_id', 'config_line_id', 'state')
    def _check_duplicate_active(self):
        for rec in self:
            if rec.state != 'active':
                continue
            dup = self.search([
                ('config_line_id', '=', rec.config_line_id.id),
                ('user_id', '=', rec.user_id.id),
                ('state', '=', 'active'),
                ('id', '!=', rec.id),
            ], limit=1)
            if dup:
                raise ValidationError(_(
                    '%(user)s is already an active alternate approver '
                    'for level "%(level)s".',
                    user=rec.user_id.name,
                    level=rec.config_line_id.name,
                ))

    @api.constrains('user_id', 'config_line_id')
    def _check_not_primary(self):
        for rec in self:
            line = rec.config_line_id
            # Check explicit approvers
            is_primary = rec.user_id in line.approver_ids
            # Check group membership
            if not is_primary and line.group_ids:
                is_primary = any(
                    rec.user_id in grp.all_user_ids for grp in line.group_ids
                )
            if is_primary:
                raise ValidationError(_(
                    '%(user)s is already a primary approver (by user '
                    'or group membership) for level "%(level)s". '
                    'No need to add as alternate.',
                    user=rec.user_id.name,
                    level=line.name,
                ))

    # ------------------------------------------------------------------
    # CRUD overrides for logging
    # ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for rec in records:
            rec._log_action('added')
        return records

    def action_remove(self, reason=''):
        """Manually remove an alternate approver."""
        for rec in self:
            if rec.state != 'active':
                continue
            rec.write({
                'state': 'removed',
                'removed_by_id': self.env.user.id,
                'removed_date': fields.Datetime.now(),
                'removal_reason': reason or _('Manually removed'),
            })
            rec._log_action('removed', reason=reason)

    # ------------------------------------------------------------------
    # Cron: expire past-due alternates
    # ------------------------------------------------------------------

    @api.model
    def _cron_expire_alternates(self):
        """Called by scheduled action. Finds active alternates whose
        date_to has passed and marks them expired."""
        today = fields.Date.context_today(self)
        expired = self.search([
            ('state', '=', 'active'),
            ('date_to', '!=', False),
            ('date_to', '<', today),
        ])
        for rec in expired:
            rec.write({
                'state': 'expired',
                'removed_date': fields.Datetime.now(),
                'removal_reason': _('Validity period ended'),
            })
            rec._log_action('expired')
        return True

    # ------------------------------------------------------------------
    # Logging helper
    # ------------------------------------------------------------------

    def _log_action(self, action, reason=''):
        """Post a log message on the parent approval config's chatter."""
        self.ensure_one()
        config = self.config_id
        if not config:
            return

        user_name = self.user_id.name or ''
        level_name = self.level_name or ''

        if action == 'added':
            body = Markup(
                '<strong>Alternate Approver Added:</strong> '
                '<strong>%s</strong> has been added as alternate '
                'approver for level <strong>%s</strong> by %s. '
                'Valid from %s to %s.'
            ) % (
                user_name,
                level_name,
                self.added_by_id.name or '',
                self.date_from or '—',
                self.date_to or _('No expiry'),
            )
        elif action == 'removed':
            body = Markup(
                '<strong>Alternate Approver Removed:</strong> '
                '<strong>%s</strong> has been removed as alternate '
                'approver for level <strong>%s</strong> by %s. '
                'Reason: %s.'
            ) % (
                user_name,
                level_name,
                self.env.user.name,
                reason or _('Manually removed'),
            )
        else:  # expired
            body = Markup(
                '<strong>Alternate Approver Expired:</strong> '
                '<strong>%s</strong> alternate access for level '
                '<strong>%s</strong> has expired. '
                'Validity ended on %s.'
            ) % (
                user_name,
                level_name,
                self.date_to or '—',
            )

        config.message_post(
            body=body,
            message_type='notification',
            subtype_xmlid='mail.mt_note',
        )
