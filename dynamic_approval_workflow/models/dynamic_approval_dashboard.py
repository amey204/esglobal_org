from odoo import api, models, _
from odoo.exceptions import UserError


class DynamicApprovalRequest(models.Model):
    """Dashboard data/navigation for the Approval Dashboard client
    action. Kept in its own file to keep the core workflow logic in
    dynamic_approval_request.py easy to read."""
    _inherit = 'dynamic.approval.request'

    @api.model
    def _dyn_dashboard_tile_domains(self):
        """Single source of truth for tile -> (model, domain, label),
        shared by the counts method and the click-through method so
        the two can never drift apart."""
        uid = self.env.user.id
        tiles = {
            'pending_my_approval': (
                'dynamic.approval.request',
                [('state', '=', 'pending'), ('approver_ids', 'in', [uid])],
                _('Pending My Approval'),
                'fa-check-circle-o',
            ),
            'my_requests_awaiting_approval': (
                'dynamic.approval.request',
                [('request_user_id', '=', uid), ('state', '=', 'pending')],
                _('My Requests Awaiting Approval'),
                'fa-hourglass-half',
            ),
            'pending_my_signature': (
                'sign.request',
                [('need_my_signature', '=', True)],
                _('Pending My Signature'),
                'fa-pencil-square-o',
            ),
            'my_documents_awaiting_signatures': (
                'sign.request',
                [
                    ('create_uid', '=', uid),
                    ('state', 'in', ('sent', 'pending_dyn_approval', 'shared')),
                ],
                _('My Documents Awaiting Signatures'),
                'fa-file-text-o',
            ),
            'returned_to_me': (
                'dynamic.approval.request',
                [('request_user_id', '=', uid), ('state', '=', 'changes_required')],
                _('Returned to Me'),
                'fa-reply',
            ),
            'overdue': (
                'dynamic.approval.request',
                [
                    '&', ('is_overdue', '=', True),
                    '|', ('request_user_id', '=', uid),
                    ('approver_ids', 'in', [uid]),
                ],
                _('Overdue'),
                'fa-exclamation-triangle',
            ),
            'completed': (
                'dynamic.approval.request',
                [('request_user_id', '=', uid), ('overall_status', '=', 'completed')],
                _('Completed'),
                'fa-check',
            ),
            'rejected': (
                'dynamic.approval.request',
                [('request_user_id', '=', uid), ('state', '=', 'rejected')],
                _('Rejected'),
                'fa-times-circle',
            ),
        }

        # Administrative visibility does not confer approval authority.
        # Retain ORM access rules and company boundaries for both scopes.
        if self.env.user.has_group('base.group_system'):
            pending_signatures = [('state', 'in', ('sent', 'pending_dyn_approval', 'shared'))]
            overview = {
                'pending_my_approval': ([('state', '=', 'pending')], _('All Pending Approvals')),
                'my_requests_awaiting_approval': ([('state', '=', 'pending')], _('All Requests Awaiting Approval')),
                'pending_my_signature': (pending_signatures, _('All Pending Signatures')),
                'my_documents_awaiting_signatures': (pending_signatures, _('All Documents Awaiting Signatures')),
                'returned_to_me': ([('state', '=', 'changes_required')], _('All Returned Requests')),
                'overdue': ([('is_overdue', '=', True)], _('All Overdue Requests')),
                'completed': ([('overall_status', '=', 'completed')], _('All Completed Requests')),
                'rejected': ([('state', '=', 'rejected')], _('All Rejected Requests')),
            }
            for key, (domain, label) in overview.items():
                model, _domain, _label, icon = tiles[key]
                tiles[key] = (model, domain, label, icon)
        return tiles

    @api.model
    def get_dyn_dashboard_data(self):
        """Return [{key, label, icon, count}, ...] for the 8 approval
        dashboard tiles, scoped by the current user’s administrative role."""
        tiles = []
        for key, (model, domain, label, icon) in (
            self._dyn_dashboard_tile_domains().items()
        ):
            tiles.append({
                'key': key,
                'label': label,
                'icon': icon,
                'count': self.env[model].search_count(domain),
            })
        return tiles

    @api.model
    def action_open_dyn_dashboard_tile(self, tile_key):
        """Return the act_window to open when a dashboard tile is
        clicked, pre-filtered to that tile's records."""
        entry = self._dyn_dashboard_tile_domains().get(tile_key)
        if not entry:
            raise UserError(_('Unknown dashboard tile: %s', tile_key))
        model, domain, label, _icon = entry
        return {
            'type': 'ir.actions.act_window',
            'name': label,
            'res_model': model,
            'view_mode': 'list,form',
            'views': [(False, 'list'), (False, 'form')],
            'domain': domain,
        }
