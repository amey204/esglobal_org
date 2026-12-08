# -*- coding: utf-8 -*-
"""Industrial catering: the client plans the menu cycle on a web page.

Operations share a link; the client sees one menu week at a time, each day
with its meals and courses, and picks a dish per course from the kitchen's
dish library. Saving writes the menu cycle of the enquiry (the same lines the
operator edits in the backend with Plan a Day / Copy a Week). The operator
decides which courses each meal has, how many weeks and days the cycle runs.
"""
import json
import math

from dateutil.relativedelta import relativedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .esg_meal_type import _selection as _meal_selection_fn, meal_label, meal_order

DEFAULT_COURSES = {
    'breakfast': ['main', 'rice_bread', 'beverage'],
    'snack': ['beverage', 'dessert'],
    'midnight': ['main', 'rice_bread', 'beverage'],
}
DEFAULT_MAIN = ['salad', 'main', 'veg_option', 'side', 'rice_bread', 'dessert']
DAY_NAMES = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']


class EsgMenuCycleShare(models.Model):
    _name = 'esg.menu.cycle.share'
    _inherit = ['portal.mixin', 'mail.thread']
    _description = 'Client Menu Cycle Planner'
    _order = 'id desc'

    name = fields.Char(compute='_compute_name', store=True)
    lead_id = fields.Many2one('crm.lead', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='lead_id.company_id', store=True)
    partner_id = fields.Many2one(related='lead_id.partner_id', store=True, string='Client')
    weeks = fields.Integer(string='Menu Weeks', default=1, required=True,
                           help='How many different menu weeks the client plans (the client may choose 2 to 5).')
    weeks_option = fields.Selection(
        [('1', '1 week: the same menu every week'),
         ('2', '2 weeks: week 1 in the 1st and 3rd week of each month, week 2 in the 2nd and 4th'),
         ('3', '3 weeks: weeks 1, 2, 3 in the first three weeks of each month, week 1 again in the 4th'),
         ('4', '4 weeks: one menu per week of the month'),
         ('5', '5 weeks: one menu per week of the month, week 5 in a fifth week')],
        string='Menu Rotation', compute='_compute_weeks_option', inverse='_inverse_weeks_option',
        help='How many different menu weeks the client plans; they repeat in turn over the contract.')
    max_weeks = fields.Integer(compute='_compute_weeks_option', string='Longest Rotation')
    contract_start = fields.Date(string='Contract Start')
    workers = fields.Integer(string='Daily Headcount')
    days_per_week = fields.Selection(related='lead_id.esg_cat_service_days', readonly=False, string='Service Days')
    row_ids = fields.One2many('esg.menu.cycle.share.row', 'share_id', string='Courses per Meal', copy=True)
    state = fields.Selection([('open', 'Open to Client'), ('submitted', 'Client Saved'), ('closed', 'Closed')],
                             default='open', tracking=True)
    submitted_at = fields.Datetime(readonly=True)
    submitted_by = fields.Char(readonly=True)
    client_notes = fields.Text(readonly=True)

    @api.depends('weeks', 'contract_start', 'lead_id.duration', 'lead_id.duration_unit')
    def _compute_weeks_option(self):
        for share in self:
            share.weeks_option = str(min(max(share.weeks or 1, 1), 5))
            share.max_weeks = share._esg_max_weeks()

    def _inverse_weeks_option(self):
        for share in self:
            weeks = int(share.weeks_option or 1)
            if weeks > share._esg_max_weeks():
                raise ValidationError(_('A %(w)s-week rotation needs a contract of at least %(w)s weeks; this one runs '
                                        '%(c)s.', w=weeks, c=share._esg_contract_weeks()))
            share.weeks = weeks
            share._esg_contract_to_lead()

    def _esg_contract_weeks(self):
        self.ensure_one()
        start = self.contract_start or fields.Date.context_today(self)
        return max(1, math.ceil(((self._esg_contract_end() - start).days + 1) / 7))

    def _esg_max_weeks(self):
        """Up to 5 menu weeks, never more weeks than the contract has."""
        self.ensure_one()
        return max(1, min(5, self._esg_contract_weeks()))

    @api.depends('lead_id.name')
    def _compute_name(self):
        for share in self:
            share.name = _('Menu planner: %s', share.lead_id.name or '')

    def _compute_access_url(self):
        super()._compute_access_url()
        for share in self:
            share.access_url = '/menu-cycle/%s' % share.id

    @api.model
    def _esg_defaults(self, lead):
        cycle = lead.esg_cat_cycle_id
        if cycle and cycle.mode == 'weeks' and cycle.length:
            weeks = cycle.length
        elif lead.esg_cat_cycle_days:
            weeks = max(1, math.ceil(lead.esg_cat_cycle_days / 7))
        else:
            weeks = max(lead.esg_cat_menu_line_ids.mapped('cycle_week') or [1])
        meals = lead.esg_cat_meal_type_ids.mapped('code') or sorted(
            set(lead.esg_cat_menu_line_ids.mapped('meal')), key=lambda m: meal_order(self.env).get(m, 99)) \
            or ['lunch']
        Course = self.env['esg.catering.course']
        rows = []
        for meal in meals:
            codes = DEFAULT_COURSES.get(meal, DEFAULT_MAIN)
            courses = Course.search([('code', 'in', codes)])
            used = lead.esg_cat_menu_line_ids.filtered(lambda l, m=meal: l.meal == m).mapped('course_id')
            for seq, course in enumerate((courses | used).sorted('sequence')):
                rows.append(fields.Command.create({'meal': meal, 'course_id': course.id, 'sequence': seq}))
        start = lead.expected_start_date if 'expected_start_date' in lead._fields else False
        return {'lead_id': lead.id, 'weeks': weeks, 'row_ids': rows,
                'contract_start': start or fields.Date.context_today(self),
                'workers': lead.esg_cat_headcount or 0}

    def _esg_contract_end(self):
        """Start + the enquiry's duration (12 months when none is set), less one day."""
        self.ensure_one()
        lead = self.lead_id
        start = self.contract_start or fields.Date.context_today(self)
        amount = int(lead.duration or 0) if 'duration' in lead._fields else 0
        unit = (lead.duration_unit if 'duration_unit' in lead._fields else False) or 'months'
        if not amount:
            amount, unit = 12, 'months'
        return start + relativedelta(**{unit: amount}) - relativedelta(days=1)

    def _esg_book(self):
        """Recipes per serving of every dish on the planner (no prices: industrial menus are quoted per meal)."""
        self.ensure_one()
        self = self.with_company(self.company_id)
        rec = {}
        for meal, label, rows in self._esg_layout():
            for row, course, dishes in rows:
                for dish in dishes:
                    if dish.id in rec:
                        continue
                    comps = []
                    for comp, portions in dish._esg_client_components():
                        lines = comp._esg_client_recipe()
                        if lines:
                            comps.append({'id': comp.id, 'n': comp.name, 'w': portions, 'lines': lines})
                    if comps:
                        rec[dish.id] = comps
        return {'rec': rec, 'add': self.env['esg.catering.dish']._esg_client_addable(self.company_id)}

    def _esg_book_json(self, book):
        strip = lambda line: {k: v for k, v in line.items() if k != 'c'}
        return json.dumps({'rec': {str(d): [dict(c, lines=[strip(l) for l in c['lines']]) for c in comps]
                                   for d, comps in book['rec'].items()},
                           'add': [strip(l) for l in book['add']]})

    def _esg_recipe_tools(self):
        """The event menu's recipe parser, sized to this contract's headcount."""
        return self.env['esg.menu.proposal'].new({'guests': max(self.workers or 1, 1)})

    def _esg_current_recipes(self):
        """{(day, meal, course_id): {dish_id: request}} from the enquiry."""
        out = {}
        for line in self.lead_id.sudo().esg_cat_menu_line_ids.filtered('client_recipe_json'):
            try:
                out.setdefault((line.day, line.meal, line.course_id.id), {})[line.dish_id.id] = json.loads(
                    line.client_recipe_json)
            except ValueError:
                continue
        return out

    def action_send(self):
        for share in self:
            if not share.row_ids:
                raise UserError(_('Add the courses each meal has first.'))
            share._portal_ensure_token()
            share.state = 'open'
            link = share.get_base_url() + share.get_portal_url()
            share.lead_id.message_post(body=Markup('%s <a href="%s" target="_blank">%s</a>') % (
                _('Menu planner link for the client:'), link, link))
        self.ensure_one()
        template = self.env.ref('custom_crm_sales.mail_template_esg_menu_cycle', raise_if_not_found=False)
        return {
            'type': 'ir.actions.act_window', 'res_model': 'mail.compose.message', 'view_mode': 'form',
            'views': [(False, 'form')], 'target': 'new',
            'context': {
                'default_model': self._name, 'default_res_ids': self.ids,
                'default_template_id': template.id if template else False,
                'default_composition_mode': 'comment', 'default_email_layout_xmlid': 'mail.mail_notification_light',
                'force_email': True,
            },
        }

    def action_open_link(self):
        self.ensure_one()
        self._portal_ensure_token()
        return {'type': 'ir.actions.act_url', 'url': self.get_portal_url(), 'target': 'new'}

    def action_close(self):
        self.write({'state': 'closed'})
        return True

    def action_reopen(self):
        self.write({'state': 'open'})
        return True

    # ------------------------------------------------------------------ page data
    def _esg_layout(self):
        """[(meal, label, [(row, course, dishes)])] in serving order."""
        self.ensure_one()
        order = meal_order(self.env)
        Dish = self.env['esg.catering.dish'].sudo()
        cache = {}
        out = []
        for meal in sorted(set(self.row_ids.mapped('meal')), key=lambda m: order.get(m, 99)):
            rows = []
            for row in self.row_ids.filtered(lambda r, m=meal: r.meal == m).sorted('sequence'):
                if row.course_id.id not in cache:
                    cache[row.course_id.id] = Dish.search([
                        ('course_id', '=', row.course_id.id), ('esg_variant_of_id', '=', False),
                        ('company_id', 'in', [self.company_id.id, False])], order='name')
                rows.append((row, row.course_id, cache[row.course_id.id]))
            out.append((meal, meal_label(self.env, meal), rows))
        return out

    def _esg_current(self):
        """{(day, meal, course_id): [dish ids]} from the enquiry's menu (rejected dishes left out)."""
        current = {}
        for line in self.lead_id.sudo().esg_cat_menu_line_ids.filtered(
                lambda l: l.feedback != 'rejected' and l.dish_id).sorted(lambda l: (l.day, l.sequence, l.id)):
            current.setdefault((line.day, line.meal, line.course_id.id), []).append(line.dish_id.id)
        return current

    def _esg_locked(self):
        """Closed = final: nobody edits the menu (changes then go through the week plan). Confirming the sales
        order closes the planner; reopening it (Open to Client) allows edits again."""
        self.ensure_one()
        return self.state == 'closed'

    def _esg_client_save(self, picks, name, notes, recipes=None, cycle_length=None, start=None, workers=None):
        """picks: {(day, meal, course_id): [dish ids]} for every slot shown on the page;
        recipes: {(day, meal, course_id): {dish_id: raw request}}."""
        self.ensure_one()
        if self._esg_locked():
            raise UserError(_('This menu planner is closed. Please contact us for changes.'))
        lead = self.lead_id.sudo()
        contract = {}
        if cycle_length and 1 <= cycle_length <= 8:
            contract['weeks'] = cycle_length
        if start:
            contract['contract_start'] = start
        if workers and workers > 0:
            contract['workers'] = workers
        if contract:
            self.write(contract)
            self._esg_contract_to_lead()
        recipes = recipes or {}
        book = self._esg_book()
        tools = self._esg_recipe_tools()
        client = lead.partner_id.commercial_partner_id.name or lead.partner_id.name or lead.name
        allowed = {(r.meal, r.course_id.id) for r in self.row_ids}
        Dish = self.env['esg.catering.dish'].sudo()
        Line = self.env['esg.catering.menu.line'].sudo()
        max_day = max(self.weeks, 5) * 7
        changed = 0
        for (day, meal, course_id), dish_ids in picks.items():
            if (meal, course_id) not in allowed or not 1 <= day <= max_day:
                continue
            dishes = Dish.browse(dish_ids).exists().filtered(
                lambda d: d.course_id.id == course_id and d.company_id in (self.company_id, Dish.company_id))
            existing = lead.esg_cat_menu_line_ids.filtered(
                lambda l: l.day == day and l.meal == meal and l.course_id.id == course_id
                and l.feedback != 'rejected').sorted(lambda l: (l.sequence, l.id))
            if existing.mapped('dish_id').ids == dishes.ids:
                continue
            changed += 1
            for index, dish in enumerate(dishes):
                vals = {'dish_id': dish.id, 'dish': dish.name, 'course_id': course_id, 'is_veg': dish.is_veg,
                        'cuisine_id': dish.cuisine_id.id, 'portion': dish.portion, 'calories': dish.calories,
                        'allergens': dish.allergens, 'diet': dish.diet, 'sequence': (index + 1) * 10}
                if index < len(existing):
                    line = existing[index]
                    if line.dish_id != dish:
                        vals.update(sampled=False, feedback_id=False, feedback=False, feedback_note=False,
                                    client_recipe_json=False, recipe_dish_id=False, recipe_share=0.0,
                                    custom_note=False)
                        line.write(vals)
                else:
                    Line.create(dict(vals, lead_id=lead.id, day=day, meal=meal))
            existing[len(dishes):].unlink()
        changed += self._esg_save_recipes(picks, recipes, book, tools, client)
        # Menu weeks beyond the rotation the client chose are no longer served.
        # (A 2- to 4-week rotation keeps menu week 5, days 29-35: it is served in a month's fifth week.)
        keep_fifth = 1 < self.weeks < 5
        lead.esg_cat_menu_line_ids.filtered(lambda l: l.day > self.weeks * 7 and (l.meal, l.course_id.id) in allowed
                                            and l.feedback != 'rejected'
                                            and not (keep_fifth and 29 <= l.day <= 35)).unlink()
        self.write({'state': 'submitted', 'submitted_at': fields.Datetime.now(), 'submitted_by': name,
                    'client_notes': notes})
        lead.message_post(body=_('%(who)s saved the menu cycle on the planner (%(n)s course slots changed).',
                                 who=name or self.partner_id.name or _('The client'), n=changed))
        if changed:
            lead.activity_schedule('mail.mail_activity_data_todo', user_id=lead.user_id.id or self.env.uid,
                                   summary=_('Client updated the menu cycle: review it'))
        return changed


