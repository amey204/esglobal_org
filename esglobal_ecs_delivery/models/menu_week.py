"""Industrial contracts: plan each menu week once, then it recurs.

The menu rotation (Menu Cycle: 1 to 5 weeks) gives the contract its menu weeks. Each menu week is planned
once: its menu is complete and every dish has a recipe (so its cost per head is known). The planning card
shows "Week 1 planned · Week 2 to plan". When every menu week is planned the contract plan can be approved
and from then on the weeks run on their own: menu week 1 serves contract weeks 1, 3, 5 ..., week 2 serves
2, 4, 6 ... Nothing waits for a weekly confirmation; a coming week with something off (heads above the
maximum, leave, a holiday, a missing recipe) raises a task, and the planner can hold a week if needed.

To change a planned menu week, "Change this week" asks from which date. Weeks before that date keep the
version already planned (and bought for); the new version is served from that date. Menu lines carry
Served From / Served Until for this.

Delivery points can be limited to some menu weeks (a camp served only in weeks 2 and 4).
"""
from datetime import timedelta

from markupsafe import escape as e

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .common import local_today


def _monday(day):
    return day - timedelta(days=day.weekday())


class EcsMenuWeek(models.Model):
    _name = 'ecs.menu.week'
    _description = 'Contract Menu Week'
    _inherit = ['mail.thread']
    _order = 'planning_id, week_no'

    name = fields.Char(compute='_compute_name', store=True)
    planning_id = fields.Many2one('ecs.order.planning', required=True, ondelete='cascade', index=True)
    order_id = fields.Many2one(related='planning_id.order_id', store=True)
    company_id = fields.Many2one(related='planning_id.company_id', store=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    week_no = fields.Integer(string='Menu Week', required=True)
    state = fields.Selection([('todo', 'To Plan'), ('planned', 'Planned'), ('changing', 'Changing')],
                             default='todo', required=True, tracking=True)
    version = fields.Integer(default=1, readonly=True)
    effective_from = fields.Date(string='Change From', readonly=True,
                                 help='While changing: the new version is served from this date.')
    planned_by = fields.Many2one('res.users', readonly=True)
    planned_at = fields.Datetime(readonly=True)
    serves = fields.Char(compute='_compute_menu', string='Serves')
    menu_html = fields.Html(compute='_compute_menu', sanitize=False, string='Menu')
    gaps = fields.Integer(compute='_compute_menu', string='Empty Slots')
    no_recipe = fields.Char(compute='_compute_menu', string='Dishes without Recipe')
    cost_week = fields.Monetary(compute='_compute_menu', string='Food Cost per Head per Week')
    cost_day = fields.Monetary(compute='_compute_menu', string='Food Cost per Head per Day')
    next_date = fields.Date(compute='_compute_menu', string='Next Served')

    _week_unique = models.Constraint('UNIQUE(planning_id, week_no)', 'One record per menu week.')

    @api.depends('week_no', 'planning_id')
    def _compute_name(self):
        for week in self:
            week.name = '%s · %s' % (week.planning_id.order_id.name or '', _('Menu week %s', week.week_no))

    def _ecs_lines(self, current=True):
        self.ensure_one()
        lo, hi = (self.week_no - 1) * 7 + 1, self.week_no * 7
        lines = self.order_id.esg_cat_offered_line_ids.filtered(lambda l: l.dish_id and lo <= l.day <= hi)
        return lines.filtered(lambda l: not l.valid_to) if current else lines

    def _compute_menu(self):
        today = fields.Date.context_today(self)
        for week in self:
            sheet = week.planning_id
            order = week.order_id
            weeks = max(order.esg_cat_cycle_id.length or 1, 1) if order.esg_cat_cycle_id.mode == 'weeks' else 1
            if weeks == 1:
                week.serves = _('every week')
            elif week.week_no == 5 and weeks < 5:
                week.serves = _('the 5th week of a month (fifth Monday)')
            else:
                week.serves = _('week(s) %s of each month', ', '.join(
                    str(k) for k in range(week.week_no, 5, weeks)))
            html, gaps, total = sheet._ecs_menu_grid(weeks=[week.week_no]) if sheet else ('', 0, 0)
            week.menu_html = html
            week.gaps = gaps
            cache = {}
            lines = week._ecs_lines()
            cost = sum(sheet._ecs_dish_cost(l.dish_id, cache) for l in lines) if sheet else 0.0
            week.cost_week = cost
            week.cost_day = cost / 7.0
            missing = lines.dish_id.filtered(lambda d: not d.ecs_product_id or not self.env['mrp.bom']._bom_find(
                d.ecs_product_id, company_id=week.company_id.id).get(d.ecs_product_id))
            week.no_recipe = ', '.join(missing.mapped('name')) or False
            start = sheet.service_date
            nxt = False
            if start and order:
                day = _monday(max(today, start))
                for _i in range(40):
                    if order._ecs_cycle_week(day) == week.week_no:
                        nxt = max(day, start)
                        break
                    day += timedelta(days=7)
            week.next_date = nxt

    # ------------------------------------------------------------------ actions
    def action_planned(self):
        for week in self:
            if week.gaps:
                raise UserError(_('%(w)s: %(n)s meal slot(s) have no menu. Complete the menu first.',
                                  w=week.name, n=week.gaps))
            if week.no_recipe:
                raise UserError(_('%(w)s: no recipe for %(d)s. Add the recipes so the week can be cooked and bought '
                                  'for.', w=week.name, d=week.no_recipe))
            changing = week.state == 'changing'
            week.write({'state': 'planned', 'planned_by': self.env.uid, 'planned_at': fields.Datetime.now(),
                        'version': week.version + 1 if changing else week.version, 'effective_from': False})
            week.message_post(body=_('Planned (version %(v)s)%(f)s. Cost %(c)s per head per day.', v=week.version,
                                     f=_(', served from %s', week.next_date) if changing else '',
                                     c='{:,.2f}'.format(week.cost_day)))
            week.planning_id.message_post(body=_('%s planned.', week.name))
            if week.planning_id.handed_over_on:
                self.env['ecs.procurement.forecast.line'].sudo()._ecs_refresh(week.company_id)
        return True

    def action_change(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'ecs.menu.week.change', 'view_mode': 'form',
                'target': 'new', 'name': _('Change %s', self.name),
                'context': {'default_week_id': self.id, 'default_effective_from': self._ecs_default_change_date()}}

    def _ecs_default_change_date(self):
        """First day this menu week is served that procurement has not bought for yet."""
        self.ensure_one()
        sheet = self.planning_id
        order = self.order_id
        today = local_today(sheet.company_id)
        earliest = max(today + timedelta(days=sheet._ecs_lead() + 1), sheet.service_date or today)
        day = _monday(earliest)
        for _i in range(40):
            if order._ecs_cycle_week(day) == self.week_no and day >= earliest:
                return day
            day += timedelta(days=7)
        return earliest

    def action_edit_menu(self):
        self.ensure_one()
        lo, hi = (self.week_no - 1) * 7 + 1, self.week_no * 7
        action = self.order_id.action_esg_weekly_menu()
        action['name'] = _('%s — menu', self.name)
        action['domain'] = [('order_id', '=', self.order_id.id), ('day', '>=', lo), ('day', '<=', hi),
                            ('valid_to', '=', False)]
        action['context'] = dict(action.get('context') or {}, create=True, edit=True,
                                 default_order_id=self.order_id.id, default_day=lo,
                                 default_valid_from=self.effective_from or False)
        return action


class EcsMenuWeekChange(models.TransientModel):
    _name = 'ecs.menu.week.change'
    _description = 'Change a Planned Menu Week'

    week_id = fields.Many2one('ecs.menu.week', required=True)
    effective_from = fields.Date(string='Serve the new version from', required=True)
    reason = fields.Char(string='Why', required=True)

    def action_confirm(self):
        self.ensure_one()
        week = self.week_id
        sheet = week.planning_id
        start = sheet.service_date
        date = self.effective_from
        if date < local_today(sheet.company_id):
            raise UserError(_('Pick today or a later date.'))
        lines = week._ecs_lines()
        if start and date > start:
            # Earlier weeks keep what was planned (and bought); the copy is the version to edit.
            for line in lines:
                line.write({'valid_to': date - timedelta(days=1)})
                line.copy({'order_id': line.order_id.id, 'day': line.day, 'valid_from': date, 'sampled': False})
        week.write({'state': 'changing', 'effective_from': date})
        week.message_post(body=_('Change started, from %(d)s: %(r)s', d=date, r=self.reason))
        sheet.message_post(body=_('%(w)s is being changed from %(d)s (%(r)s). Weeks before keep the planned menu.',
                                  w=week.name, d=date, r=self.reason))
        return week.action_edit_menu()


class EcsOrderPlanningMenuWeeks(models.Model):
    _inherit = 'ecs.order.planning'

    menu_week_ids = fields.One2many('ecs.menu.week', 'planning_id', string='Menu Weeks')
    menu_weeks_status = fields.Char(compute='_compute_menu_weeks_status', string='Menu Weeks Status')

    @api.depends('menu_week_ids.state', 'kind')
    def _compute_menu_weeks_status(self):
        labels = {'todo': _('to plan'), 'planned': _('planned'), 'changing': _('changing')}
        for sheet in self:
            if sheet.kind == 'event' or not sheet.menu_week_ids:
                sheet.menu_weeks_status = False
                continue
            sheet.menu_weeks_status = ' · '.join(
                '%s %s %s' % (_('Week %s', w.week_no), '✓' if w.state == 'planned' else '•', labels[w.state])
                for w in sheet.menu_week_ids.sorted('week_no'))

    def _ecs_rotation(self):
        self.ensure_one()
        cycle = self.order_id.esg_cat_cycle_id
        return max(cycle.length or 1, 1) if cycle.mode == 'weeks' else 1

    def _ecs_sync_menu_weeks(self):
        """Menu weeks 1..rotation, plus week 5 when the contract has a fifth week in a month (its menu starts as
        a copy of week 1 and must be planned like the others)."""
        Week = self.env['ecs.menu.week'].sudo()
        for sheet in self.filtered(lambda s: s.kind == 'industrial'):
            n = sheet._ecs_rotation()
            wanted = list(range(1, n + 1))
            order = sheet.order_id
            if n < 5 and order._ecs_has_fifth_week():
                wanted.append(5)
                current = order.esg_cat_offered_line_ids.filtered(lambda l: not l.valid_to)
                if not current.filtered(lambda l: 29 <= l.day <= 35):
                    for line in current.filtered(lambda l: 1 <= l.day <= 7):
                        line.copy({'order_id': order.id, 'day': line.day + 28, 'sampled': False})
                    sheet.message_post(body=_('The contract has a fifth week in some months: menu week 5 added as a '
                                              'copy of week 1. Adjust it if needed and mark it planned.'))
            have = {w.week_no: w for w in sheet.menu_week_ids}
            # Points served every week keep being served every week when a menu week is added.
            every = sheet.baseline_ids.filtered(lambda b: not b.menu_week_ids or
                                                set(b.menu_week_ids.mapped('week_no')) >= set(have))
            for no in wanted:
                if no not in have:
                    Week.create({'planning_id': sheet.id, 'week_no': no})
            sheet.menu_week_ids.filtered(lambda w: w.week_no not in wanted).unlink()
            sheet._ecs_fill_points(every)

    def _ecs_fill_points(self, every=None):
        """Delivery points show what they serve: every menu week unless limited, and an address (the sold
        site's, else the kitchen's, else the client's delivery address)."""
        for sheet in self.filtered(lambda s: s.kind == 'industrial'):
            weeks = sheet.menu_week_ids
            todo = sheet.baseline_ids.with_context(active_test=False)
            for b in (every if every is not None else todo.filtered(lambda b: not b.menu_week_ids)):
                if weeks and b.menu_week_ids != weeks:
                    b.menu_week_ids = [fields.Command.set(weeks.ids)]
            sites = sheet.order_id.esg_cat_site_ids
            shipping = sheet.order_id.partner_shipping_id
            for b in todo.filtered(lambda b: not b.address):
                site = sites.filtered(lambda s: s.name and (s.name == b.site_name or b.site_name.startswith(s.name)
                                                            or s.name.startswith(b.site_name)))[:1]
                address = (site.address if site else False) or (b.kitchen_id.address if b.kitchen_id else False) \
                    or ', '.join(filter(None, [shipping.street, shipping.street2, shipping.city,
                                               shipping.country_id.name])) or False
                if address:
                    b.address = address

    @api.model
    def _ecs_fill_all_points(self):
        self.sudo().search([('kind', '=', 'industrial'), ('state', '!=', 'cancel')])._ecs_fill_points()
        return True

    def write(self, vals):
        result = super().write(vals)
        if 'cycle_id' in vals:
            self._ecs_sync_menu_weeks()
        return result

    def action_start(self):
        result = super().action_start()
        self._ecs_sync_menu_weeks()
        self._ecs_auto_recipes()
        return result

    def _ecs_auto_recipes(self):
        """The recipe sheet (BOM) is filled from the menu's recipes as soon as planning starts."""
        for sheet in self.filtered(lambda s: s.state in ('new', 'planning') and not s.recipe_line_ids):
            try:
                with self.env.cr.savepoint():
                    sheet.action_load_recipes()
            except Exception as error:  # noqa: BLE001 - a missing recipe must not stop planning
                sheet.message_post(body=_('Recipe sheet not loaded: %s', error))

    def action_hand_over(self):
        self._ecs_auto_recipes()
        return super().action_hand_over()

    @api.model
    def _ecs_auto_recipes_all(self):
        self.sudo().search([('state', 'in', ('new', 'planning'))])._ecs_auto_recipes()
        return True

    def action_add_menu_week(self):
        result = super().action_add_menu_week()
        self._ecs_sync_menu_weeks()
        return result

    def action_sync_menu_weeks(self):
        self._ecs_sync_menu_weeks()
        return True

    def action_hand_over(self):
        self._ecs_sync_menu_weeks()
        return super().action_hand_over()

    @api.depends('kitchen_ids', 'prep_lead_days', 'procurement_lead_days', 'team_line_ids', 'service_date',
                 'team_line_ids.employee_ids', 'team_line_ids.qty', 'equipment_line_ids.short', 'hire_ids.vendor_id',
                 'service_end', 'menu_type', 'min_headcount', 'baseline_ids.kitchen_id', 'baseline_ids.qty',
                 'order_id.esg_cat_offered_line_ids', 'menu_week_ids.state')
    def _compute_missing(self):
        super()._compute_missing()
        for sheet in self.filtered(lambda s: s.kind == 'industrial' and s.menu_week_ids):
            todo = sheet.menu_week_ids.filtered(lambda w: w.state != 'planned')
            if todo:
                text = _('plan %s', ', '.join(_('menu week %s', w.week_no) for w in todo.sorted('week_no')))
                sheet.missing = ', '.join(filter(None, [sheet.missing, text]))

    @api.model
    def _cron_ecs_week_plans(self):
        self.search([('kind', '=', 'industrial'), ('state', 'in', ('new', 'planning', 'handed_over'))]) \
            ._ecs_sync_menu_weeks()
        return super()._cron_ecs_week_plans()


class EcsMandateMenuWeek(models.Model):
    _inherit = 'ecs.mandate'

    def _ecs_released(self):
        """Contracts run on their own once approved, for every menu week that is planned (a week being
        changed keeps running on its planned version until the change date). A held week waits."""
        self.ensure_one()
        order = self.order_id
        if order.esg_cat_mode != 'industrial':
            return super()._ecs_released()
        if order.ecs_lead_missing:
            return False
        sheet = order.ecs_planning_id
        if not sheet.handed_over_on:
            return False
        if self.week_plan_id and self.week_plan_id.state == 'draft':
            return False
        week = sheet.menu_week_ids.filtered(lambda w: w.week_no == order._ecs_cycle_week(self.date))[:1]
        if not week:
            return True
        if week.state == 'planned':
            return True
        return week.state == 'changing' and week.effective_from and self.date < week.effective_from


class EcsWeekPlanRecurring(models.Model):
    _inherit = 'ecs.week.plan'

    state = fields.Selection([('draft', 'Held'), ('confirmed', 'Running'), ('done', 'Done'),
                              ('cancel', 'Cancelled')], default='confirmed', required=True, tracking=True, index=True)

    def _ecs_notify_planner(self):
        """No confirmation needed: only a week with something off asks the planner to look."""
        for plan in self:
            if not plan.exception_count:
                continue
            user = plan.planning_id.planner_id or plan.company_id.ecs_ops_manager_id or self.env.user
            plan.activity_schedule('mail.mail_activity_data_todo', date_deadline=plan.due_date, user_id=user.id,
                                   summary=_('Check %s', plan.name),
                                   note=_('%s exception(s) this week. It runs as planned unless you hold it.',
                                          plan.exception_count))

    def action_confirm(self):
        for plan in self.filtered(lambda p: p.state == 'draft'):
            plan.write({'state': 'confirmed', 'confirmed_by': self.env.uid, 'confirmed_at': fields.Datetime.now()})
            plan.message_post(body=_('Week released again.'))
            self.env['ecs.procurement.forecast.line'].sudo()._ecs_refresh(plan.company_id)
        return True

    def action_reset(self):
        for plan in self.filtered(lambda p: p.state == 'confirmed'):
            if plan.mandate_ids.filtered(lambda m: m.state in ('planned', 'delivered', 'signed')):
                raise UserError(_('Production has started on this week; change the lines in production instead.'))
            plan.write({'state': 'draft'})
            plan.message_post(body=_('Week held: procurement and production wait until it is released.'))
            self.env['ecs.procurement.forecast.line'].sudo()._ecs_refresh(plan.company_id)
        return True


class EcsBaselineMenuWeeks(models.Model):
    _inherit = 'ecs.delivery.baseline'

    menu_week_ids = fields.Many2many('ecs.menu.week', string='Menu Weeks',
                                     domain="[('order_id', '=', order_id)]",
                                     help='Serve this point and meal only in these menu weeks (empty = every week).')

    _SYNC_FIELDS = {'qty', 'window', 'kitchen_id', 'active', 'site_name', 'mon', 'tue', 'wed', 'thu', 'fri',
                    'sat', 'sun', 'menu_week_ids'}

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        sheets = records.order_id.ecs_planning_id
        if sheets and not self.env.context.get('ecs_no_fill'):
            sheets.with_context(ecs_no_fill=True)._ecs_fill_points(
                records.filtered(lambda b: not b.menu_week_ids))
        return records

    def _runs_on(self, day):
        if not super()._runs_on(day):
            return False
        if self.menu_week_ids and not self.event_date:
            return self.order_id._ecs_cycle_week(day) in self.menu_week_ids.mapped('week_no')
        return True
