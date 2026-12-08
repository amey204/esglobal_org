import json

from odoo import fields, http
from odoo.exceptions import AccessError, MissingError, UserError, ValidationError
from odoo.http import request
from odoo.addons.portal.controllers.portal import CustomerPortal
from .portal import _esg_track

from ..models.esg_menu_cycle_share import DAY_NAMES


class EsgMenuCyclePortal(CustomerPortal):

    def _esg_share(self, share_id, access_token):
        return self._document_check_access('esg.menu.cycle.share', share_id, access_token=access_token)

    def _esg_render(self, share, access_token, current, error=None, done=None, recipes=None):
        days = int(share.days_per_week)
        book = share.sudo()._esg_book()
        if recipes is None:
            recipes = share.sudo()._esg_current_recipes()
        values = {
            'share': share, 'access_token': access_token or share.access_token, 'error': error, 'done': done,
            'layout': share._esg_layout(), 'current': current,
            'weeks': list(range(1, max(share.weeks, 5) + 1)),
            'cycle_length': share.weeks,
            'max_weeks': share._esg_max_weeks(),
            'contract_start': share.contract_start or fields.Date.context_today(share),
            'contract_end': share.sudo()._esg_contract_end(),
            'workers': share.workers or share.lead_id.sudo().esg_cat_headcount or 0,
            'book': book, 'book_json': share.sudo()._esg_book_json(book),
            'recipes': {'%s:%s:%s' % k: {str(d): v for d, v in m.items()} for k, m in recipes.items()},
            'json': json,
            'days': [(d, DAY_NAMES[d][:3], DAY_NAMES[d]) for d in range(days)],
            'repeat_ok': {c.id for c in share.row_ids.mapped('course_id') if c.allow_repeat},
            'res_company': share.company_id,
        }
        return request.render('custom_crm_sales.esg_menu_cycle_portal', values)

    @http.route('/menu-cycle/<int:share_id>', type='http', auth='public', website=True)
    def esg_menu_cycle_page(self, share_id, access_token=None, done=None, **kw):
        try:
            share = self._esg_share(share_id, access_token)
        except (AccessError, MissingError):
            return request.redirect('/my')
        if not done:
            _esg_track(share, 'opened')
        return self._esg_render(share, access_token, share._esg_current(), done=done)

    @http.route('/menu-cycle/<int:share_id>/save', type='http', auth='public', website=True, methods=['POST'])
    def esg_menu_cycle_save(self, share_id, access_token=None, name=None, notes=None, **post):
        try:
            share = self._esg_share(share_id, access_token)
        except (AccessError, MissingError):
            return request.redirect('/my')
        form = request.httprequest.form
        picks, recipes = {}, {}
        for slot in form.getlist('slot'):
            try:
                day, meal, course = slot.split(':', 2)[0], slot.split(':')[1], slot.split(':')[-1]
                key = (int(day), meal, int(course))
            except (ValueError, IndexError):
                continue
            picks[key] = [int(v) for v in form.getlist('s:%s' % slot) if v.isdigit()]
            raw = form.get('rcp:%s' % slot)
            if raw:
                try:
                    recipes[key] = {int(d): json.dumps(v) for d, v in json.loads(raw).items()}
                except (ValueError, TypeError, AttributeError):
                    pass

        def _int(value):
            try:
                return int(value)
            except (TypeError, ValueError):
                return None
        start = None
        try:
            start = fields.Date.to_date(post.get('contract_start')) if post.get('contract_start') else None
        except ValueError:
            start = None
        try:
            with request.env.cr.savepoint():
                share.sudo()._esg_client_save(picks, (name or '').strip(), (notes or '').strip(), recipes=recipes,
                                              cycle_length=_int(post.get('cycle_length')), start=start,
                                              workers=_int(post.get('workers')))
        except (UserError, ValidationError) as error:
            return self._esg_render(share, access_token, picks, error=str(error), recipes=recipes and {
                k: {d: json.loads(v) for d, v in m.items()} for k, m in recipes.items()})
        _esg_track(share, 'submitted')
        return request.redirect('/menu-cycle/%s?access_token=%s&done=1' % (share.id, share.access_token))
