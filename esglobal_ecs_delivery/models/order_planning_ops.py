"""Order Planning, complete: team availability, logistics, hired resources and the event recipe sheet.

* Team: each assigned person is checked against other planning sheets on the same dates (double booking)
  and, with Time Off installed, against leave. A clash on a Planned sheet sends it back to In Planning with
  the reason and tells the planner; production and procurement keep running on the last plan meanwhile.
* Equipment: what goes out (chafing dishes, hot boxes, urns, linen...), from which kitchen, when it leaves
  and comes back, the tagged vessels assigned, and what has to be hired. Availability is checked against the
  kitchen's vessels and other sheets on the same dates.
* Transport: each vehicle run (food, equipment, staff, collection) with vehicle, driver and times; trips are
  created in Transport from here, where vehicle clashes are already checked.
* Hired resources: third-party waiters, vehicles or equipment; one purchase request per vendor.
* Recipe sheet (events): the full ingredient list per dish from the recipes, which planning can change for
  this event (quantity, swap, add, remove). Procurement buys from this sheet and the manufacturing orders
  are adjusted to it.
"""
from collections import defaultdict
from datetime import date, datetime, time, timedelta

from markupsafe import escape as e

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .vessel import VESSEL_TYPES

ACTIVE_SHEETS = ('new', 'planning', 'handed_over')


