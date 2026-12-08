"""Procurement planning: raw materials needed for a period, from daily mandates through recipes."""
from collections import defaultdict
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .common import local_to_utc, local_today

PRICE_ALERT_PCT = 10.0


class EcsProcurementPlan(models.Model):
    _name = 'ecs.procurement.plan'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Procurement Plan'
    _order = 'date_from desc, id desc'

    name = fields.Char(default=lambda self: _('New'), readonly=True, copy=False)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    kitchen_id = fields.Many2one(
        'ecs.kitchen', string='Kitchen', index=True,
        help='Leave empty to club the demand of every kitchen into one plan; purchase orders '
             'are still split per kitchen store.')
    date_from = fields.Date(string='From', required=True,
                            default=lambda self: local_today(self.env.company) + timedelta(days=1))
    date_to = fields.Date(string='To', required=True,
                          default=lambda self: local_today(self.env.company) + timedelta(days=7))
    include_forecast = fields.Boolean(
        string='Include unconfirmed days', default=True,
        help='Plan unconfirmed days at the contract quantity. Untick to buy only for what clients confirmed.')
    variance_pct = fields.Float(string='Allowance %', default=lambda self: self.env.company.ecs_variance_pct)
    state = fields.Selection([('draft', 'Draft'), ('ordered', 'Purchase Requests Raised'), ('cancel', 'Cancelled')],
                             default='draft', required=True, tracking=True)
    line_ids = fields.One2many('ecs.procurement.line', 'plan_id', string='What to Buy')
    need_ids = fields.One2many('ecs.procurement.need', 'plan_id', string='Day by Day')
    purchase_ids = fields.Many2many('purchase.order', string='Purchase Requests', copy=False)
    meals = fields.Integer(readonly=True, string='Meals Covered')
    missing_recipes = fields.Text(readonly=True, string='Dishes without a Recipe')
    held_orders = fields.Char(readonly=True)
    awaiting_planning = fields.Char(readonly=True, string='Awaiting Planning',
                                    help='Orders with service in this period that planning has not marked Planned yet.')
    auto_created = fields.Boolean(readonly=True, copy=False)
    computed_at = fields.Datetime(readonly=True)
    product_count = fields.Integer(compute='_compute_kpis')
    to_buy_count = fields.Integer(compute='_compute_kpis')
    alert_count = fields.Integer(compute='_compute_kpis')
    estimated_amount = fields.Monetary(compute='_compute_kpis', string='Estimated Purchase')
    po_count = fields.Integer(compute='_compute_kpis')

    @api.depends('line_ids.to_buy', 'line_ids.amount', 'line_ids.price_alert', 'purchase_ids')
    def _compute_kpis(self):
        for plan in self:
            plan.product_count = len(plan.line_ids)
            plan.to_buy_count = len(plan.line_ids.filtered(lambda l: l.to_buy > 0))
            plan.alert_count = len(plan.line_ids.filtered('price_alert'))
            plan.estimated_amount = sum(plan.line_ids.mapped('amount'))
            plan.po_count = len(plan.purchase_ids)

    @api.constrains('date_from', 'date_to')
    def _check_dates(self):
        for plan in self:
            if plan.date_from > plan.date_to:
                raise UserError(_('The period end must be after its start.'))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('ecs.procurement.plan') or _('New')
        return super().create(vals_list)

    # ------------------------------------------------------------------ compute
    def action_compute(self):
        Mandate = self.env['ecs.mandate']
        Plan = self.env['ecs.production.plan']
        for plan in self:
            if plan.state != 'draft':
                raise UserError(_('Only a draft procurement plan can be recomputed.'))
            states = ['confirmed', 'planned'] + (['forecast'] if plan.include_forecast else [])
            mandates = Mandate.search([('company_id', '=', plan.company_id.id), ('date', '>=', plan.date_from),
                                       ('date', '<=', plan.date_to), ('state', 'in', states), ('qty', '>', 0)])
            if plan.kitchen_id:
                mandates = mandates.filtered(lambda m: m.kitchen_id == plan.kitchen_id or not m.kitchen_id)
            # Orders awaiting their advance are bought for too: procurement does not wait for Finance.
            # Procurement buys for orders planning has handed over; the rest are shown as awaiting planning.
            waiting = mandates.filtered(lambda m: 'ecs_lead_missing' in m.order_id._fields and m.order_id.ecs_lead_missing)
            mandates -= waiting
            plan.awaiting_planning = ', '.join(sorted(set(waiting.mapped('order_id.name')))) or False
            orders_for = defaultdict(set)
            held = mandates.filtered(lambda m: m.order_id.esg_advance_blocked)
            factor = 1 + (plan.variance_pct or 0.0) / 100.0
            need = defaultdict(float)          # (product, date, kitchen) -> qty in product UoM
            missing = defaultdict(int)         # dish name -> portions without a recipe
            bom_cache = {}
            Sub = self.env['ecs.ingredient.substitution']
            sub_cache = {}
            for mandate in mandates:
                key_sub = (mandate.date, mandate.kitchen_id.id)
                if key_sub not in sub_cache:
                    sub_cache[key_sub] = Sub._ecs_active(plan.company_id, mandate.date, mandate.kitchen_id)
                subs = sub_cache[key_sub]
                for dish, portions_factor in Plan._ecs_dishes_for(mandate.order_id, mandate):
                    product = dish.ecs_product_id
                    if product not in bom_cache:
                        bom_cache[product] = self.env['mrp.bom']._bom_find(
                            product, company_id=plan.company_id.id, bom_type='normal').get(product) \
                            if product else False
                    bom = bom_cache[product]
                    if not bom:
                        missing[dish.name] += mandate.qty
                        continue
                    portions = mandate.qty * factor * portions_factor
                    batches = product.uom_id._compute_quantity(portions, bom.product_uom_id) / bom.product_qty
                    _boms, exploded = bom._ecs_explode_deep(product, batches)
                    for bom_line, data in exploded:
                        raw = bom_line.product_id
                        if raw.type != 'consu':
                            continue
                        net = bom_line.product_uom_id._compute_quantity(data['qty'], raw.uom_id)
                        gross = net * 100.0 / (raw.product_tmpl_id.ecs_yield_pct or 100.0)
                        sub = subs.get(raw)
                        if sub:
                            raw, gross = sub.alternative_id, gross * (sub.factor or 1.0)
                        need[(raw, mandate.date, mandate.kitchen_id)] += gross
                        orders_for[raw].add(mandate.order_id.name)
            plan.line_ids.filtered(lambda l: not l.purchase_line_id).unlink()
            plan.need_ids.unlink()
            self.env['ecs.procurement.need'].create([
                {'plan_id': plan.id, 'product_id': product.id, 'date': day, 'qty': qty,
                 'kitchen_id': kitchen.id or False}
                for (product, day, kitchen), qty in need.items()])
            totals = defaultdict(float)
            first = {}
            for (product, day, _kitchen), qty in need.items():
                totals[product] += qty
                first[product] = min(first.get(product, day), day)
            ordered = {line.product_id for line in plan.line_ids}
            vals = []
            for product, qty in totals.items():
                if product in ordered:
                    continue
                product = product.with_company(plan.company_id)
                sellers = product.seller_ids.filtered(
                    lambda s: not s.company_id or s.company_id == plan.company_id)
                # A price agreed in a purchase agreement (blanket order) comes first.
                agreed = sellers.filtered(lambda s: 'purchase_requisition_id' in s._fields and s.purchase_requisition_id
                                          and s.purchase_requisition_id.state in ('confirmed', 'ongoing', 'open'))
                seller = (agreed or sellers)[:1]
                last = self.env['purchase.order.line'].search([
                    ('product_id', '=', product.id), ('company_id', '=', plan.company_id.id),
                    ('order_id.state', 'in', ('purchase', 'done'))], order='id desc', limit=1)
                vals.append({
                    'plan_id': plan.id,
                    'product_id': product.id,
                    'required_qty': qty,
                    'on_hand_qty': product.qty_available,
                    'incoming_qty': product.incoming_qty,
                    'first_need': first[product],
                    'vendor_id': seller.partner_id.id,
                    'lead_days': seller.delay or 0,
                    'quoted_price': seller.price or product.standard_price,
                    'last_price': last.price_unit or seller.price or product.standard_price,
                    'for_orders': ', '.join(sorted(orders_for.get(product, ()))) or False,
                })
            self.env['ecs.procurement.line'].create(vals)
            plan.write({
                'meals': sum(mandates.mapped('qty')),
                'missing_recipes': '\n'.join('%s (%s portions)' % (name, portions)
                                             for name, portions in sorted(missing.items())) or False,
                'held_orders': ', '.join(sorted(set(held.mapped('order_id.name')))) or False,
                'computed_at': fields.Datetime.now(),
            })
        return True

    # ------------------------------------------------------------------ purchase
    def action_create_purchase_requests(self):
        self.env['ecs.production.plan']._ecs_check_warehouse_company(self.company_id)
        for plan in self:
            lines = plan.line_ids.filtered(lambda l: l.to_buy > 0 and not l.purchase_line_id and l.selected)
            if not lines:
                raise UserError(_('Nothing selected to buy: stock and open orders cover this period.'))
            no_vendor = lines.filtered(lambda l: not l.vendor_id)
            if no_vendor:
                raise UserError(_('Choose a vendor for: %s', ', '.join(no_vendor.mapped('product_id.display_name'))))
            for vendor, vendor_lines in lines.grouped('vendor_id').items():
                # Club per vendor, then split by the kitchen store the goods are delivered to.
                split = defaultdict(list)          # kitchen -> [(line, qty)]
                for line in vendor_lines:
                    for kitchen, qty in line._ecs_split_by_kitchen().items():
                        split[kitchen].append((line, qty))
                for kitchen, items in split.items():
                    earliest = min(line.order_by for line, _q in items)
                    when = local_to_utc(plan.company_id, max(earliest, local_today(plan.company_id)), 10.0)
                    po_vals = {
                        'partner_id': vendor.id,
                        'company_id': plan.company_id.id,
                        'origin': '%s%s' % (plan.name, (' / %s' % (kitchen.code or kitchen.name)) if kitchen else ''),
                        'date_planned': when,
                        'order_line': [(0, 0, {
                            'product_id': line.product_id.id,
                            'product_qty': qty,
                            'product_uom_id': line.product_id.uom_id.id,
                            'price_unit': line.quoted_price,
                            'date_planned': local_to_utc(plan.company_id, line.first_need - timedelta(days=1), 10.0),
                        }) for line, qty in items],
                    }
                    if kitchen and kitchen.warehouse_id.in_type_id:
                        po_vals['picking_type_id'] = kitchen.warehouse_id.in_type_id.id
                    order = self.env['purchase.order'].create(po_vals)
                    by_product = {pol.product_id: pol for pol in order.order_line}
                    for line, _q in items:
                        pol = by_product.get(line.product_id)
                        line.purchase_line_ids = [(4, pol.id)]
                        if not line.purchase_line_id:
                            line.purchase_line_id = pol
                    plan.purchase_ids = [(4, order.id)]
            plan.state = 'ordered'
            plan.message_post(body=_('%s purchase request(s) raised.', len(plan.purchase_ids)))
        return self.action_view_purchases()

    def action_view_purchases(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Purchase Requests'), 'res_model': 'purchase.order',
                'view_mode': 'list,form', 'domain': [('id', 'in', self.purchase_ids.ids)]}

    def action_view_needs(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Requirements by Day'),
                'res_model': 'ecs.procurement.need', 'view_mode': 'pivot,list',
                'domain': [('plan_id', '=', self.id)]}

    def action_reset_draft(self):
        self.write({'state': 'draft'})
        return True

    def action_cancel(self):
        self.write({'state': 'cancel'})
        return True


