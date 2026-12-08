from odoo import _, http
from odoo.exceptions import AccessError, MissingError, UserError
from odoo.http import request

from odoo.addons.portal.controllers.portal import CustomerPortal

from ..models.common import ecs_meals


class EcsMenuChangePortal(CustomerPortal):

    def _ecs_change(self, change_id, access_token):
        return self._document_check_access('ecs.menu.change', change_id, access_token=access_token)

    @http.route('/my/ecs/menu-change/<int:change_id>', type='http', auth='public', website=True,
                methods=['GET', 'POST'])
    def ecs_menu_change(self, change_id, access_token=None, **post):
        try:
            change = self._ecs_change(change_id, access_token)
        except (AccessError, MissingError):
            return request.redirect('/my')
        change = change.sudo()
        message = error = False
        if request.httprequest.method == 'POST':
            form = request.httprequest.form
            picks, adds, heads = {}, {}, {}
            for key in form.keys():
                values = [v for v in form.getlist(key) if v]
                if key.startswith('d:') and values:
                    _p, date, meal, line_id = key.split(':', 3)
                    value = values[-1]
                    if value == 'remove' or value.isdigit():
                        picks[(date, meal, int(line_id))] = value if value == 'remove' else int(value)
                elif key.startswith('a:'):
                    _p, date, meal = key.split(':', 2)
                    adds[(date, meal)] = [int(v) for v in values if v.isdigit()]
                elif key.startswith('h:') and values and values[-1].isdigit():
                    _p, date, meal = key.split(':', 2)
                    heads[(date, meal)] = int(values[-1])
            try:
                who = (post.get('who') or '').strip() or (
                    request.env.user.name if request.env.user._is_internal() else '')
                n = change._ecs_client_submit(picks, post.get('note'), who,
                                              adds=adds, heads=heads)
                message = _('Thank you: %s change(s) sent to your catering team. They will confirm the price '
                            'before the changes are served. You can still edit them below.', n)
            except UserError as err:
                error = err.args[0]
        slots = change._ecs_slots()
        dishes = change._ecs_client_dishes(change.company_id)
        options = {}
        for _d, _m, _h, pairs in slots:
            for line, _dish in pairs:
                options.setdefault(line.course_id.id, dishes.filtered(lambda d, c=line.course_id: d.course_id == c))
        groups = []
        for dish in dishes:
            if not groups or groups[-1][0] != dish.course_id:
                groups.append((dish.course_id, []))
            groups[-1][1].append(dish)
        lines = change.line_ids
        requested = {(str(l.date), l.meal, l.dish_from_id.id): (l.dish_to_id.id if l.kind == 'replace' else 'remove')
                     for l in lines.filtered(lambda l: l.kind in ('replace', 'remove'))}
        added = {}
        for l in lines.filtered(lambda l: l.kind == 'add'):
            added.setdefault((str(l.date), l.meal), []).append(l.dish_to_id.id)
        new_heads = {(str(l.date), l.meal): l.heads_to for l in lines.filtered(lambda l: l.kind == 'heads')}
        values = {
            'change': change, 'slots': slots, 'options': options, 'requested': requested, 'groups': groups,
            'added': added, 'new_heads': new_heads,
            'meals': dict(ecs_meals(request.env)), 'message': message, 'error': error,
            'access_token': access_token or change.access_token, 'res_company': change.company_id,
            'no_breadcrumbs': True, 'editable': change.state in ('shared', 'submitted') or (
                change.state == 'draft' and not change.client_link_allowed and request.env.user._is_internal()),
        }
        return request.render('esglobal_ecs_delivery.portal_ecs_menu_change', values)