class EcsOrderPlanningOps(models.Model):
    _inherit = 'ecs.order.planning'

    replan_reason = fields.Text(string='Re-plan Needed', readonly=True, copy=False, tracking=True,
                                help='Why the sheet came back to In Planning after hand-over.')
    team_alerts = fields.Html(compute='_compute_team_alerts', sanitize=False, string='Team Alerts')
    equipment_line_ids = fields.One2many('ecs.order.planning.equipment', 'planning_id', string='Equipment Plan')
    transport_line_ids = fields.One2many('ecs.order.planning.transport', 'planning_id', string='Transport Plan')
    hire_ids = fields.One2many('ecs.hire', 'planning_id', string='Hired Resources')
    recipe_line_ids = fields.One2many('ecs.order.planning.recipe', 'planning_id', string='Recipe Sheet')
    recipe_changes = fields.Integer(compute='_compute_recipe_changes', string='Recipe Changes')
    hire_amount = fields.Monetary(compute='_compute_hire_amount', string='Hire Cost')

    # ------------------------------------------------------------------ dates
    def _ecs_window(self):
        """Datetime window the sheet occupies people and equipment (whole service days)."""
        self.ensure_one()
        start = self.service_date
        end = self.service_end or self.service_date
        if not start:
            return False, False
        return datetime.combine(start, time.min), datetime.combine(end, time.max)

    def _ecs_end(self):
        """Last service day; a contract without an end date runs on."""
        self.ensure_one()
        if self.service_end:
            return self.service_end
        return self.service_date if self.kind == 'event' else date.max

    # ------------------------------------------------------------------ team
    def _ecs_team_conflicts(self, date_from=None, date_to=None):
        """{employee: [reason, ...]} for people on this sheet, over its service dates or the dates given."""
        self.ensure_one()
        result = defaultdict(list)
        employees = self.team_line_ids.employee_ids
        start = date_from or self.service_date
        if not employees or not start:
            return result
        end = date_to or self._ecs_end()
        others = self.search([('id', '!=', self.id), ('state', 'in', ACTIVE_SHEETS),
                              ('company_id', '=', self.company_id.id),
                              ('team_line_ids.employee_ids', 'in', employees.ids),
                              ('service_date', '<=', end)])
        for other in others.filtered(lambda o: o._ecs_end() >= start):
            for emp in other.team_line_ids.employee_ids & employees:
                result[emp].append(_('also on %(o)s (%(d)s)', o=other.order_id.name,
                                     d=other.service_date.strftime('%d %b')))
        return result

    @api.depends('team_line_ids.employee_ids', 'service_date', 'service_end')
    def _compute_team_alerts(self):
        for sheet in self:
            conflicts = sheet._ecs_team_conflicts() if sheet.id else {}
            sheet.team_alerts = ''.join(
                '<div class="text-danger"><i class="fa fa-exclamation-circle"/> <b>%s</b>: %s</div>' % (
                    e(emp.name), e('; '.join(reasons))) for emp, reasons in conflicts.items()) or False

    def _ecs_replan(self, reason):
        """A Planned sheet that is no longer right goes back to In Planning and the planner is told."""
        for sheet in self:
            if sheet.state == 'handed_over':
                sheet.write({'state': 'planning', 'replan_reason': reason})
                sheet.message_post(body=_('Back to In Planning: %s', reason), subtype_xmlid='mail.mt_comment')
            elif sheet.state in ('new', 'planning'):
                sheet.replan_reason = reason
            else:
                continue
            summary = _('Re-plan %s', sheet.order_id.name)
            if not sheet.activity_ids.filtered(lambda a: a.summary == summary):
                sheet.activity_schedule('mail.mail_activity_data_todo', user_id=(sheet.planner_id or self.env.user).id,
                                        summary=summary, note=reason)

    @api.depends('kitchen_ids', 'prep_lead_days', 'procurement_lead_days', 'team_line_ids', 'service_date',
                 'team_line_ids.employee_ids', 'team_line_ids.qty', 'equipment_line_ids.short', 'hire_ids.vendor_id')
    def _compute_missing(self):
        super()._compute_missing()
        for sheet in self:
            extra = []
            gap = sum(sheet.team_line_ids.mapped('gap'))
            if gap:
                extra.append(_('%s people to assign', gap))
            if sheet.team_alerts:
                extra.append(_('team clashes'))
            if sheet.equipment_line_ids.filtered('short'):
                extra.append(_('equipment short'))
            if sheet.hire_ids.filtered(lambda h: h.state != 'cancelled' and not h.vendor_id):
                extra.append(_('vendor for hired resources'))
            if extra:
                sheet.missing = ', '.join(filter(None, [sheet.missing] + extra))

    def action_hand_over(self):
        result = super().action_hand_over()
        self.write({'replan_reason': False})
        return result

    def write(self, vals):
        result = super().write(vals)
        if 'team_line_ids' in vals and not self.env.context.get('ecs_no_replan'):
            for sheet in self.filtered(lambda s: s.state == 'handed_over'):
                conflicts = sheet._ecs_team_conflicts()
                if conflicts:
                    sheet._ecs_replan(_('Team clash: %s', '; '.join(
                        '%s %s' % (emp.name, ', '.join(r)) for emp, r in conflicts.items())))
        return result

    # ------------------------------------------------------------------ hire / transport
    @api.depends('hire_ids.amount', 'hire_ids.state')
    def _compute_hire_amount(self):
        for sheet in self:
            sheet.hire_amount = sum(sheet.hire_ids.filtered(lambda h: h.state != 'cancelled').mapped('amount'))

    def action_hire_purchase(self):
        self.ensure_one()
        hires = self.hire_ids.filtered(lambda h: h.state == 'planned' and not h.purchase_id)
        if not hires:
            raise UserError(_('Nothing to request: every hired resource already has a purchase.'))
        if hires.filtered(lambda h: not h.vendor_id):
            raise UserError(_('Choose who it is hired from: %s',
                              ', '.join(hires.filtered(lambda h: not h.vendor_id).mapped('name'))))
        products = {
            'manpower': self.env.ref('esglobal_ecs_delivery.product_ecs_hire_manpower'),
            'vehicle': self.env.ref('esglobal_ecs_delivery.product_ecs_hire_vehicle'),
            'equipment': self.env.ref('esglobal_ecs_delivery.product_ecs_hire_equipment'),
        }
        orders = self.env['purchase.order']
        for vendor, group in hires.grouped('vendor_id').items():
            order = self.env['purchase.order'].create({
                'partner_id': vendor.id, 'company_id': self.company_id.id,
                'origin': '%s / %s' % (self.order_id.name, _('hire')),
                'order_line': [(0, 0, {
                    'product_id': products[h.hire_type].product_variant_id.id,
                    'name': '%s (%s, %s)' % (h.name, h.qty, dict(h._fields['unit']._description_selection(self.env))[h.unit]),
                    'product_qty': h.qty, 'price_unit': h.rate,
                    'date_planned': fields.Datetime.to_datetime(h.date_from),
                }) for h in group],
            })
            group.write({'purchase_id': order.id})
            orders |= order
        self.message_post(body=_('Purchase request(s) raised for hired resources: %s', ', '.join(orders.mapped('name'))))
        return {'type': 'ir.actions.act_window', 'res_model': 'purchase.order', 'name': _('Hire Purchases'),
                'view_mode': 'list,form', 'domain': [('id', 'in', orders.ids)]}

    def action_create_trips(self):
        self.ensure_one()
        runs = self.transport_line_ids.filtered(lambda t: not t.trip_id)
        if not runs:
            raise UserError(_('Every run already has a trip.'))
        missing = runs.filtered(lambda t: not t.vehicle_id or not t.depart_at)
        if missing:
            raise UserError(_('Set the vehicle and departure time for: %s',
                              ', '.join(missing.mapped(lambda t: t.display_name))))
        Trip = self.env['ecs.trip']
        for run in runs:
            trip = Trip.create({
                'company_id': self.company_id.id, 'date': fields.Datetime.context_timestamp(run, run.depart_at).date(),
                'trip_type': 'vessel_return' if run.purpose == 'collect' else 'other' if run.purpose == 'staff'
                else 'food_delivery',
                'meal': '%s · %s' % (self.order_id.name, dict(run._fields['purpose']._description_selection(self.env))[run.purpose]),
                'vehicle_id': run.vehicle_id.id, 'driver_id': run.driver_id.id or False,
                'start_name': run.from_name or (self.kitchen_ids[:1].display_name or ''),
                'start_at': run.depart_at, 'end_at': run.back_at or False,
                'notes': run.load_note or False,
                'stop_ids': [(0, 0, {'name': run.to_name or self.location or self.partner_id.name,
                                     'partner_id': self.partner_id.id,
                                     'kind': 'return' if run.purpose == 'collect' else 'drop',
                                     'eta': run.arrive_at or False, 'qty_note': run.load_note or False})],
            })
            run.trip_id = trip
        self.message_post(body=_('%s trip(s) created in Transport.', len(runs)))
        return {'type': 'ir.actions.act_window', 'res_model': 'ecs.trip', 'name': _('Trips'), 'view_mode': 'list,form',
                'domain': [('id', 'in', self.transport_line_ids.trip_id.ids)]}

    # ------------------------------------------------------------------ recipe sheet
    @api.depends('recipe_line_ids.change')
    def _compute_recipe_changes(self):
        for sheet in self:
            sheet.recipe_changes = len(sheet.recipe_line_ids.filtered(lambda l: l.change != 'std'))

    def _ecs_standard_recipe(self):
        """{(dish product, ingredient): qty} for this order's daily lines, from the recipes."""
        self.ensure_one()
        Plan = self.env['ecs.production.plan']
        result = defaultdict(float)
        factor = 1 + (self.company_id.ecs_variance_pct or 0.0) / 100.0
        mandates = self.env['ecs.mandate'].sudo().search([
            ('order_id', '=', self.order_id.id), ('qty', '>', 0),
            ('state', 'in', ('forecast', 'confirmed', 'planned', 'delivered', 'signed'))])
        bom_cache = {}
        missing = set()
        for mandate in mandates:
            for dish, portions_factor in Plan._ecs_dishes_for(self.order_id, mandate):
                product = dish.ecs_product_id
                if not product:
                    continue
                if product not in bom_cache:
                    bom_cache[product] = self.env['mrp.bom']._bom_find(
                        product, company_id=self.company_id.id, bom_type='normal').get(product)
                bom = bom_cache[product]
                if not bom:
                    missing.add(dish.name)
                    continue
                portions = mandate.qty * factor * portions_factor
                batches = product.uom_id._compute_quantity(portions, bom.product_uom_id) / bom.product_qty
                _boms, exploded = bom._ecs_explode_deep(product, batches)
                for bom_line, data in exploded:
                    raw = bom_line.product_id
                    if raw.type != 'consu':
                        continue
                    net = bom_line.product_uom_id._compute_quantity(data['qty'], raw.uom_id)
                    result[(product, raw)] += net * 100.0 / (raw.product_tmpl_id.ecs_yield_pct or 100.0)
        return result, missing

    def action_load_recipes(self):
        """Fill (or refresh) the recipe sheet from the recipes; planning's changes are kept."""
        for sheet in self:
            if sheet.state not in ('new', 'planning'):
                raise UserError(_('Reopen planning to reload the recipe sheet.'))
            standard, missing = sheet._ecs_standard_recipe()
            existing = {(l.dish_product_id, l.product_id): l for l in sheet.recipe_line_ids}
            vals = []
            for (dish, raw), qty in standard.items():
                line = existing.get((dish, raw))
                if line:
                    line.std_qty = qty
                    if line.change == 'std':
                        line.qty = qty
                else:
                    vals.append({'planning_id': sheet.id, 'dish_product_id': dish.id, 'product_id': raw.id,
                                 'std_qty': qty, 'qty': qty})
            for (dish, raw), line in existing.items():
                if (dish, raw) not in standard and line.std_qty:
                    line.std_qty = 0.0
                    if line.change == 'std':
                        line.unlink()
            self.env['ecs.order.planning.recipe'].create(vals)
            if missing:
                sheet.message_post(body=_('No recipe for: %s. Their ingredients are not on the recipe sheet.',
                                          ', '.join(sorted(missing))))
        return True

    def _ecs_recipe_needs(self):
        """{(ingredient): qty} for the whole order from the recipe sheet (removed lines count as 0)."""
        self.ensure_one()
        needs = defaultdict(float)
        for line in self.recipe_line_ids.filtered(lambda l: l.change != 'removed'):
            needs[line.product_id] += line.qty
        return needs


