from lxml import etree
from odoo import api, models


class BaseModel(models.AbstractModel):
    _inherit = 'base'

    @api.model
    def get_view(self, view_id=None, view_type='form', **options):
        result = super().get_view(view_id, view_type, **options)
        restrictions = self._access_rights_restrictions()
        if not any(restrictions.values()) or view_type not in ('form', 'list', 'kanban'):
            return result
        # Never mutate Odoo's cached architecture or turn a native restriction back on.
        result = dict(result)
        arch = etree.fromstring(result['arch'].encode('utf-8'))
        readonly = restrictions.get('model_readonly')
        for action, flag in (
            ('create', 'hide_create'), ('edit', 'hide_edit'),
            ('delete', 'hide_delete'), ('duplicate', 'hide_duplicate'),
        ):
            if readonly or restrictions.get(flag):
                arch.set(action, 'false')
        if readonly or restrictions.get('hide_edit'):
            arch.set('data-access-rights-hide-archive', '1')
        if restrictions.get('hide_archive_unarchive'):
            arch.set('data-access-rights-hide-archive', '1')
        if restrictions.get('hide_export'):
            arch.set('export_xlsx', 'false')
            arch.set('data-access-rights-hide-export', '1')
        result['arch'] = etree.tostring(arch, encoding='unicode')
        return result
