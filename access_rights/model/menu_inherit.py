from odoo import api, models


class IrUiMenu(models.Model):
    _inherit = 'ir.ui.menu'

    @api.model
    def _access_rights_hidden_menu_ids(self):
        if self.env.su or self.env.user.has_group('base.group_system'):
            return set()
        profiles = self.env['user.access.rights'].sudo().search([
            ('active', '=', True), ('user_ids', 'in', [self.env.uid]),
        ])
        hidden = profiles.mapped('menu_ids')
        if not hidden:
            return set()
        return set(self.sudo().with_context(active_test=False).search([
            ('id', 'child_of', hidden.ids),
        ]).ids)

    @api.model
    def _visible_menu_ids(self, debug=False):
        return set(super()._visible_menu_ids(debug=debug)) - self._access_rights_hidden_menu_ids()

    @api.model
    def _load_menus_blacklist(self):
        return list(set(super()._load_menus_blacklist()) | self._access_rights_hidden_menu_ids())