class EcsOrderPlanningEquipment(models.Model):
    _name = 'ecs.order.planning.equipment'
    _description = 'Order Planning Equipment'
    _order = 'sequence, id'

    planning_id = fields.Many2one('ecs.order.planning', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='planning_id.company_id', store=True)
    sequence = fields.Integer(default=10)
    vessel_type = fields.Selection(VESSEL_TYPES, string='Type', default='chafing')
    name = fields.Char(string='Item', required=True, help='e.g. Chafing dish full size, Hot box, Beverage urn 20 L')
    qty = fields.Integer(string='Qty', default=1)
    source = fields.Selection([('own', 'Own stock'), ('hire', 'Hire')], default='own', required=True)
    kitchen_id = fields.Many2one('ecs.kitchen', string='From Kitchen')
    out_at = fields.Datetime(string='Leaves')
    back_at = fields.Datetime(string='Back')
    vessel_ids = fields.Many2many('ecs.vessel', string='Tagged Items',
                                  domain="[('company_id', '=', company_id), ('location', '=', 'kitchen')]")
    available = fields.Integer(compute='_compute_available', string='Free')
    short = fields.Integer(compute='_compute_available', string='Short')
    hire_id = fields.Many2one('ecs.hire', string='Hire', readonly=True)
    state = fields.Selection([('planned', 'Planned'), ('out', 'Sent out'), ('back', 'Returned')],
                             default='planned', required=True)
    note = fields.Char()

    @api.depends('vessel_type', 'kitchen_id', 'qty', 'source', 'out_at', 'back_at', 'planning_id.service_date')
    def _compute_available(self):
        Vessel = self.env['ecs.vessel']
        for line in self:
            if line.source != 'own' or not line.vessel_type:
                line.available = 0
                line.short = 0
                continue
            domain = [('company_id', '=', line.company_id.id), ('vessel_type', '=', line.vessel_type),
                      ('location', 'not in', ('scrapped', 'repair', 'review'))]
            if line.kitchen_id:
                domain.append(('kitchen_id', '=', line.kitchen_id.id))
            owned = Vessel.search_count(domain)
            sheet = line.planning_id
            day = sheet.service_date
            booked = 0
            if day and line.id:
                others = self.search([('id', '!=', line.id), ('vessel_type', '=', line.vessel_type),
                                      ('source', '=', 'own'), ('state', '!=', 'back'),
                                      ('company_id', '=', line.company_id.id),
                                      ('planning_id.state', 'in', ACTIVE_SHEETS)])
                booked = sum(o.qty for o in others
                             if o.planning_id.service_date and o.planning_id.service_date <= sheet._ecs_end()
                             and o.planning_id._ecs_end() >= day
                             and (not line.kitchen_id or o.kitchen_id == line.kitchen_id))
            line.available = max(owned - booked, 0)
            line.short = max(line.qty - line.available, 0)

    @api.onchange('vessel_type', 'source')
    def _onchange_default_kitchen(self):
        for line in self.filtered(lambda l: not l.kitchen_id):
            line.kitchen_id = line.planning_id.kitchen_ids[:1]

    def action_hire_shortfall(self):
        for line in self.filtered(lambda l: (l.short or l.source == 'hire') and not l.hire_id):
            sheet = line.planning_id
            qty = line.qty if line.source == 'hire' else line.short
            line.hire_id = self.env['ecs.hire'].create({
                'name': '%s × %s' % (qty, line.name), 'hire_type': 'equipment', 'company_id': sheet.company_id.id,
                'order_id': sheet.order_id.id, 'planning_id': sheet.id, 'qty': qty, 'unit': 'day',
                'date_from': sheet.service_date or fields.Date.context_today(self),
                'date_to': sheet.service_end or sheet.service_date,
            })
        return True


