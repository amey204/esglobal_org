"""Menu change requests on a running contract (week plan or day plan).

The planner shares a link with the client from a week (or a day): the client sees the menu already chosen for
those days and picks other dishes. The request comes back to the planner with the food cost difference, goes
to Sales, who amend the order (an extra line, invoiced with the contract) and, once agreed, the changes apply
to those dates only (as approved menu replacements, so production, procurement and the kitchen follow).
"""
from collections import defaultdict
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .common import ecs_meal_selection

STATES = [('draft', 'Draft'), ('shared', 'Shared with Client'), ('submitted', 'Client Requested'),
          ('sales', 'With Sales'), ('done', 'Applied'), ('refused', 'Refused')]


class SaleOrderMenuChangeLink(models.Model):
    _inherit = 'sale.order'

    ecs_client_menu_link = fields.Selection(
        [('auto', 'By service type'), ('yes', 'Yes'), ('no', 'No')], default='auto',
        string='Client Changes Menu by Link',
        help='Whether the client may change the menu of a week or a day from a link. By service type: events '
             'yes, industrial contracts no (operations change the menu internally).')

    def _ecs_client_link_allowed(self):
        self.ensure_one()
        if self.ecs_client_menu_link == 'auto':
            return self.esg_cat_mode == 'event'
        return self.ecs_client_menu_link == 'yes'


class EcsOrderPlanningMenuLink(models.Model):
    _inherit = 'ecs.order.planning'

    ecs_client_menu_link = fields.Selection(related='order_id.ecs_client_menu_link', readonly=False)


