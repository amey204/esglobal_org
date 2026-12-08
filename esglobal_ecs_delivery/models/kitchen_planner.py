"""Kitchen Planner: the planning board organised the way a planner works.

Rows are kitchens, columns are the next seven days. Each day card answers: how many meals, how
much of the kitchen's capacity, where the day stands (prepared, numbers locked, released, cooking,
dispatched, delivered) and what needs a decision. A "Needs attention" list gathers those decisions
across kitchens. Opening a day shows what to cook, what to buy and what goes out.
"""
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .common import local_today

STAGES = [
    ('empty', ''),
    ('upcoming', 'Upcoming'),
    ('prepared', 'Prepared'),
    ('locked', 'Numbers locked'),
    ('released', 'Released'),
    ('cooking', 'Cooking'),
    ('cooked', 'Cooked'),
    ('dispatched', 'Dispatched'),
    ('delivered', 'Delivered'),
]
STAGE_LABEL = dict(STAGES)


def _proc_line(env, company, product, day):
    """The Procurement Planning line that buys this product for this day, if any."""
    return env['ecs.procurement.line'].search([
        ('company_id', '=', company.id), ('product_id', '=', product.id),
        ('plan_id.state', '!=', 'cancel'), ('plan_id.date_from', '<=', day), ('plan_id.date_to', '>=', day)],
        order='id desc', limit=1)


def _secured(env, material):
    """A day's material is secured when ordered on the day plan itself or in Procurement Planning."""
    if material.purchase_line_id:
        return True
    line = _proc_line(env, material.plan_id.company_id, material.product_id, material.plan_id.date)
    return bool(line and (line.purchase_line_id or line.purchase_line_ids or line.status in ('ordered', 'covered')))


def _label(record, field, value, default=None):
    """Label of a selection value, also for selections computed at run time."""
    if not record:
        return default or ''
    options = dict(record._fields[field]._description_selection(record.env))
    return options.get(value, default if default is not None else value)