class EcsOrderPlanningTransport(models.Model):
    _name = 'ecs.order.planning.transport'
    _description = 'Order Planning Transport Run'
    _order = 'depart_at, id'

    planning_id = fields.Many2one('ecs.order.planning', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='planning_id.company_id', store=True)
    purpose = fields.Selection([('food', 'Food'), ('equipment', 'Equipment / set-up'), ('staff', 'Staff'),
                                ('collect', 'Collect equipment')], default='food', required=True)
    vehicle_id = fields.Many2one('fleet.vehicle', string='Vehicle')
    hired = fields.Boolean(related='vehicle_id.ecs_third_party', string='Hired')
    driver_id = fields.Many2one('hr.employee', string='Driver')
    from_name = fields.Char(string='From')
    to_name = fields.Char(string='To')
    depart_at = fields.Datetime(string='Departs')
    arrive_at = fields.Datetime(string='Arrives')
    back_at = fields.Datetime(string='Back')
    load_note = fields.Char(string='Load', help='e.g. 20 hot boxes, 40 chafing dishes, 12 waiters')
    trip_id = fields.Many2one('ecs.trip', string='Trip', readonly=True)
    trip_state = fields.Selection(related='trip_id.state', string='Trip Status')

    @api.depends('purpose', 'vehicle_id')
    def _compute_display_name(self):
        for run in self:
            run.display_name = '%s · %s' % (dict(self._fields['purpose']._description_selection(self.env)).get(
                run.purpose, ''), run.vehicle_id.display_name or _('no vehicle'))

    @api.onchange('purpose')
    def _onchange_purpose(self):
        sheet = self.planning_id
        kitchen = sheet.kitchen_ids[:1].display_name or ''
        if self.purpose == 'collect':
            self.from_name, self.to_name = sheet.location or '', kitchen
        else:
            self.from_name, self.to_name = kitchen, sheet.location or ''


