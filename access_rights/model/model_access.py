from odoo import api, models, _
from odoo.exceptions import AccessError


class BaseModel(models.AbstractModel):
    _inherit = 'base'

    def _access_rights_restrictions(self):
        # System administrators and trusted sudo operations retain maintenance access.
        if self.env.su or self.env.user.has_group('base.group_system'):
            return {}
        return self.env['user.access.rights'].sudo()._get_restrictions(self._name)

    def _check_access(self, operation):
        result = super()._check_access(operation)
        if result or operation == 'read':
            return result
        restrictions = self._access_rights_restrictions()
        flag = {'create': 'hide_create', 'write': 'hide_edit', 'unlink': 'hide_delete'}.get(operation)
        if restrictions.get('model_readonly') or (flag and restrictions.get(flag)):
            return self, lambda: AccessError(_(
                'Your access profile does not allow %(operation)s on %(model)s.',
                operation=operation, model=self._description or self._name,
            ))
        return None

    def write(self, vals):
        if {'active', 'x_active'} & vals.keys():
            restrictions = self._access_rights_restrictions()
            if restrictions.get('hide_archive_unarchive'):
                raise AccessError(_('Your access profile does not allow archiving or unarchiving this model.'))
        return super().write(vals)

    def copy(self, default=None):
        restrictions = self._access_rights_restrictions()
        if restrictions.get('hide_duplicate') or restrictions.get('model_readonly'):
            raise AccessError(_('Your access profile does not allow duplicating this model.'))
        return super().copy(default=default)

    def export_data(self, fields_to_export):
        if self._access_rights_restrictions().get('hide_export'):
            raise AccessError(_('Your access profile does not allow exporting this model.'))
        return super().export_data(fields_to_export)