class EcsKitchenPlanner(models.AbstractModel):
    _name = 'ecs.kitchen.planner'
    _description = 'Kitchen Planner'

    # ------------------------------------------------------------------ helpers
    @api.model
    def _kitchens(self):
        company = self.env.company
        kitchens = self.env['ecs.kitchen'].search([('company_id', '=', company.id)])
        allowed = self.env.user.ecs_kitchen_ids if 'ecs_kitchen_ids' in self.env.user._fields else False
        if allowed:
            kitchens = kitchens & allowed
        return kitchens

    @api.model
    def _day_facts(self, kitchen, day, now):
        Mandate = self.env['ecs.mandate']
        mandates = Mandate.search([('kitchen_id', '=', kitchen.id), ('date', '=', day),
                                   ('state', 'not in', ('cancelled', 'hold'))])
        meals = sum(mandates.mapped('qty'))
        plan = self.env['ecs.production.plan'].search([('kitchen_id', '=', kitchen.id), ('date', '=', day),
                                                        ('state', '!=', 'cancel')], limit=1)
        notes = mandates.mapped('delivery_note_id').filtered(lambda n: n.state != 'cancelled')
        mos = plan.production_ids if plan else self.env['mrp.production']
        lead = kitchen.sudo().plan_lead_days or 3
        today = local_today(kitchen.company_id)
        locked = bool(mandates) and all(m.cutoff_at and m.cutoff_at <= now for m in mandates)

        if not mandates and not plan:
            stage = 'empty'
        elif notes and all(n.state == 'signed' for n in notes):
            stage = 'delivered'
        elif notes.filtered(lambda n: n.state in ('dispatched', 'arrived', 'signed')):
            stage = 'dispatched'
        elif plan and plan.state in ('released', 'done'):
            if mos and all(mo.state == 'done' for mo in mos):
                stage = 'cooked'
            elif mos.filtered(lambda mo: mo.state in ('progress', 'to_close', 'done')):
                stage = 'cooking'
            else:
                stage = 'released'
        elif plan:
            stage = 'locked' if locked else 'prepared'
        else:
            stage = 'upcoming'

        flags = []
        if plan and plan.state == 'draft' and meals != plan.total_meals:
            flags.append(('changed', _('Numbers changed since the plan was prepared: %(was)s → %(now)s meals',
                                       was=plan.total_meals, now=meals)))
        if plan:
            short = plan.material_ids.filtered(lambda m: m.to_buy > 0 and not _secured(self.env, m))
            if short:
                no_vendor = short.filtered(lambda m: not m.vendor_id)
                flags.append(('short', _('%(n)s item(s) not yet secured by procurement%(nv)s', n=len(short),
                                     nv=_(' (%s without a vendor)', len(no_vendor)) if no_vendor else '')))
        pending = mandates.order_id.filtered(lambda o: o.esg_advance_blocked)
        if pending:
            flags.append(('advance', _('Advance pending: %s', ', '.join(pending.mapped('name')))))
        if kitchen.capacity_meals and meals > kitchen.capacity_meals:
            flags.append(('capacity', _('Over capacity: %(m)s of %(c)s meals', m=meals, c=kitchen.capacity_meals)))
        if not plan and mandates and (day - today).days <= lead:
            flags.append(('noplan', _('Inside the %s-day lead time and no plan yet', lead)))
        return {
            'mandates': mandates, 'meals': meals, 'plan': plan, 'notes': notes, 'mos': mos, 'stage': stage,
            'flags': flags, 'locked': locked,
            'clients': len(mandates.order_id.partner_id.commercial_partner_id),
            'events': len(mandates.filtered(lambda m: m.meal == 'event')),
        }

    # ------------------------------------------------------------------ board
    @api.model
    def ecs_planner_data(self, anchor=False):
        company = self.env.company
        today = local_today(company)
        start = fields.Date.to_date(anchor) if anchor else today
        days = [start + timedelta(days=n) for n in range(7)]
        now = fields.Datetime.now()
        rows, attention = [], []
        for kitchen in self._kitchens():
            cells = []
            for day in days:
                facts = self._day_facts(kitchen, day, now)
                capacity = kitchen.capacity_meals
                cells.append({
                    'date': fields.Date.to_string(day), 'meals': facts['meals'],
                    'use': round(facts['meals'] * 100.0 / capacity) if capacity and facts['meals'] else 0,
                    'stage': facts['stage'], 'stage_label': STAGE_LABEL[facts['stage']],
                    'flags': [code for code, _text in facts['flags']],
                    'clients': facts['clients'], 'events': facts['events'],
                    'plan_id': facts['plan'].id or False, 'is_today': day == today,
                })
                when = day.strftime('%a %d %b')
                for code, text in facts['flags']:
                    attention.append({'kitchen_id': kitchen.id, 'kitchen': kitchen.code or kitchen.name,
                                      'date': fields.Date.to_string(day), 'when': when, 'kind': code, 'text': text})
                plan = facts['plan']
                if plan and plan.state == 'draft' and day == today + timedelta(days=1):
                    attention.insert(0, {'kitchen_id': kitchen.id, 'kitchen': kitchen.code or kitchen.name,
                                         'date': fields.Date.to_string(day), 'when': when, 'kind': 'release',
                                         'text': _('Release tomorrow\'s plan %s to the kitchen', plan.name)})
            rows.append({'id': kitchen.id, 'name': kitchen.name, 'code': kitchen.code or '',
                         'capacity': kitchen.capacity_meals, 'lead': kitchen.sudo().plan_lead_days or 3,
                         'cells': cells})
        sheets = self.env['ecs.order.planning'].search([
            ('company_id', '=', company.id), ('state', 'in', ('new', 'planning'))])
        for sheet in sheets:
            first = self.env['ecs.mandate'].search([('order_id', '=', sheet.order_id.id), ('date', '>=', today),
                                                     ('state', 'not in', ('cancelled', 'hold'))], order='date', limit=1)
            if not first:
                continue
            attention.append({'kitchen_id': first.kitchen_id.id, 'kitchen': first.kitchen_id.code or '',
                              'date': fields.Date.to_string(first.date), 'when': first.date.strftime('%a %d %b'),
                              'kind': 'lead', 'planning_id': sheet.id,
                              'text': _('Planning not handed over: %(o)s (%(c)s)%(m)s', o=sheet.order_id.name,
                                        c=sheet.partner_id.commercial_partner_id.name,
                                        m=_(' · still to plan: %s', sheet.missing) if sheet.missing else '')})
        order = {'lead': -1, 'release': 0, 'capacity': 1, 'noplan': 2, 'short': 3, 'changed': 4, 'advance': 5}
        attention.sort(key=lambda a: (a['kind'] != 'lead', a['date'], order.get(a['kind'], 9)))
        return {
            'company': company.name, 'today': fields.Date.to_string(today),
            'start': fields.Date.to_string(start),
            'prev': fields.Date.to_string(start - timedelta(days=7)),
            'next': fields.Date.to_string(start + timedelta(days=7)),
            'label': '%s – %s' % (days[0].strftime('%d %b'), days[-1].strftime('%d %b %Y')),
            'days': [{'date': fields.Date.to_string(d), 'weekday': d.strftime('%a'), 'label': d.strftime('%d %b'),
                      'is_today': d == today} for d in days],
            'rows': rows, 'attention': attention,
            'can_manage': self.env.user.has_group('esglobal_ecs_delivery.group_ecs_manager'),
        }

    # ------------------------------------------------------------------ one day
    @api.model
    def ecs_planner_day(self, kitchen_id, day):
        kitchen = self.env['ecs.kitchen'].browse(int(kitchen_id))
        day = fields.Date.to_date(day)
        facts = self._day_facts(kitchen, day, fields.Datetime.now())
        plan = facts['plan']
        mo_by_product = {}
        for mo in facts['mos']:
            mo_by_product.setdefault(mo.product_id.id, mo)
        cook = []
        for line in (plan.line_ids if plan else []):
            mo = mo_by_product.get(line.product_id.id)
            cook.append({'meal': _label(line, 'meal', line.meal, line.meal),
                         'name': line.name, 'qty': line.plan_qty, 'pans': line.pans,
                         'mo': mo.name if mo else '', 'mo_id': mo.id if mo else False,
                         'mo_state': _label(mo, 'state', mo.state) if mo else ''})
        buy = []
        for mat in (plan.material_ids.filtered(lambda m: m.to_buy > 0) if plan else []):
            line = _proc_line(self.env, plan.company_id, mat.product_id, plan.date)
            pol = mat.purchase_line_id or line.purchase_line_id or line.purchase_line_ids[:1]
            po = pol.order_id
            buy.append({'product': mat.product_id.display_name, 'qty': round(mat.to_buy, 2),
                        'uom': mat.uom_id.name, 'vendor': (line.vendor_id or mat.vendor_id).name or '',
                        'po': po.name or (line.plan_id.name if line else ''),
                        'po_id': po.id or False,
                        'po_state': _label(po, 'state', po.state) if po else (
                            _label(line, 'status', line.status) if line else _('not in procurement yet'))})
        deliver = []
        for mandate in facts['mandates'].sorted(lambda m: (m.window or '', m.partner_id.name or '')):
            note = mandate.delivery_note_id
            trip = note.trip_id if note and 'trip_id' in note._fields else False
            deliver.append({
                'id': mandate.id, 'client': mandate.partner_id.commercial_partner_id.name,
                'site': mandate.site_name, 'meal': _label(mandate, 'meal', mandate.meal),
                'window': mandate.window or '', 'qty': mandate.qty, 'change': mandate.change_qty,
                'note': note.name or '', 'note_id': note.id or False,
                'note_state': _label(note, 'state', note.state) if note else '',
                'ready': bool(note and note.ecs_food_ready),
                'trip': trip.name if trip else '', 'trip_id': trip.id if trip else False,
                'advance': bool(mandate.order_id.esg_advance_blocked), 'order': mandate.order_id.name,
            })
        return {
            'kitchen': kitchen.display_name, 'kitchen_id': kitchen.id, 'date': fields.Date.to_string(day),
            'label': day.strftime('%A %d %B %Y'), 'meals': facts['meals'], 'stage': facts['stage'],
            'stage_label': STAGE_LABEL[facts['stage']], 'flags': [text for _code, text in facts['flags']],
            'plan_id': plan.id or False, 'plan': plan.name or '', 'plan_state': plan.state if plan else False,
            'cook': cook, 'buy': buy, 'deliver': deliver,
            'can_release': bool(plan and plan.state == 'draft' and plan.line_ids),
            'can_prepare': bool(facts['mandates'] and not plan),
            'can_recompute': bool(plan and plan.state == 'draft' and not plan.purchase_ids),
            'can_mos': bool(plan and plan.state == 'released' and not plan.production_ids),
        }

    @api.model
    def ecs_planner_prepare(self, kitchen_id, day):
        """Prepare a day now (the same as the automatic preparation)."""
        kitchen = self.env['ecs.kitchen'].browse(int(kitchen_id))
        day = fields.Date.to_date(day)
        Plan = self.env['ecs.production.plan']
        plan = Plan.search([('kitchen_id', '=', kitchen.id), ('date', '=', day), ('state', '!=', 'cancel')], limit=1)
        if plan:
            raise UserError(_('This day already has a plan.'))
        plan = Plan.create({'company_id': kitchen.company_id.id, 'kitchen_id': kitchen.id, 'date': day})
        plan._ecs_auto_compute(first=True)
        return plan.id

    @api.model
    def ecs_planner_recompute(self, plan_id):
        plan = self.env['ecs.production.plan'].browse(int(plan_id))
        plan._ecs_auto_compute(first=False)
        return True