class EcsMenuChange(models.Model):
    _name = 'ecs.menu.change'
    _description = 'Menu Change Request'
    _inherit = ['portal.mixin', 'mail.thread', 'mail.activity.mixin']
    _order = 'id desc'

    name = fields.Char(compute='_compute_name', store=True)
    order_id = fields.Many2one('sale.order', required=True, index=True)
    company_id = fields.Many2one(related='order_id.company_id', store=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    partner_id = fields.Many2one(related='order_id.partner_id', store=True, string='Client')
    week_plan_id = fields.Many2one('ecs.week.plan', string='Week Plan', index=True)
    day_plan_id = fields.Many2one('ecs.week.plan.day', string='Day Plan', index=True)
    date_from = fields.Date(required=True)
    date_to = fields.Date(required=True)
    state = fields.Selection(STATES, default='draft', required=True, tracking=True)
    line_ids = fields.One2many('ecs.menu.change.line', 'change_id', string='Requested Changes')
    client_note = fields.Text(string='Client Note')
    requested_by = fields.Char(readonly=True)
    cost_delta = fields.Monetary(compute='_compute_totals', store=True, string='Food Cost Difference')
    price = fields.Monetary(string='Price to Client', tracking=True,
                            help='What the client pays for the change (Sales sets it; default: the food cost '
                                 'difference plus the contract margin).')
    sale_line_id = fields.Many2one('sale.order.line', string='Order Line', readonly=True, copy=False)
    replacement_ids = fields.One2many('ecs.menu.replacement', 'menu_change_id', string='Applied Replacements')
    client_link_allowed = fields.Boolean(compute='_compute_client_link_allowed')

    def _compute_client_link_allowed(self):
        for rec in self:
            rec.client_link_allowed = bool(rec.order_id) and rec.order_id._ecs_client_link_allowed()

    @api.depends('order_id', 'date_from', 'date_to')
    def _compute_name(self):
        for rec in self:
            rec.name = _('Menu change · %(o)s · %(a)s–%(b)s', o=rec.order_id.name or '',
                         a=rec.date_from.strftime('%d %b') if rec.date_from else '',
                         b=rec.date_to.strftime('%d %b') if rec.date_to else '')

    @api.depends('line_ids.cost_delta')
    def _compute_totals(self):
        for rec in self:
            rec.cost_delta = sum(rec.line_ids.mapped('cost_delta'))

    def _compute_access_url(self):
        super()._compute_access_url()
        for rec in self:
            rec.access_url = '/my/ecs/menu-change/%s' % rec.id

    # ------------------------------------------------------------------ helpers
    def _ecs_sheet(self):
        return self.order_id.ecs_planning_id

    def _ecs_slots(self):
        """[(date, meal, [(menu line, dish)])] currently served on the request's dates."""
        self.ensure_one()
        Plan = self.env['ecs.production.plan']
        Mandate = self.env['ecs.mandate'].sudo()
        mandates = Mandate.search([('order_id', '=', self.order_id.id), ('date', '>=', self.date_from),
                                   ('date', '<=', self.date_to), ('state', '!=', 'cancelled')])
        seen, slots = set(), []
        for m in mandates.sorted(lambda x: (x.date, x.meal_sequence)):
            if (m.date, m.meal) in seen:
                continue
            seen.add((m.date, m.meal))
            replace = self.env['ecs.menu.replacement']._ecs_map(self.order_id, m.date, m.meal)
            dishes = [(line, replace.get(line.dish_id, line.dish_id)) for line in Plan._ecs_menu_lines(self.order_id, m)]
            heads = sum(mandates.filtered(lambda x: x.date == m.date and x.meal == m.meal).mapped('qty'))
            slots.append((m.date, m.meal, heads, dishes))
        return slots

    # ------------------------------------------------------------------ actions
    def _ecs_open(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'view_mode': 'form', 'target': 'new', 'name': self.name}

    def action_edit_internal(self):
        """Operations change the menu themselves (contracts where the client does not use the link)."""
        self.ensure_one()
        if self.state not in ('draft', 'shared', 'submitted'):
            raise UserError(_('This menu change is closed.'))
        self._portal_ensure_token()
        return {'type': 'ir.actions.act_url', 'url': self.get_portal_url(), 'target': 'new'}

    def action_share(self):
        self.ensure_one()
        if not self.client_link_allowed:
            raise UserError(_('On %s the client does not change the menu by link: operations change it with '
                              '"Change menu". To allow the link, set "Client Changes Menu by Link" on the '
                              'contract plan.', self.order_id.name))
        self._portal_ensure_token()
        self.state = 'shared'
        link = self.get_base_url() + self.get_portal_url()
        self.message_post(body=_('Link for the client to change the menu of these days: %s', link))
        if self.week_plan_id:
            self.week_plan_id.message_post(body=_('Menu change link shared with the client: %s', link))
        return {'type': 'ir.actions.act_url', 'url': self.get_portal_url(), 'target': 'new'}

    @api.model
    def _ecs_client_dishes(self, company):
        """Dishes a client may pick: the company's menu dishes, never another client's variant or combo."""
        domain = [('company_id', 'in', [company.id, False])]
        Dish = self.env['esg.catering.dish'].sudo()
        if 'esg_variant_of_id' in Dish._fields:
            domain.append(('esg_variant_of_id', '=', False))
        if 'ecs_is_combo' in Dish._fields:
            domain.append(('ecs_is_combo', '=', False))
        return Dish.search(domain, order='course_sequence, name')

    def _ecs_client_submit(self, picks, note, who, adds=None, heads=None):
        """picks: {(date, meal, menu line id): new dish id or 'remove'};
        adds: {(date, meal): [dish ids]}; heads: {(date, meal): new number of people}."""
        self.ensure_one()
        if self.state not in ('shared', 'submitted') and not (self.state == 'draft' and not self.client_link_allowed):
            raise UserError(_('This menu change is closed.'))
        adds, heads = adds or {}, heads or {}
        sheet = self._ecs_sheet()
        cache = sheet._ecs_cost_cache() if sheet else {}
        cost = (lambda d: sheet._ecs_dish_cost(d, cache)) if sheet else (lambda d: 0.0)
        allowed = self._ecs_client_dishes(self.company_id)
        self.line_ids.unlink()
        vals = []
        for date, meal, n, dishes in self._ecs_slots():
            base = {'change_id': self.id, 'date': date, 'meal': meal, 'heads': n}
            served = []
            for line, dish in dishes:
                pick = picks.get((str(date), meal, line.id))
                if pick == 'remove':
                    vals.append(dict(base, kind='remove', course_id=line.course_id.id, dish_from_id=dish.id,
                                     cost_from=cost(dish), cost_to=0.0))
                    continue
                served.append(dish)
                new = allowed.filtered(lambda d: d.id == pick)[:1] if isinstance(pick, int) else False
                if new and new != dish:
                    vals.append(dict(base, kind='replace', course_id=line.course_id.id, dish_from_id=dish.id,
                                     dish_to_id=new.id, cost_from=cost(dish), cost_to=cost(new)))
                    served[-1] = new
            for dish_id in adds.get((str(date), meal), []):
                new = allowed.filtered(lambda d: d.id == dish_id)[:1]
                if new:
                    served.append(new)
                    vals.append(dict(base, kind='add', course_id=new.course_id.id, dish_to_id=new.id,
                                     cost_from=0.0, cost_to=cost(new)))
            wanted = heads.get((str(date), meal))
            if wanted is not None and wanted >= 0 and wanted != n:
                per_head = sum(cost(d) for d in served)
                vals.append(dict(base, kind='heads', heads_to=wanted, cost_from=per_head, cost_to=per_head))
        self.env['ecs.menu.change.line'].sudo().create(vals)
        self.write({'state': 'submitted', 'client_note': note, 'requested_by': who})
        self.price = max(self.cost_delta, 0.0)
        planner = (self._ecs_sheet().planner_id if self._ecs_sheet() else False) or self.company_id.ecs_ops_manager_id \
            or self.env.ref('base.user_admin')
        self.activity_ids.unlink()
        self.activity_schedule('mail.mail_activity_data_todo', user_id=planner.id,
                               summary=_('Client menu change: %s', self.name),
                               note=_('%(n)s change(s) requested by %(w)s. Food cost difference %(c)s.',
                                      n=len(vals), w=who or self.partner_id.name, c=round(self.cost_delta, 2)))
        self.message_post(body=_('%(w)s requested %(n)s change(s).', w=who or self.partner_id.name, n=len(vals)))
        return len(vals)

    def action_send_to_sales(self):
        for rec in self:
            if not rec.line_ids:
                raise UserError(_('The client has not requested any change yet.'))
            rec.state = 'sales'
            rec.activity_ids.action_feedback(feedback=_('Sent to Sales'))
            seller = rec.order_id.user_id or self.env.user
            rec.activity_schedule('mail.mail_activity_data_todo', user_id=seller.id,
                                  summary=_('Amend %s for a menu change', rec.order_id.name),
                                  note=_('Agree the price with the client (food cost difference %s), then Amend Order '
                                         'and Apply.', round(rec.cost_delta, 2)))
        return True

    def _ecs_change_product(self):
        product = self.env.ref('esglobal_ecs_delivery.product_ecs_menu_change', raise_if_not_found=False)
        return product

    def action_amend_order(self):
        """Sales: add the agreed price to the order (invoiced with the contract)."""
        for rec in self:
            if rec.sale_line_id:
                rec.sale_line_id.write({'price_unit': rec.price})
                continue
            if rec.price <= 0:
                rec.message_post(body=_('No extra charge: the changed dishes do not cost more.'))
                continue
            product = rec._ecs_change_product()
            if not product:
                raise UserError(_('The "Menu change" service product is missing.'))
            line = self.env['sale.order.line'].sudo().with_context(esg_skip_revision=True).create({
                'order_id': rec.order_id.id, 'product_id': product.id, 'product_uom_qty': 1,
                'price_unit': rec.price, 'name': '%s (%s)' % (rec.name, '; '.join(
                    l.summary for l in rec.line_ids[:4]))})
            rec.sale_line_id = line
            rec.order_id.message_post(body=_('Order amended for %(n)s: %(p)s.', n=rec.name, p=round(rec.price, 2)))
        return True

    def action_apply(self):
        """Apply the agreed changes to those dates (approved menu replacements)."""
        Rep = self.env['ecs.menu.replacement'].sudo()
        for rec in self:
            if rec.price > 0 and not rec.sale_line_id:
                raise UserError(_('Amend the order first (or set the price to 0 if the change is free).'))
            for line in rec.line_ids.filtered(lambda l: l.kind == 'replace'):
                Rep.create({'order_id': rec.order_id.id, 'date_from': line.date, 'date_to': line.date,
                            'meal': line.meal, 'dish_from_id': line.dish_from_id.id, 'dish_to_id': line.dish_to_id.id,
                            'reason': rec.name, 'client_informed': True, 'state': 'approved',
                            'approved_by': self.env.uid, 'menu_change_id': rec.id})
            rec.activity_ids.action_feedback(feedback=_('Applied'))
            manual = rec.line_ids.filtered(lambda l: l.kind != 'replace')
            if manual:
                planner = (rec._ecs_sheet().planner_id if rec._ecs_sheet() else False) or self.env.user
                rec.activity_schedule('mail.mail_activity_data_todo', user_id=planner.id,
                                      summary=_('Update the day plans for %s', rec.name),
                                      note='<br/>'.join(l.summary for l in manual))
            rec.state = 'done'
            rec.message_post(body=_('Applied: production, procurement and the kitchen follow the new dishes.'))
        return True

    def action_refuse(self):
        self.write({'state': 'refused'})
        self.activity_ids.unlink()
        return True


class EcsMenuChangeLine(models.Model):
    _name = 'ecs.menu.change.line'
    _description = 'Menu Change Line'
    _order = 'date, id'

    change_id = fields.Many2one('ecs.menu.change', required=True, ondelete='cascade', index=True)
    currency_id = fields.Many2one(related='change_id.currency_id')
    date = fields.Date(required=True)
    meal = fields.Selection(selection=ecs_meal_selection, required=True)
    kind = fields.Selection([('replace', 'Replace dish'), ('add', 'Add dish'), ('remove', 'Remove dish'),
                             ('heads', 'Change people')], default='replace', required=True, string='Change')
    course_id = fields.Many2one('esg.catering.course', string='Course')
    dish_from_id = fields.Many2one('esg.catering.dish', string='Current Dish')
    dish_to_id = fields.Many2one('esg.catering.dish', string='Requested Dish')
    heads = fields.Integer(string='People')
    heads_to = fields.Integer(string='New People')
    summary = fields.Char(compute='_compute_summary')
    cost_from = fields.Monetary(string='Cost / head (now)')
    cost_to = fields.Monetary(string='Cost / head (new)')
    cost_delta = fields.Monetary(compute='_compute_delta', store=True, string='Cost Difference')

    @api.depends('cost_from', 'cost_to', 'heads', 'heads_to', 'kind')
    def _compute_delta(self):
        for line in self:
            new_heads = line.heads_to if line.kind == 'heads' else line.heads
            line.cost_delta = line.cost_to * new_heads - line.cost_from * line.heads

    def _compute_summary(self):
        meals = dict(self._fields['meal']._description_selection(self.env))
        for line in self:
            when = '%s %s' % (line.date.strftime('%a %d %b') if line.date else '', meals.get(line.meal, line.meal or ''))
            what = {
                'replace': lambda: '%s → %s' % (line.dish_from_id.name, line.dish_to_id.name),
                'add': lambda: _('add %s', line.dish_to_id.name),
                'remove': lambda: _('remove %s', line.dish_from_id.name),
                'heads': lambda: _('%(a)s → %(b)s people', a=line.heads, b=line.heads_to),
            }[line.kind or 'replace']()
            line.summary = '%s: %s' % (when, what)


class EcsMenuReplacementChange(models.Model):
    _inherit = 'ecs.menu.replacement'

    menu_change_id = fields.Many2one('ecs.menu.change', string='Menu Change Request', index=True, ondelete='set null')


class EcsWeekPlanMenuChange(models.Model):
    _inherit = 'ecs.week.plan'

    menu_change_ids = fields.One2many('ecs.menu.change', 'week_plan_id', string='Menu Changes')
    day_count = fields.Integer(compute='_compute_day_count', string='Day Plans')
    menu_change_count = fields.Integer(compute='_compute_day_count', string='Menu Changes')

    def _compute_day_count(self):
        for plan in self:
            plan.day_count = len(plan.day_ids)
            plan.menu_change_count = len(plan.menu_change_ids)

    def action_view_days(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Day Plans · %s', self.name),
                'res_model': 'ecs.week.plan.day', 'view_mode': 'kanban,list,form', 'domain': [('week_plan_id', '=', self.id)],
                'views': [(self.env.ref('esglobal_ecs_delivery.view_ecs_week_plan_day_kanban').id, 'kanban'),
                          (self.env.ref('esglobal_ecs_delivery.view_ecs_week_plan_day_list_all').id, 'list'),
                          (self.env.ref('esglobal_ecs_delivery.view_ecs_week_plan_day_form').id, 'form')]}

    def action_view_menu_changes(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Menu Changes'), 'res_model': 'ecs.menu.change',
                'view_mode': 'list,form', 'domain': [('week_plan_id', '=', self.id)]}

    def action_menu_change(self):
        self.ensure_one()
        change = self.env['ecs.menu.change'].create({
            'order_id': self.order_id.id, 'week_plan_id': self.id, 'date_from': max(
                self.week_start, self.planning_id.service_date or self.week_start), 'date_to': self.week_end})
        return change.action_share() if change.client_link_allowed else change._ecs_open()


class EcsDayPlanMenuChange(models.Model):
    _inherit = 'ecs.week.plan.day'

    def action_menu_change(self):
        self.ensure_one()
        change = self.env['ecs.menu.change'].create({
            'order_id': self.order_id.id, 'week_plan_id': self.week_plan_id.id, 'day_plan_id': self.id,
            'date_from': self.date, 'date_to': self.date})
        return change.action_share() if change.client_link_allowed else change._ecs_open()
