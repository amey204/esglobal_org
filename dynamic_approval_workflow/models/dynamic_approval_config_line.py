from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class DynamicApprovalConfigLine(models.Model):
    _name = 'dynamic.approval.config.line'
    _description = 'Dynamic Approval Configuration Level'
    _order = 'sequence, id'

    config_id = fields.Many2one(
        comodel_name='dynamic.approval.config',
        string='Approval Configuration',
        required=True,
        ondelete='cascade',
    )
    sequence = fields.Integer(
        string='Level',
        required=True,
        default=10,
        help='Sequence determines approval order. Lower numbers go first.',
    )
    name = fields.Char(
        string='Level Name',
        required=True,
        help='e.g. "Manager Approval", "Director Approval".',
    )
    approver_ids = fields.Many2many(
        comodel_name='res.users',
        relation='dyn_approval_config_line_users_rel',
        column1='line_id',
        column2='user_id',
        string='Approvers',
        help='Individual users who can approve at this level.',
    )
    group_ids = fields.Many2many(
        comodel_name='res.groups',
        relation='dyn_approval_config_line_groups_rel',
        column1='line_id',
        column2='group_id',
        string='Approver Groups',
        help='All users belonging to these groups can approve '
             'at this level.',
    )
    approval_type = fields.Selection(
        selection=[
            ('any', 'Any One Approver'),
            ('all', 'All Approvers'),
        ],
        string='Approval Type',
        default='any',
        required=True,
        help=(
            '"Any One Approver": one approval is enough.\n'
            '"All Approvers": every listed approver must approve '
            '(counts only primary user approvers, not group members).'
        ),
    )
    model_name = fields.Char(
        string='Model',
        related='config_id.model_name',
        store=True,
    )
    alternate_ids = fields.One2many(
        comodel_name='dynamic.approval.alternate',
        inverse_name='config_line_id',
        string='Alternate Approvers',
        domain=[('state', '=', 'active')],
    )
    effective_approver_ids = fields.Many2many(
        comodel_name='res.users',
        string='Effective Approvers',
        compute='_compute_effective_approver_ids',
        help='Combined: explicit approvers + group members + '
             'active alternates.',
    )

    @api.depends(
        'approver_ids',
        'group_ids',
        'group_ids.all_user_ids',
        'alternate_ids.user_id',
        'alternate_ids.state',
    )
    def _compute_effective_approver_ids(self):
        for line in self:
            # Primary explicit approvers
            users = line.approver_ids

            # Users from selected groups
            for group in line.group_ids:
                users = users | group.all_user_ids

            # Active alternate approvers
            alt_users = line.alternate_ids.filtered(
                lambda a: a.state == 'active'
            ).mapped('user_id')
            users = users | alt_users

            line.effective_approver_ids = users

    @api.constrains('approver_ids', 'group_ids')
    def _check_approvers(self):
        for line in self:
            if not line.approver_ids and not line.group_ids:
                raise ValidationError(_(
                    'At least one approver or one approver group is '
                    'required for level "%(level)s".',
                    level=line.name,
                ))
