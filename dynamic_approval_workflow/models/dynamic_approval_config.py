import logging

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError
from odoo.tools.safe_eval import safe_eval

_logger = logging.getLogger(__name__)


class DynamicApprovalConfig(models.Model):
    _name = 'dynamic.approval.config'
    _description = 'Dynamic Approval Configuration'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'name'

    name = fields.Char(
        string='Name',
        required=True,
        tracking=True,
    )
    active = fields.Boolean(
        string='Active',
        default=True,
        tracking=True,
    )
    model_id = fields.Many2one(
        comodel_name='ir.model',
        string='Model',
        required=True,
        ondelete='cascade',
        tracking=True,
        domain=[('transient', '=', False)],
        help='Select the Odoo model on which this approval process applies.',
    )
    model_name = fields.Char(
        string='Model Name',
        related='model_id.model',
        store=True,
        readonly=True,
    )
    is_sale_order = fields.Boolean(
        string='Is Sale Order',
        compute='_compute_is_sale_order',
    )

    record_domain = fields.Char(
        string='Apply When',
        default='[]',
        help='Define conditions to control when this approval '
             'configuration applies. Uses the visual filter builder. '
             'Leave empty or [] to apply to all records.',
    )
    has_domain = fields.Boolean(
        string='Has Conditions',
        compute='_compute_has_domain',
    )

    # --- Value bands and margin (ES Global Gate 2) --------------------------
    # The agreed approval design routes a quotation by its VALUE (a band per
    # approver) or applies to every quotation with no threshold, and escalates
    # when a line is priced below its Service Type's minimum margin. Expressing
    # that by hand inside `record_domain` is error-prone and invisible on the
    # list view, so the band is first-class configuration here.
    esg_trigger_basis = fields.Selection(
        selection=[
            ('always', 'Every document (no value threshold)'),
            ('amount_band', 'Only within a value band'),
        ],
        string='Approval Trigger', default='always', required=True,
        help='"Every document" is the ES Global Manpower rule: every quotation '
             'is approved regardless of value. "Only within a value band" '
             'routes by document value, one configuration per band.',
    )
    esg_currency_id = fields.Many2one(
        comodel_name='res.currency', string='Band Currency',
        default=lambda self: self.env.company.currency_id,
        help='Band amounts are expressed in this currency; a document in '
             'another currency is converted at its own date before comparison.',
    )
    esg_amount_field = fields.Selection(
        selection=[
            ('amount_untaxed', 'Total excluding tax'),
            ('amount_total', 'Total including tax'),
            ('esg_annual_contract_value', 'Annual contract value'),
        ],
        string='Compared Amount', default='amount_untaxed', required=True,
        help='Which document value the band compares. "Annual contract value" is '
             'the agreed basis for recurring manpower and FM contracts, whose order '
             'prices one month: comparing the order total alone would route a '
             'year-long contract to a band twelve times too low. One-off jobs compare '
             'their order value. Opportunities always compare their Expected Revenue.',
    )
    esg_amount_min = fields.Monetary(
        string='Band From (exclusive)', currency_field='esg_currency_id',
        help='The band matches a value strictly ABOVE this amount, so bands '
             'chain without overlapping: 0-50,000 then 50,000 upwards.',
    )
    esg_amount_max = fields.Monetary(
        string='Band To (inclusive)', currency_field='esg_currency_id',
        help='The band matches a value up to and including this amount. '
             'Leave at 0 for the top band (no upper limit).',
    )
    esg_require_below_margin = fields.Boolean(
        string='Only below minimum margin',
        help='Restrict this configuration to documents where a priced line '
             'falls below its Service Type\'s minimum margin '
             '(the "Below Minimum Margin" flag set by Custom CRM Sales).',
    )
    line_ids = fields.One2many(
        comodel_name='dynamic.approval.config.line',
        inverse_name='config_id',
        string='Approval Levels',
        copy=True,
    )
    total_levels = fields.Integer(
        string='Total Levels',
        compute='_compute_total_levels',
        store=True,
    )
    company_id = fields.Many2one(
        comodel_name='res.company',
        string='Company',
        default=lambda self: self.env.company,
    )
    config_type = fields.Selection(
        selection=[
            ('approval', 'Approval Only'),
            ('access', 'Module Access Only'),
            ('both', 'Both'),
        ],
        string='Configuration Type',
        required=True,
        default='both',
        tracking=True,
        help='Approval Only: only approval workflow is configured '
             '(approval levels are required).\n'
             'Module Access Only: only create/edit/delete access '
             'control is configured (approval levels are optional).\n'
             'Both: both approval workflow and access control are '
             'configured (both are required).',
    )
    # ------------------------------------------------------------------
    # Edit behavior
    # ------------------------------------------------------------------
    approval_on_edit = fields.Boolean(
        string='Approval on Edit',
        default=False,
        tracking=True,
        help='If checked, editing an approved record from the form '
             'will trigger a fresh approval process.',
    )
    archive_on_edit = fields.Boolean(
        string='Archive on Edit',
        default=False,
        tracking=True,
        help='If checked, the record will be archived (deactivated) '
             'when re-approval is triggered after editing. '
             'Only applicable when "Approval on Edit" is enabled.',
    )
    restrict_edit = fields.Boolean(
        string='Restrict Edit (Reset to Draft)',
        default=False,
        tracking=True,
        help='If checked, approved records cannot be edited. '
             'Users must use "Reset to Draft" to re-enter the '
             'approval process. Cannot be combined with '
             '"Approval on Edit".',
    )
    restrict_creator_approval = fields.Boolean(
        string='Creator Cannot Approve',
        default=True,
        tracking=True,
        help='If checked, the user who submitted the approval '
             'request cannot approve or reject it, even if they '
             'are listed as an approver. '
             'Uncheck to allow creators to approve their own requests.',
    )
    # ------------------------------------------------------------------
    # Access control groups
    # ------------------------------------------------------------------
    override_group_ids = fields.Many2many(
        comodel_name='res.groups',
        relation='dyn_approval_config_override_groups_rel',
        column1='config_id',
        column2='group_id',
        string='Override Groups',
        help='Users in these groups can approve/reject at any level, '
             'bypass creator restrictions, escalate approvals, and '
             'override access-control restrictions — regardless of '
             'being assigned as approver. Administrators always have '
             'override rights.',
    )
    create_group_ids = fields.Many2many(
        comodel_name='res.groups',
        relation='dyn_approval_config_create_groups_rel',
        column1='config_id',
        column2='group_id',
        string='Create Access',
        help='If set, only users belonging to these groups can '
             'create records in this model. Leave empty to allow '
             'all users to create.',
    )
    edit_group_ids = fields.Many2many(
        comodel_name='res.groups',
        relation='dyn_approval_config_edit_groups_rel',
        column1='config_id',
        column2='group_id',
        string='Edit Access',
        help='If set, only users belonging to these groups can '
             'edit records in this model. Leave empty to allow '
             'all users to edit.',
    )
    delete_group_ids = fields.Many2many(
        comodel_name='res.groups',
        relation='dyn_approval_config_delete_groups_rel',
        column1='config_id',
        column2='group_id',
        string='Delete Access',
        help='If set, only users belonging to these groups can '
             'delete records in this model. Leave empty to allow '
             'all users to delete.',
    )
    # ------------------------------------------------------------------
    # Notification settings
    # ------------------------------------------------------------------
    send_notification = fields.Boolean(
        string='Enable Notifications',
        default=False,
        tracking=True,
        help='If enabled, approvers will receive notifications '
             'when a record is submitted or a level is approved.',
    )
    notify_by_chatter = fields.Boolean(
        string='Chatter Messages',
        default=True,
        help='Post notification messages in the chatter of the '
             'approval request and the source record.',
    )
    notify_by_email = fields.Boolean(
        string='Email Notifications',
        default=False,
        help='Queue separate emails for approval events and reminders. Requires outgoing mail configuration.',
    )
    notify_by_activity = fields.Boolean(
        string='Schedule Activities',
        default=True,
        help='Create a To-Do activity for each approver at the '
             'current level.',
    )
    notify_source_record = fields.Boolean(
        string='Notify on Source Record',
        default=True,
        help='Also post chatter messages on the original record '
             '(e.g. the Sale Order or Product).',
    )
    notify_creator = fields.Boolean(
        string='Notify Record Creator',
        default=False,
        tracking=True,
        help='If enabled, the user who submitted the approval '
             'request will receive notifications about every '
             'approval, rejection, and escalation event.',
    )
    # ------------------------------------------------------------------
    # Reminder settings
    # ------------------------------------------------------------------
    enable_reminder = fields.Boolean(
        string='Enable Reminders',
        default=False,
        tracking=True,
        help='If enabled, approvers will receive periodic reminders '
             'when an approval is pending at their level.',
    )
    reminder_interval_hours = fields.Integer(
        string='Reminder Interval (Hours)',
        default=24,
        help='Send a reminder every N hours while the approval is '
             'pending at a level. Default: 24 hours.',
    )
    # ------------------------------------------------------------------
    # Escalation settings
    # ------------------------------------------------------------------
    enable_escalation = fields.Boolean(
        string='Enable Escalation',
        default=False,
        tracking=True,
        help='If enabled, pending approvals can be escalated to the '
             'next level approvers after the configured hours.',
    )
    escalation_hours = fields.Integer(
        string='Escalation After (Hours)',
        default=24,
        help='Number of hours after which an approval at a level '
             'can be escalated to the next level approvers.',
    )
    auto_escalate = fields.Boolean(
        string='Auto-Escalate',
        default=False,
        help='If enabled, the system will automatically escalate '
             'after the configured hours. Otherwise a manual '
             '"Escalate" button is shown.',
    )
    # ------------------------------------------------------------------
    # Alternate approver settings
    # ------------------------------------------------------------------
    alternate_validity_days = fields.Integer(
        string='Alternate Approver Validity (Days)',
        default=7,
        tracking=True,
        help='Number of days an alternate approver remains active '
             'after being added. Set to 0 for no automatic expiry.',
    )
    alternate_ids = fields.One2many(
        comodel_name='dynamic.approval.alternate',
        inverse_name='config_id',
        string='Alternate Approvers',
    )
    # ------------------------------------------------------------------
    # SLA / due date
    # ------------------------------------------------------------------
    due_days = fields.Integer(
        string='Due In (Days)',
        default=3,
        tracking=True,
        help='Number of days from submission within which the '
             'request is expected to complete all approval levels. '
             'Used to compute the due date, pending-day count and '
             'overdue reminders shown on the approval dashboard.',
    )
    # ------------------------------------------------------------------
    # Signature requirement
    # ------------------------------------------------------------------
    requires_signature = fields.Boolean(
        string='Requires Signature',
        default=False,
        tracking=True,
        help='If checked, the request is not considered fully '
             'Completed once internal approval finishes — it stays '
             'in "Pending Signature" until a linked Sign document '
             '(Sign app) for the same record is fully signed. '
             'Link a Sign document to a record via its "Send for '
             'Signature" action or by setting "Linked To" on the '
             'sign request to point at this record.',
    )

    # ------------------------------------------------------------------
    # Create / Write — keep ``approval_configured`` in sync on the
    # target model's records
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        configs = super().create(vals_list)
        configs._sync_approval_configured()
        return configs

    # Only these change whether "an active config exists for this model",
    # which is all approval_configured records. Renaming a configuration or
    # toggling a notification flag must not rewrite every record of the model.
    _APPROVAL_CONFIGURED_TRIGGERS = frozenset({'active', 'model_id'})
    _APPROVAL_CONFIGURED_BATCH = 5000

    def write(self, vals):
        if not (self._APPROVAL_CONFIGURED_TRIGGERS & vals.keys()):
            return super().write(vals)
        # Remember the models these configs pointed at before the write,
        # so a changed/cleared model gets refreshed too.
        old_model_names = set(self.mapped('model_name'))
        res = super().write(vals)
        model_names = old_model_names | set(self.mapped('model_name'))
        self._refresh_models_approval_configured(model_names)
        return res

    def _sync_approval_configured(self):
        """Refresh the ``approval_configured`` flag for every model
        referenced by the configs in ``self``."""
        self._refresh_models_approval_configured(set(self.mapped('model_name')))

    def unlink(self):
        model_names = set(self.mapped('model_name'))
        res = super().unlink()
        self.browse()._refresh_models_approval_configured(model_names)
        return res

    def _refresh_models_approval_configured(self, model_names):
        """Set ``approval_configured`` on all records of each given
        model to reflect whether an active config currently exists for
        it. Models that don't carry the field (i.e. don't use the
        approval mixin) are skipped."""
        Config = self.env['dynamic.approval.config'].sudo()
        for model_name in model_names:
            if not model_name:
                continue
            Model = self.env.get(model_name)
            if Model is None or 'approval_configured' not in Model._fields:
                continue
            has_active_config = bool(Config.search_count([
                ('model_name', '=', model_name),
                ('active', '=', True),
            ]))
            # Ask the database for the records that disagree with the new value
            # instead of loading every record of the model and comparing in
            # Python. On a production-sized sale.order or account.move table the
            # old version loaded the whole table on every configuration save,
            # and saving several configurations in one write timed out.
            stale = Model.sudo().with_context(active_test=False).search([
                ('approval_configured', '!=', has_active_config),
            ])
            if not stale:
                continue
            # Write in batches so one configuration change cannot build a single
            # unbounded UPDATE.
            for index in range(0, len(stale), self._APPROVAL_CONFIGURED_BATCH):
                stale[index:index + self._APPROVAL_CONFIGURED_BATCH].with_context(
                    skip_dyn_approval_check=True,
                ).write({'approval_configured': has_active_config})

    @api.depends('line_ids')
    def _compute_total_levels(self):
        for rec in self:
            rec.total_levels = len(rec.line_ids)

    @api.depends('model_name')
    def _compute_is_sale_order(self):
        for rec in self:
            rec.is_sale_order = rec.model_name == 'sale.order'

    @api.depends('record_domain')
    def _compute_has_domain(self):
        for rec in self:
            domain = (rec.record_domain or '').strip()
            rec.has_domain = bool(domain and domain != '[]')



    @api.onchange('approval_on_edit')
    def _onchange_approval_on_edit(self):
        if self.approval_on_edit:
            self.restrict_edit = False

    @api.onchange('restrict_edit')
    def _onchange_restrict_edit(self):
        if self.restrict_edit:
            self.approval_on_edit = False
            self.archive_on_edit = False


    def _matches_record(self, record):
        """Whether this configuration governs `record`.

        Three conditions, all of which must hold: the "Apply When" domain, the
        value band, and the below-minimum-margin restriction.
        """
        self.ensure_one()
        if not self._esg_matches_value(record):
            return False
        if not self._esg_matches_margin(record):
            return False
        domain_str = (self.record_domain or '').strip()
        if not domain_str or domain_str == '[]':
            return True
        try:
            parsed = safe_eval(domain_str)
        except Exception:
            # A stored domain can no longer be unparseable (see
            # _check_record_domain), so this only happens when a field it
            # references was removed. Log it loudly and keep the rule in force
            # rather than silently dropping an approval requirement.
            _logger.exception(
                "Approval configuration %s (id %s) has an unusable 'Apply When' "
                "domain; the rule is being applied to every record until it is "
                "corrected.", self.display_name, self.id)
            return True
        if not parsed:
            return True
        return bool(record.filtered_domain(parsed))

    def _esg_record_amount(self, record):
        """The value this configuration's band compares, in the band currency."""
        self.ensure_one()
        field_name = self.esg_amount_field or 'amount_untaxed'
        if 'expected_revenue' in record._fields and 'amount_untaxed' not in record._fields:
            field_name = 'expected_revenue'
        if field_name not in record._fields:
            return None
        amount = record[field_name] or 0.0
        currency = False
        for candidate in ('currency_id', 'company_currency'):
            if candidate in record._fields and record[candidate]:
                currency = record[candidate]
                break
        target = self.esg_currency_id or self.company_id.currency_id or self.env.company.currency_id
        if currency and target and currency != target:
            date = fields.Date.context_today(record)
            for candidate in ('date_order', 'date_deadline', 'create_date'):
                if candidate in record._fields and record[candidate]:
                    date = fields.Date.to_date(record[candidate]) or date
                    break
            amount = currency._convert(
                amount, target, self.company_id or self.env.company, date)
        return amount

    def _esg_matches_value(self, record):
        """True when the record's value falls inside this configuration's band.

        Bands are open at the bottom and closed at the top, so consecutive
        bands sharing a boundary never both match: 0-50,000 then 50,000 up.
        The lowest band (minimum 0) has no lower bound at all: a zero or
        negative document must still be approved, not slip past every band.
        """
        self.ensure_one()
        if self.esg_trigger_basis != 'amount_band':
            return True
        amount = self._esg_record_amount(record)
        if amount is None:
            # The band cannot be evaluated on this model; do not let an
            # unevaluated band quietly widen the rule to every document.
            return False
        currency = self.esg_currency_id or self.env.company.currency_id
        if not currency.is_zero(self.esg_amount_min) \
                and currency.compare_amounts(amount, self.esg_amount_min) <= 0:
            return False
        if self.esg_amount_max and currency.compare_amounts(amount, self.esg_amount_max) > 0:
            return False
        return True

    def _esg_matches_margin(self, record):
        """True unless this configuration is restricted to below-margin
        documents and the record is not one."""
        self.ensure_one()
        if not self.esg_require_below_margin:
            return True
        if 'esg_below_margin_min' not in record._fields:
            return False
        return bool(record.esg_below_margin_min)

    @api.constrains('record_domain', 'model_id')
    def _check_record_domain(self):
        """Refuse to store an unparseable "Apply When" domain.

        Previously a typo there was swallowed and the configuration then
        matched every record, which silently changed who had to approve.
        """
        for rec in self:
            domain_str = (rec.record_domain or '').strip()
            if not domain_str or domain_str == '[]':
                continue
            try:
                parsed = safe_eval(domain_str)
            except Exception:
                raise ValidationError(_(
                    'The "Apply When" condition on %(name)s could not be read. '
                    'Rebuild it with the filter builder.', name=rec.display_name))
            if not isinstance(parsed, (list, tuple)):
                raise ValidationError(_(
                    'The "Apply When" condition on %(name)s must be a domain, '
                    'for example [("amount_untaxed", ">", 50000)].',
                    name=rec.display_name))
            if parsed and rec.model_name:
                try:
                    self.env[rec.model_name].search_count(list(parsed), limit=1)
                except Exception:
                    raise ValidationError(_(
                        'The "Apply When" condition on %(name)s refers to a '
                        'field that does not exist on %(model)s.',
                        name=rec.display_name, model=rec.model_name))

    @api.constrains('esg_trigger_basis', 'esg_amount_min', 'esg_amount_max')
    def _check_esg_band(self):
        for rec in self.filtered(lambda r: r.esg_trigger_basis == 'amount_band'):
            if rec.esg_amount_max and rec.esg_amount_max <= rec.esg_amount_min:
                raise ValidationError(_(
                    '"Band To" must be greater than "Band From" on %(name)s, '
                    'or 0 for the top band.', name=rec.display_name))
            overlapping = self.search([
                ('id', '!=', rec.id),
                ('model_name', '=', rec.model_name),
                ('company_id', '=', rec.company_id.id),
                ('active', '=', True),
                ('esg_trigger_basis', '=', 'amount_band'),
                ('record_domain', '=', rec.record_domain),
                ('esg_require_below_margin', '=', rec.esg_require_below_margin),
            ])
            for other in overlapping:
                top = rec.esg_amount_max or float('inf')
                other_top = other.esg_amount_max or float('inf')
                if rec.esg_amount_min < other_top and other.esg_amount_min < top:
                    raise ValidationError(_(
                        'The value band on %(name)s overlaps %(other)s. Chain '
                        'the bands instead: one ends where the next begins.',
                        name=rec.display_name, other=other.display_name))

    @api.constrains('line_ids', 'config_type')
    def _check_lines(self):
        for rec in self:
            if rec.config_type in ('approval', 'both') and not rec.line_ids:
                raise ValidationError(_(
                    'At least one approval level is required when '
                    'Configuration Type is "%(type)s".',
                    type=dict(rec._fields['config_type'].selection).get(
                        rec.config_type, rec.config_type),
                ))

    @api.constrains('create_group_ids', 'edit_group_ids',
                     'delete_group_ids', 'config_type')
    def _check_access_groups(self):
        for rec in self:
            if rec.config_type == 'both':
                has_any = (
                    rec.create_group_ids
                    or rec.edit_group_ids
                    or rec.delete_group_ids
                )
                if not has_any:
                    raise ValidationError(_(
                        'At least one access control group (Create, '
                        'Edit, or Delete) is required when '
                        'Configuration Type is "Both".'
                    ))

    def action_view_approval_requests(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Approval Requests'),
            'res_model': 'dynamic.approval.request',
            'view_mode': 'list,form',
            'domain': [('config_id', '=', self.id)],
            'context': {'default_config_id': self.id},
        }

    @property
    def has_approval(self):
        """Return True if this config handles approval workflow."""
        return self.config_type in ('approval', 'both')

    @property
    def has_access_control(self):
        """Return True if this config handles module access control."""
        return self.config_type in ('access', 'both')