class EcsOrderPlanningRecipe(models.Model):
    _name = 'ecs.order.planning.recipe'
    _description = 'Order Planning Recipe Line'
    _order = 'dish_product_id, id'

    planning_id = fields.Many2one('ecs.order.planning', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='planning_id.company_id', store=True)
    dish_product_id = fields.Many2one('product.product', string='Dish', required=True)
    product_id = fields.Many2one('product.product', string='Ingredient', required=True)
    uom_id = fields.Many2one(related='product_id.uom_id', string='Unit')
    std_qty = fields.Float(string='Recipe Qty', digits='Product Unit', readonly=True,
                           help='What the standard recipe needs: for the whole event, or per head for a contract.')
    basis = fields.Char(compute='_compute_basis', string='Per')
    qty = fields.Float(string='Planned Qty', digits='Product Unit')
    removed = fields.Boolean(string='Remove')
    change = fields.Selection([('std', 'As recipe'), ('changed', 'Changed'), ('added', 'Added'),
                               ('removed', 'Removed')], compute='_compute_change', store=True)
    note = fields.Char()

    @api.depends('planning_id.kind')
    def _compute_basis(self):
        for line in self:
            line.basis = _('head') if line.planning_id.kind != 'event' else _('event')

    @api.depends('std_qty', 'qty', 'removed')
    def _compute_change(self):
        for line in self:
            if line.removed:
                line.change = 'removed'
            elif not line.std_qty:
                line.change = 'added'
            elif abs(line.qty - line.std_qty) > 1e-6:
                line.change = 'changed'
            else:
                line.change = 'std'

    def write(self, vals):
        locked = self.filtered(lambda l: l.planning_id.state not in ('new', 'planning'))
        if locked and not self.env.context.get('ecs_recipe_system') and set(vals) - {'std_qty'}:
            raise UserError(_('Reopen planning to change the recipe sheet of %s.',
                              ', '.join(locked.planning_id.mapped('order_id.name'))))
        return super().write(vals)


