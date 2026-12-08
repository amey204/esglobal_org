from urllib.parse import quote

from odoo import fields, http
from odoo.exceptions import AccessError, MissingError, UserError
from odoo.http import request
from odoo.addons.portal.controllers.portal import CustomerPortal
from .portal import _esg_track


class EsgMenuProposalPortal(CustomerPortal):

    def _esg_staff(self):
        """Name of the signed-in sales user editing for the client, else False."""
        user = request.env.user
        if user._is_public() or not user.has_group('sales_team.group_sale_salesman'):
            return False
        return user.name

    def _esg_proposal(self, proposal_id, access_token):
        return self._document_check_access('esg.menu.proposal', proposal_id, access_token=access_token)

    @http.route('/menu-proposal/<int:proposal_id>', type='http', auth='public', website=True)
    def esg_menu_proposal_page(self, proposal_id, access_token=None, error=None, done=None, **kw):
        try:
            proposal = self._esg_proposal(proposal_id, access_token)
        except (AccessError, MissingError):
            return request.redirect('/my')
        if not done:
            _esg_track(proposal, 'opened')
        book = proposal.sudo()._esg_price_book()
        chosen, chosen_opts, chosen_parts, combo_names, chosen_recipes = {}, {}, {}, {}, {}
        selected_ids = (proposal.selected_package_ids or proposal.selected_package_id).ids
        form_name, form_notes = proposal.submitted_by or proposal.partner_id.name, proposal.client_notes
        retry = request.session.pop('esgm_retry_%s' % proposal.id, None) if error else None
        if retry:
            # A refused submission: show what the client had entered, not the last saved menu.
            selected_ids = retry.get('package_ids') or selected_ids
            chosen = {int(k): v for k, v in retry.get('picks', {}).items()}
            chosen_parts = {int(k): v for k, v in retry.get('builds', {}).items()}
            combo_names = {int(k): v for k, v in retry.get('combo_names', {}).items()}
            chosen_opts = {tuple(int(x) for x in k.split('_')): v for k, v in retry.get('options', {}).items()}
            chosen_recipes = {tuple(int(x) for x in k.split('_')): v for k, v in retry.get('recipes', {}).items()}
            form_name, form_notes = retry.get('name') or form_name, retry.get('notes') or form_notes
        else:
            for choice in proposal.choice_ids:
                if choice.part_id:
                    chosen_parts.setdefault(choice.part_id.id, []).append(choice.dish_id.id)
                    combo_names[choice.slot_id.id] = choice.combo_name
                    continue
                chosen.setdefault(choice.slot_id.id, []).append(choice.dish_id.id)
                chosen_opts[(choice.slot_id.id, choice.dish_id.id)] = choice.option_ids.ids
                if choice.recipe_json:
                    chosen_recipes[(choice.slot_id.id, choice.dish_id.id)] = choice.recipe_json
        # The saved record, never the URL, decides whether a menu was received.
        submitted = bool(proposal.choice_ids) and proposal.state in ('submitted', 'applied') and not retry
        just_now = submitted and done and proposal.submitted_at and \
            (fields.Datetime.now() - proposal.submitted_at).total_seconds() < 900
        receipt = proposal.sudo()._esg_receipt_courses() if submitted else []
        values = {
            'proposal': proposal, 'access_token': access_token or proposal.access_token, 'error': error,
            'done': done, 'chosen': chosen, 'chosen_opts': chosen_opts, 'chosen_parts': chosen_parts,
            'combo_names': combo_names, 'res_company': proposal.company_id,
            'book': book, 'book_json': proposal.sudo()._esg_client_book_json(book),
            'chosen_recipes': chosen_recipes,
            'show_prices': proposal.lead_id.sudo().esg_menu_show_prices,
            'selected_ids': selected_ids, 'form_name': form_name, 'form_notes': form_notes,
            'submitted': submitted, 'just_now': just_now, 'receipt': receipt,
            'can_edit': proposal.sudo()._esg_client_can_edit(staff=self._esg_staff()),
            'staff_edit': bool(self._esg_staff()) and not proposal.sudo().esg_client_edit_allowed,
            'locked': proposal.sudo().esg_locked,
        }
        return request.render('custom_crm_sales.esg_menu_proposal_portal', values)

    @http.route('/menu-proposal/<int:proposal_id>/submit', type='http', auth='public', website=True,
                methods=['POST'])
    def esg_menu_proposal_submit(self, proposal_id, access_token=None, package_id=None, name=None, notes=None,
                                 **post):
        try:
            proposal = self._esg_proposal(proposal_id, access_token)
        except (AccessError, MissingError):
            return request.redirect('/my')
        url = '/menu-proposal/%s?access_token=%s' % (proposal.id, proposal.access_token)
        try:
            wanted = {int(v) for v in request.httprequest.form.getlist('package_ids') if str(v).isdigit()}
            if package_id and str(package_id).isdigit():
                wanted.add(int(package_id))
            package = proposal.package_ids.filtered(lambda p: p.id in wanted)
            if not package:
                raise UserError(request.env._('Choose at least one menu set.'))
            form = request.httprequest.form
            picks, options, builds, combo_names, recipes = {}, {}, {}, {}, {}
            for pid in package.ids:
                for key in form.keys():
                    values = [int(v) for v in form.getlist(key) if v.isdigit()]
                    if key.startswith('p%s_s' % pid):
                        picks[int(key[len('p%s_s' % pid):])] = values
                    elif key.startswith('p%s_q' % pid):
                        builds[int(key[len('p%s_q' % pid):])] = values
                    elif key.startswith('o%s_s' % pid):
                        slot_part, dish_part = key[len('o%s_s' % pid):].split('_d', 1)
                        dish_id = int(dish_part.split('_g', 1)[0])
                        options.setdefault((int(slot_part), dish_id), []).extend(values)
                    elif key.startswith('r%s_s' % pid):
                        slot_part, dish_part = key[len('r%s_s' % pid):].split('_d', 1)
                        recipes[(int(slot_part), int(dish_part))] = form.get(key)
                    elif key.startswith('cn%s_s' % pid):
                        combo_names[int(key[len('cn%s_s' % pid):])] = form.get(key)
            proposal.sudo().with_context(esg_staff_edit=self._esg_staff())._esg_client_submit(package, picks, (name or '').strip(), (notes or '').strip(),
                                               options=options, builds=builds, combo_names=combo_names,
                                               recipes=recipes)
        except (UserError, ValueError) as error:
            entered = locals()
            p_ids, p_picks, p_builds = entered.get('wanted') or set(), entered.get('picks') or {}, entered.get('builds') or {}
            p_names, p_opts, p_recs = entered.get('combo_names') or {}, entered.get('options') or {}, entered.get('recipes') or {}
            try:
                request.session['esgm_retry_%s' % proposal.id] = {
                    'package_ids': sorted(p_ids),
                    'picks': {str(k): v for k, v in p_picks.items()},
                    'builds': {str(k): v for k, v in p_builds.items()},
                    'combo_names': {str(k): v for k, v in p_names.items()},
                    'options': {'%s_%s' % k: v for k, v in p_opts.items()},
                    'recipes': {'%s_%s' % k: v for k, v in p_recs.items()},
                    'name': name, 'notes': notes,
                }
            except Exception:  # noqa: BLE001 - the error message still shows
                pass
            return request.redirect(url + '&error=%s' % quote(str(error)[:200]), code=303)
        _esg_track(proposal, 'submitted')
        return request.redirect(url + '&done=1', code=303)

    @http.route('/menu-proposal/<int:proposal_id>/request-change', type='http', auth='public', website=True,
                methods=['POST'])
    def esg_menu_proposal_request_change(self, proposal_id, access_token=None, message=None, **post):
        try:
            proposal = self._esg_proposal(proposal_id, access_token)
        except (AccessError, MissingError):
            return request.redirect('/my')
        url = '/menu-proposal/%s?access_token=%s' % (proposal.id, proposal.access_token)
        try:
            proposal.sudo()._esg_client_request_change(message)
        except UserError as error:
            return request.redirect(url + '&error=%s' % quote(str(error)[:200]), code=303)
        return request.redirect(url + '&requested=1', code=303)
