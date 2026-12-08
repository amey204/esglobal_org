from odoo import api, fields, models, tools, Command


RESTRICTION_FIELDS = (
    'model_readonly', 'hide_create', 'hide_edit', 'hide_delete',
    'hide_duplicate', 'hide_archive_unarchive', 'hide_export',
)


class AccessRights(models.Model):
    _name = 'user.access.rights'
    _description = 'User Access Restrictions'

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    user_ids = fields.Many2many('res.users', string='Users', domain=[('share', '=', False)])
    group_ids = fields.Many2many(
        'res.groups', string='Model Selection Groups',
        help='Select models covered by these groups. This does not assign groups or grant permissions to users.',
    )
    menu_ids = fields.Many2many('ir.ui.menu', string='Hidden Menus')
    view_ids = fields.Many2many('ir.ui.view', string='Views')
    models = fields.Many2one('ir.model', string='Models')
    model_access = fields.One2many('model.access', 'user_rights_id', string='Model Restrictions', copy=True)
    rule_ids = fields.Many2many('ir.rule', string='Record Rules')

    @api.onchange('group_ids')
    def _compute_group_permission(self):
        for profile in self:
            existing = set(profile.model_access.mapped('model_id').ids)
            access = self.env['ir.model.access'].sudo().search([
                ('group_id', 'in', profile.group_ids.ids),
                ('model_id.transient', '=', False),
            ])
            for model in access.mapped('model_id').sorted('model'):
                if model.id not in existing:
                    profile.model_access = [Command.create({'model_id': model.id})]
                    existing.add(model.id)

    @api.model
    @tools.ormcache('self.env.uid', 'model_name')
    def _get_restrictions(self, model_name):
        restrictions = dict.fromkeys(RESTRICTION_FIELDS, False)
        lines = self.env['model.access'].sudo().search([
            ('user_rights_id.active', '=', True),
            ('user_rights_id.user_ids', 'in', [self.env.uid]),
            ('model_id.model', '=', model_name),
        ])
        for line in lines:
            for flag in RESTRICTION_FIELDS:
                restrictions[flag] = restrictions[flag] or line[flag]
        return restrictions

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        self.env.registry.clear_cache()
        return records

    def write(self, vals):
        result = super().write(vals)
        self.env.registry.clear_cache()
        return result

    def unlink(self):
        result = super().unlink()
        self.env.registry.clear_cache()
        return result


class ModelAction(models.Model):
    _name = 'model.access'
    _description = 'Model Access Restriction'
    _rec_name = 'model_id'

    model_id = fields.Many2one('ir.model', required=True, ondelete='cascade', domain=[('transient', '=', False)])
    user_id = fields.Many2many('res.users', string='Users', related='user_rights_id.user_ids', readonly=True)
    group_ids = fields.Many2many(related='user_rights_id.group_ids')
    model_readonly = fields.Boolean('Read-only')
    hide_create = fields.Boolean(string='Disable Create')
    hide_edit = fields.Boolean(string='Disable Edit')
    hide_delete = fields.Boolean(string='Disable Delete')
    hide_duplicate = fields.Boolean(string='Disable Duplicate')
    user_rights_id = fields.Many2one('user.access.rights', required=True, ondelete='cascade', string='Access Profile')
    hide_archive_unarchive = fields.Boolean(string='Disable Archive/Unarchive')
    hide_export = fields.Boolean(string='Disable Export')

    _profile_model_unique = models.Constraint(
        'UNIQUE(user_rights_id, model_id)',
        'Each model may appear only once in an access profile.',
    )

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        self.env.registry.clear_cache()
        return records

    def write(self, vals):
        result = super().write(vals)
        self.env.registry.clear_cache()
        return result

    def unlink(self):
        result = super().unlink()
        self.env.registry.clear_cache()
        return result