class EcsProcurementLine(models.Model):
    _name = 'ecs.procurement.line'
    _description = 'Procurement Plan Line'
    _order = 'first_need, product_id'

    plan_id = fields.Many2one('ecs.procurement.plan', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='plan_id.company_id', store=True)
    currency_id = fields.Many2one(related='plan_id.currency_id')
    selected = fields.Boolean(string='Buy', default=True)
    product_id = fields.Many2one('product.product', required=True)
    categ_id = fields.Many2one(related='product_id.categ_id', string='Category', store=True)
    uom_id = fields.Many2one(related='product_id.uom_id')
    required_qty = fields.Float(string='Needed', digits='Product Unit')
    on_hand_qty = fields.Float(string='On Hand', digits='Product Unit')
    incoming_qty = fields.Float(string='Open POs', digits='Product Unit')
    to_buy = fields.Float(compute='_compute_to_buy', store=True, readonly=False, digits='Product Unit',
                          help='Needed minus stock and open purchase orders. You can change it.')
    first_need = fields.Date(string='First Needed')
    lead_days = fields.Integer(string='Lead Time (days)')
    order_by = fields.Date(compute='_compute_order_by', store=True, string='Order By',
                           help='First needed date minus the vendor lead time and one day to receive.')
    vendor_id = fields.Many2one('res.partner', string='Vendor')
    quoted_price = fields.Float(string='Vendor Price', digits='Product Price')
    last_price = fields.Float(string='Last Purchase Price', digits='Product Price')
    price_change = fields.Float(compute='_compute_price', store=True, string='Price Change %')
    price_alert = fields.Boolean(compute='_compute_price', store=True)
    amount = fields.Monetary(compute='_compute_price', store=True, string='Estimated')
    for_orders = fields.Char(string='For Orders', readonly=True)
    purchase_line_id = fields.Many2one('purchase.order.line', readonly=True, copy=False)
    purchase_id = fields.Many2one(related='purchase_line_id.order_id', string='Purchase Request')
    purchase_state = fields.Selection(related='purchase_line_id.order_id.state', string='PO Status')
    status = fields.Selection([('covered', 'Covered by stock'), ('buy', 'To buy'), ('late', 'Order today'),
                               ('ordered', 'Ordered')], compute='_compute_status')
    purchase_line_ids = fields.Many2many('purchase.order.line', 'ecs_procurement_line_pol_rel', 'line_id', 'pol_id',
                                         string='Purchase Lines (per kitchen)', readonly=True, copy=False)
    kitchen_split = fields.Char(compute='_compute_kitchen_split', string='Kitchens')
    # Pipeline: PR -> RFQ -> PO -> GRN -> QC -> stock
    pr_qty = fields.Float(compute='_compute_pipeline', string='In Request', digits='Product Unit')
    po_qty = fields.Float(compute='_compute_pipeline', string='On PO', digits='Product Unit')
    received_qty = fields.Float(compute='_compute_pipeline', string='Received (GRN)', digits='Product Unit')
    accepted_qty = fields.Float(compute='_compute_pipeline', string='QC Accepted', digits='Product Unit')
    remaining_qty = fields.Float(compute='_compute_pipeline', string='Remaining to Buy', digits='Product Unit')
    stage = fields.Selection([('plan', 'Planned'), ('pr', 'Purchase Request'), ('rfq', 'RFQ Sent'),
                              ('po', 'PO Confirmed'), ('grn', 'Partly Received'), ('qc', 'Received, QC pending'),
                              ('stock', 'In Stock')], compute='_compute_pipeline', string='Stage')

    def _ecs_split_by_kitchen(self):
        """to_buy shared between kitchens in proportion to their need."""
        self.ensure_one()
        needs = self.plan_id.need_ids.filtered(lambda n: n.product_id == self.product_id)
        total = sum(needs.mapped('qty'))
        if not total:
            return {self.env['ecs.kitchen']: self.to_buy}
        split = defaultdict(float)
        for need in needs:
            split[need.kitchen_id] += need.qty
        uom = self.product_id.uom_id
        return {k: uom.round(self.to_buy * q / total) for k, q in split.items() if q}

    def _compute_kitchen_split(self):
        for line in self:
            needs = line.plan_id.need_ids.filtered(lambda n: n.product_id == line.product_id)
            agg = defaultdict(float)
            for need in needs:
                agg[need.kitchen_id.code or need.kitchen_id.name or '-'] += need.qty
            line.kitchen_split = ', '.join('%s %.1f' % (k, v) for k, v in sorted(agg.items())) if len(agg) > 1 else \
                (next(iter(agg)) if agg else False)

    def _compute_pipeline(self):
        for line in self:
            pols = line.purchase_line_ids | line.purchase_line_id
            draft = pols.filtered(lambda l: l.order_id.state == 'draft')
            sent = pols.filtered(lambda l: l.order_id.state == 'sent')
            confirmed = pols.filtered(lambda l: l.order_id.state in ('purchase', 'done'))
            line.pr_qty = sum(draft.mapped('product_qty')) + sum(sent.mapped('product_qty'))
            line.po_qty = sum(confirmed.mapped('product_qty'))
            line.received_qty = sum(confirmed.mapped('qty_received'))
            checks = self.env['ecs.receipt.check'].search([('purchase_line_id', 'in', pols.ids)]) if pols else \
                self.env['ecs.receipt.check']
            done_checks = checks.filtered(lambda c: c.state == 'done')
            line.accepted_qty = sum(done_checks.mapped('accepted_qty'))
            line.remaining_qty = max(0.0, line.to_buy - line.po_qty - line.pr_qty) if pols else line.to_buy
            if not pols:
                line.stage = 'plan'
            elif confirmed and line.received_qty and line.received_qty >= line.po_qty:
                line.stage = 'stock' if done_checks and not checks.filtered(lambda c: c.state != 'done') else 'qc'
            elif line.received_qty:
                line.stage = 'grn'
            elif confirmed:
                line.stage = 'po'
            elif sent:
                line.stage = 'rfq'
            else:
                line.stage = 'pr'

    @api.depends('required_qty', 'on_hand_qty', 'incoming_qty')
    def _compute_to_buy(self):
        for line in self:
            line.to_buy = max(0.0, line.required_qty - line.on_hand_qty - line.incoming_qty)

    @api.depends('first_need', 'lead_days')
    def _compute_order_by(self):
        for line in self:
            line.order_by = line.first_need - timedelta(days=(line.lead_days or 0) + 1) if line.first_need else False

    @api.depends('quoted_price', 'last_price', 'to_buy')
    def _compute_price(self):
        for line in self:
            change = ((line.quoted_price - line.last_price) / line.last_price * 100.0) if line.last_price else 0.0
            line.price_change = change
            line.price_alert = change > PRICE_ALERT_PCT
            line.amount = line.to_buy * line.quoted_price

    def _compute_status(self):
        today = local_today(self.env.company)
        for line in self:
            if line.purchase_line_id:
                line.status = 'ordered'
            elif line.to_buy <= 0:
                line.status = 'covered'
            elif line.order_by and line.order_by <= today:
                line.status = 'late'
            else:
                line.status = 'buy'


class EcsProcurementNeed(models.Model):
    _name = 'ecs.procurement.need'
    _description = 'Raw Material Need per Day'
    _order = 'date, product_id'

    plan_id = fields.Many2one('ecs.procurement.plan', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='plan_id.company_id', store=True)
    product_id = fields.Many2one('product.product', required=True)
    categ_id = fields.Many2one(related='product_id.categ_id', store=True, string='Category')
    uom_id = fields.Many2one(related='product_id.uom_id')
    date = fields.Date(required=True)
    kitchen_id = fields.Many2one('ecs.kitchen', string='Kitchen')
    qty = fields.Float(digits='Product Unit', string='Needed')