class EcsProductionPlanSummary(models.Model):
    """What a plan is about, readable without opening its lines."""
    _inherit = 'ecs.production.plan'

    order_summary = fields.Char(string='Orders', compute='_compute_plan_summary')
    client_count = fields.Integer(string='Clients', compute='_compute_plan_summary')
    day_stage = fields.Char(string='Stage', compute='_compute_plan_summary')
    next_step = fields.Char(string='Next Step', compute='_compute_plan_summary')
    orders_html = fields.Html(string='Orders in this Plan', compute='_compute_plan_summary', sanitize=False)

    def _compute_plan_summary(self):
        from markupsafe import escape as e
        Planner = self.env['ecs.kitchen.planner']
        now = fields.Datetime.now()
        for plan in self:
            mandates = plan.mandate_ids.filtered(lambda m: m.state != 'cancelled')
            if plan.state == 'draft' and plan.kitchen_id:
                mandates = Planner._day_facts(plan.kitchen_id, plan.date, now)['mandates']
            by_order = {}
            for mandate in mandates:
                by_order.setdefault(mandate.order_id, self.env['ecs.mandate'])
                by_order[mandate.order_id] |= mandate
            plan.client_count = len({o.partner_id.commercial_partner_id.id for o in by_order})
            plan.order_summary = ', '.join(
                '%s %s (%s)' % (o.partner_id.commercial_partner_id.name or '', o.name, sum(ms.mapped('qty')))
                for o, ms in sorted(by_order.items(), key=lambda kv: kv[0].name or ''))
            if plan.kitchen_id:
                stage = Planner._day_facts(plan.kitchen_id, plan.date, now)['stage']
                plan.day_stage = STAGE_LABEL.get(stage, '')
            else:
                plan.day_stage = _label(plan, 'state', plan.state)
            short = plan.material_ids.filtered(lambda m: m.to_buy > 0 and not _secured(self.env, m))
            if plan.state == 'draft' and not plan.line_ids:
                plan.next_step = _('Compute the plan')
            elif plan.state == 'draft' and short:
                plan.next_step = _('%s item(s) not yet secured by procurement, then release', len(short))
            elif plan.state == 'draft':
                plan.next_step = _('Release to the kitchen')
            elif plan.state == 'released' and not plan.production_ids:
                plan.next_step = _('Create manufacturing orders')
            elif plan.state == 'released':
                left = plan.production_ids.filtered(lambda mo: mo.state not in ('done', 'cancel'))
                plan.next_step = _('Kitchen to book %s MO(s)', len(left)) if left else _('Plan delivery')
            else:
                plan.next_step = ''
            rows = []
            for order, ms in sorted(by_order.items(), key=lambda kv: kv[0].name or ''):
                meals = ', '.join('%s %s%s' % (
                    _label(m, 'meal', m.meal), m.qty,
                    (' at %s' % m.window) if m.window else '') for m in ms.sorted('meal_sequence'))
                sites = ', '.join(sorted(set(ms.mapped('site_name'))))
                rows.append(
                    '<tr><td><b>%s</b><div class="text-muted small">%s · %s</div></td><td>%s</td>'
                    '<td class="text-end">%s</td><td>%s</td></tr>' % (
                        e(order.partner_id.commercial_partner_id.name or ''), e(order.name),
                        e(_('Event') if order.esg_cat_mode == 'event' else _('Industrial')), e(sites),
                        sum(ms.mapped('qty')), e(meals) + (
                            ' <span class="badge text-bg-warning">%s</span>' % e(_('advance pending'))
                            if order.esg_advance_blocked else '')))
            plan.orders_html = (
                '<table class="table table-sm mb-0"><thead><tr><th>%s</th><th>%s</th><th class="text-end">%s</th>'
                '<th>%s</th></tr></thead><tbody>%s</tbody></table>' % (
                    e(_('Client · order')), e(_('Delivery points')), e(_('Meals')), e(_('Meals and times')),
                    ''.join(rows))) if rows else False

    def action_open_in_planner(self):
        return {'type': 'ir.actions.client', 'tag': 'ecs_kitchen_planner', 'name': _('Kitchen Planner')}