class EcsHirePlanning(models.Model):
    _inherit = 'ecs.hire'

    planning_id = fields.Many2one('ecs.order.planning', string='Planning Sheet', index=True, ondelete='set null')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('planning_id') and not vals.get('order_id'):
                vals['order_id'] = self.env['ecs.order.planning'].browse(vals['planning_id']).order_id.id
        return super().create(vals_list)


class SaleOrderLeadReplan(models.Model):
    _inherit = 'sale.order'

    def _compute_ecs_lead(self):
        """A sheet back in planning for a re-plan (after hand-over) keeps production and procurement running."""
        super()._compute_ecs_lead()
        for order in self:
            sheet = order.ecs_planning_id
            if sheet and sheet.state == 'planning' and sheet.handed_over_on:
                order.ecs_prep_lead_days = sheet.prep_lead_days + sheet.procurement_lead_days
                order.ecs_lead_missing = False


class EcsForecastRecipeSheet(models.Model):
    _inherit = 'ecs.procurement.forecast.line'

    @api.model
    def _ecs_explode(self, company, mandates):
        """Orders with a recipe sheet are bought from it, spread over their days by meals."""
        needs, meals, missing = super()._ecs_explode(company, mandates)
        sheets = self.env['ecs.order.planning'].sudo().search([('order_id', 'in', mandates.order_id.ids),
                                                               ('kind', '=', 'event'),
                                                               ('recipe_line_ids', '!=', False)])
        for sheet in sheets:
            order = sheet.order_id
            for key in [k for k in needs if k[3] == order]:
                del needs[key]
            for key in [k for k in missing if k[1] == order]:
                del missing[key]
            all_lines = self.env['ecs.mandate'].sudo().search([
                ('order_id', '=', order.id), ('qty', '>', 0),
                ('state', 'in', ('forecast', 'confirmed', 'planned'))])
            total = sum(all_lines.mapped('qty')) or 1
            mine = mandates.filtered(lambda m: m.order_id == order)
            recipe = sheet._ecs_recipe_needs()
            for mandate in mine:
                share = mandate.qty / total
                kitchen = mandate.kitchen_id or order.ecs_kitchen_ids[:1]
                for raw, qty in recipe.items():
                    needs[(raw, mandate.date, kitchen, order)] += qty * share
        return needs, meals, missing