class EsgMenuCycleShareRecipes(models.Model):
    _inherit = 'esg.menu.cycle.share'

    def _esg_contract_to_lead(self):
        """Rotation, start and headcount the client confirmed go back to the enquiry."""
        for share in self:
            lead = share.lead_id.sudo()
            vals = {}
            Cycle = self.env['esg.catering.menu.cycle'].sudo()
            cycle = Cycle.search([('mode', '=', 'weeks'), ('length', '=', share.weeks)], limit=1)
            if not cycle:
                cycle = Cycle.create({'name': _('%s-week rotation', share.weeks), 'mode': 'weeks',
                                      'length': share.weeks})
            if lead.esg_cat_cycle_id != cycle:
                vals['esg_cat_cycle_id'] = cycle.id
            if share.contract_start and 'expected_start_date' in lead._fields:
                vals['expected_start_date'] = share.contract_start
            if share.workers and lead.esg_cat_headcount != share.workers:
                vals['esg_cat_headcount'] = share.workers
            if vals:
                lead.write(vals)

    def _esg_save_recipes(self, picks, recipes, book, tools, client):
        """Ingredient-level requests per scheduled dish: a client version of the dish for the share of the
        headcount that asked for it. Unchanged requests keep their version."""
        lead = self.lead_id.sudo()
        guests = max(self.workers or 1, 1)
        changed = 0
        for key, dish_ids in picks.items():
            day, meal, course_id = key
            requested = recipes.get(key, {})
            lines = lead.esg_cat_menu_line_ids.filtered(
                lambda l: l.day == day and l.meal == meal and l.course_id.id == course_id
                and l.feedback != 'rejected')
            for line in lines:
                raw = requested.get(line.dish_id.id)
                rec = tools._esg_parse_recipe(line.dish_id, raw, book) if raw else {}
                new_json = json.dumps(rec, sort_keys=True) if rec else False
                old_json = json.dumps(json.loads(line.client_recipe_json), sort_keys=True) \
                    if line.client_recipe_json else False
                if new_json == old_json:
                    continue
                changed += 1
                if not rec:
                    line.write({'client_recipe_json': False, 'recipe_dish_id': False, 'recipe_share': 0.0,
                                'custom_note': False})
                    continue
                version, share = self._esg_tailor(line.dish_id, rec, tools, client, guests)
                line.write({'client_recipe_json': new_json, 'recipe_dish_id': version.id, 'recipe_share': share,
                            'custom_note': tools._esg_recipe_lines(line.dish_id, new_json)})
        return changed

    def _esg_tailor(self, dish, rec, tools, client, guests):
        """(client version of the dish, share of the headcount it is cooked for)."""
        Dish = self.env['esg.catering.dish']
        comps = dish._esg_client_components()
        options = self.env['esg.catering.custom.option']
        if len(comps) == 1 and comps[0][0] == dish:
            req = rec[str(dish.id)]
            text = tools._esg_recipe_lines(dish, json.dumps({str(dish.id): req}))
            version = dish._esg_client_recipe_dish({int(k): v for k, v in req['q'].items()}, options, client, text)
            return version, min(req['s'] / guests, 1.0)
        parts = []
        for comp, portions in comps:
            req = rec.get(str(comp.id))
            if not req:
                parts.append((comp, portions))
                continue
            text = tools._esg_recipe_lines(comp, json.dumps({str(comp.id): req}))
            version = comp._esg_client_recipe_dish({int(k): v for k, v in req['q'].items()}, options, client, text)
            share = min(req['s'] / guests, 1.0)
            parts.append((version, portions * share))
            if share < 1.0:
                parts.append((comp, portions * (1.0 - share)))
        combo = Dish._esg_build_combo('%s (client recipe, %s)' % (dish.name, client),
                                      Dish.browse([p[0].id for p in parts]), dish.course_id,
                                      self.lead_id.company_id, portions=[p[1] for p in parts])
        combo.esg_variant_of_id = dish
        combo.esg_variant_note = tools._esg_recipe_lines(dish, json.dumps(rec))
        return combo, 1.0


class EsgMenuCycleShareRow(models.Model):
    _name = 'esg.menu.cycle.share.row'
    _description = 'Client Menu Planner Course'
    _order = 'share_id, meal_sequence, sequence, id'

    share_id = fields.Many2one('esg.menu.cycle.share', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    meal = fields.Selection(selection=_meal_selection_fn, required=True, default='lunch')
    meal_sequence = fields.Integer(compute='_compute_meal_sequence', store=True)
    course_id = fields.Many2one('esg.catering.course', required=True, ondelete='restrict')
    note = fields.Char(string='Client Hint', help='Shown under the course, e.g. one curry, one dry dish.')

    @api.depends('meal')
    def _compute_meal_sequence(self):
        for row in self:
            row.meal_sequence = meal_order(self.env).get(row.meal, 99)


class CrmLeadMenuCycleShare(models.Model):
    _inherit = 'crm.lead'

    esg_menu_share_ids = fields.One2many('esg.menu.cycle.share', 'lead_id', string='Client Menu Planners')

    def action_esg_menu_share(self):
        self.ensure_one()
        share = self.esg_menu_share_ids[:1]
        if not share:
            share = self.env['esg.menu.cycle.share'].create(self.env['esg.menu.cycle.share']._esg_defaults(self))
        return {'type': 'ir.actions.act_window', 'res_model': 'esg.menu.cycle.share', 'res_id': share.id,
                'view_mode': 'form', 'target': 'current'}


class SaleOrderMenuShareClose(models.Model):
    _inherit = 'sale.order'

    def action_confirm(self):
        result = super().action_confirm()
        shares = self.env['esg.menu.cycle.share'].sudo().search([
            ('lead_id', 'in', self.opportunity_id.ids), ('state', '!=', 'closed')])
        if shares:
            shares.write({'state': 'closed'})
            for share in shares:
                share.message_post(body=_('Closed: the contract is confirmed, the menu is final.'))
        return result