class EcsProductionPlanRecipeSheet(models.Model):
    _inherit = 'ecs.production.plan'

    def action_create_manufacturing_orders(self):
        result = super().action_create_manufacturing_orders()
        for plan in self:
            plan._ecs_apply_recipe_sheets()
        return result

    def _ecs_apply_recipe_sheets(self):
        """Adjust this plan's manufacturing orders by the changes planning made on event recipe sheets."""
        self.ensure_one()
        orders = self.mandate_ids.order_id
        sheets = self.env['ecs.order.planning'].sudo().search([('order_id', 'in', orders.ids), ('kind', '=', 'event'),
                                                               ('recipe_line_ids.change', '!=', 'std')])
        Move = self.env['stock.move']
        for sheet in sheets:
            order = sheet.order_id
            all_qty = sum(self.env['ecs.mandate'].sudo().search([
                ('order_id', '=', order.id), ('qty', '>', 0),
                ('state', 'not in', ('cancelled', 'hold'))]).mapped('qty')) or 1
            share = sum(self.mandate_ids.filtered(lambda m: m.order_id == order).mapped('qty')) / all_qty
            notes = []
            for line in sheet.recipe_line_ids.filtered(lambda l: l.change != 'std'):
                delta = ((0.0 if line.change == 'removed' else line.qty) - line.std_qty) * share
                if abs(delta) < 1e-6:
                    continue
                production = self.line_ids.filtered(
                    lambda l: l.product_id == line.dish_product_id and l.production_id).production_id[:1]
                if not production or production.state not in ('draft', 'confirmed'):
                    notes.append(_('%(i)s for %(d)s: no open manufacturing order to adjust',
                                   i=line.product_id.display_name, d=line.dish_product_id.display_name))
                    continue
                move = production.move_raw_ids.filtered(lambda m: m.product_id == line.product_id)[:1]
                if move:
                    move.product_uom_qty = max(move.product_uom_qty + move.product_id.uom_id._compute_quantity(
                        delta, move.product_uom), 0.0)
                elif delta > 0:
                    if hasattr(production, '_get_move_raw_values'):
                        vals = production._get_move_raw_values(line.product_id, delta, line.product_id.uom_id)
                    else:
                        vals = {'product_id': line.product_id.id, 'product_uom_qty': delta,
                                'product_uom': line.product_id.uom_id.id, 'raw_material_production_id': production.id,
                                'location_id': production.location_src_id.id,
                                'location_dest_id': production.production_location_id.id,
                                'company_id': production.company_id.id}
                    Move.create(vals)
                notes.append(_('%(i)s %(s)s%(q)s %(u)s on %(mo)s', i=line.product_id.display_name,
                               s='+' if delta > 0 else '', q='{:,.2f}'.format(delta), u=line.uom_id.name,
                               mo=production.name))
            if notes:
                self.message_post(body=_('Recipe sheet of %(o)s applied: %(n)s', o=order.name, n='; '.join(notes)))


class EcsOrderPlanningTeamAvailability(models.Model):
    _inherit = 'ecs.order.planning.team'

    availability = fields.Html(compute='_compute_availability', sanitize=False)

    @api.depends('employee_ids', 'planning_id.service_date', 'planning_id.service_end')
    def _compute_availability(self):
        cache = {}
        for line in self:
            sheet = line.planning_id
            if not line.employee_ids:
                line.availability = False
                continue
            if sheet.id not in cache:
                cache[sheet.id] = sheet._ecs_team_conflicts() if sheet.id else {}
            conflicts = cache[sheet.id]
            parts = []
            for emp in line.employee_ids:
                if emp in conflicts:
                    parts.append('<span class="text-danger" title="%s"><i class="fa fa-times-circle"/> %s</span>' % (
                        e('; '.join(conflicts[emp])), e(emp.name.split(' ')[0])))
                else:
                    parts.append('<span class="text-success"><i class="fa fa-check-circle"/> %s</span>' % (
                        e(emp.name.split(' ')[0])))
            line.availability = ' '.join(parts)
