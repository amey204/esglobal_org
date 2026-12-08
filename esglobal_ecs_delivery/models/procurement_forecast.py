"""Procurement Forecast: what to buy for the next few days, by day and by order, ready to act on.

Every planned order's daily lines for the next N days (company setting, default 5) are exploded through
the recipes into raw materials, one line per day, order, kitchen and item. Stock on hand and confirmed
incoming goods are used first, day by day. Procurement ticks the lines to buy and creates the Purchase
Request; the standard purchase flow follows (RFQ sent, confirmed PO, receipt / GRN) and each line shows how
far it has got. Lines already in a purchase are kept when the forecast refreshes; the rest is rebuilt from
the latest numbers. Orders whose planning sheet is not Planned yet are shown, but cannot be bought for.
"""
from collections import defaultdict
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .common import local_to_utc, local_today

STAGES = [('plan', 'To Request'), ('requested', 'Purchase Request'), ('pr', 'RFQ Draft'), ('rfq', 'RFQ Sent'),
          ('po', 'PO Confirmed'),
          ('grn', 'Partly Received'), ('received', 'Received (GRN)'), ('cancel', 'Purchase Cancelled')]


class ResCompanyForecast(models.Model):
    _inherit = 'res.company'

    ecs_proc_forecast_days = fields.Integer(string='Procurement Forecast (days)', default=5,
                                            help='How many days ahead the procurement forecast looks.')
    ecs_proc_forecast_at = fields.Datetime(string='Forecast refreshed at', readonly=True)


class EcsProcurementForecastLine(models.Model):
    _name = 'ecs.procurement.forecast.line'
    _description = 'Procurement Forecast Line'
    _order = 'date, order_id, product_id'
    _rec_name = 'product_id'

    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda s: s.env.company)
    date = fields.Date(string='Needed On', required=True, index=True)
    order_id = fields.Many2one('sale.order', string='Order', index=True)
    partner_id = fields.Many2one(related='order_id.partner_id', string='Client', store=True)
    kitchen_id = fields.Many2one('ecs.kitchen', string='Kitchen')
    product_id = fields.Many2one('product.product', string='Item', required=True)
    categ_id = fields.Many2one(related='product_id.categ_id', store=True, string='Category')
    uom_id = fields.Many2one(related='product_id.uom_id', string='Unit')
    meals = fields.Integer(string='Meals', aggregator=None, help='Meals of this order on this day.')
    qty = fields.Float(digits='Product Unit', string='Needed', aggregator=None)
    stock_used = fields.Float(digits='Product Unit', string='From Stock', aggregator=None,
                              help='Covered by stock on hand and confirmed incoming goods, used day by day.')
    to_buy = fields.Float(digits='Product Unit', string='To Buy', aggregator=None)
    vendor_id = fields.Many2one('res.partner', string='Vendor')
    price = fields.Float(digits='Product Price', string='Unit Price', aggregator=None)
    price_source = fields.Selection([('agreement', 'Purchase agreement'), ('pricelist', 'Vendor price list'),
                                     ('last', 'Last purchase')], string='Price From')
    amount = fields.Float(compute='_compute_amount', store=True, string='Amount', digits='Product Price')
    lead_days = fields.Integer(string='Lead (days)')
    order_by = fields.Date(string='Order By', help='Latest day to order so the goods arrive the day before.')
    ready = fields.Boolean(string='Planned', help='The order is Planned (handed over), so it can be bought for.')
    issue = fields.Selection([('no_vendor', 'No vendor'), ('awaiting', 'Awaiting planning'),
                              ('no_recipe', 'No recipe')], string='Issue')
    purchase_line_id = fields.Many2one('purchase.order.line', string='Purchase Line', copy=False, index=True)
    request_line_id = fields.Many2one('ecs.purchase.request.line', string='Request Line', copy=False, index=True,
                                      ondelete='set null')
    request_id = fields.Many2one(related='request_line_id.request_id', store=True, string='Purchase Request')
    purchase_id = fields.Many2one(related='purchase_line_id.order_id', string='Purchase', store=True)
    stage = fields.Selection(STAGES, compute='_compute_stage', store=True, string='Stage')

    @api.depends('to_buy', 'price')
    def _compute_amount(self):
        for line in self:
            line.amount = line.to_buy * line.price

    @api.depends('purchase_line_id', 'purchase_line_id.order_id.state', 'purchase_line_id.qty_received',
                 'purchase_line_id.product_qty', 'request_line_id', 'request_line_id.request_id.state')
    def _compute_stage(self):
        for line in self:
            pol = line.purchase_line_id
            state = pol.order_id.state
            if not pol:
                line.stage = 'requested' if line.request_line_id and line.request_id.state != 'cancel' else 'plan'
            elif state == 'cancel':
                line.stage = 'cancel'
            elif state in ('purchase', 'done'):
                if pol.qty_received and pol.qty_received >= pol.product_qty:
                    line.stage = 'received'
                elif pol.qty_received:
                    line.stage = 'grn'
                else:
                    line.stage = 'po'
            elif state == 'sent':
                line.stage = 'rfq'
            else:
                line.stage = 'pr'

    @api.onchange('vendor_id')
    def _onchange_vendor_id(self):
        for line in self.filtered('vendor_id'):
            seller = line.product_id.seller_ids.filtered(lambda s: s.partner_id == line.vendor_id)[:1]
            if seller:
                line.price = seller.price
                line.lead_days = seller.delay
                line.order_by = line.date - timedelta(days=(seller.delay or 0) + 1)
            if line.issue == 'no_vendor':
                line.issue = False

    # ------------------------------------------------------------------ open / refresh
    @api.model
    def action_open_forecast(self):
        company = self.env.company
        self.sudo()._ecs_refresh(company)
        days = company.ecs_proc_forecast_days or 5
        action = self.env['ir.actions.act_window']._for_xml_id(
            'esglobal_ecs_delivery.action_ecs_procurement_forecast')
        action['name'] = _('Procurement Forecast · next %s days', days)
        return action

    def action_refresh(self):
        self.sudo()._ecs_refresh(self.env.company)
        return {'type': 'ir.actions.client', 'tag': 'reload'}

    @api.model
    def _ecs_refresh(self, company):
        """Rebuild the forecast lines that are not in a purchase yet."""
        Line = self.with_company(company)
        today = local_today(company)
        days = max(company.ecs_proc_forecast_days or 5, 1)
        date_to = today + timedelta(days=days)
        Line.search([('company_id', '=', company.id), ('purchase_line_id', '=', False),
                     ('request_line_id', '=', False)]).unlink()
        kept = Line.search([('company_id', '=', company.id), ('date', '>=', today)])
        kept_keys = {(l.date, l.order_id.id, l.kitchen_id.id, l.product_id.id) for l in kept}

        # The window counts from the day purchasing must be raised: an order with preparation + procurement
        # lead times is looked at that much further ahead, so its buying shows up before it is due.
        sheet_lead = {}
        for sheet in self.env['ecs.order.planning'].sudo().search([
                ('order_id.company_id', '=', company.id), ('order_id.state', '=', 'sale')]):
            sheet_lead[sheet.order_id] = ((sheet.prep_lead_days or 0), (sheet.procurement_lead_days or 0))
        reach = max([days] + [min(days + p + q, 130) for p, q in sheet_lead.values()])
        mandates = self.env['ecs.mandate'].sudo().search([
            ('company_id', '=', company.id), ('date', '>', today), ('date', '<=', today + timedelta(days=reach)),
            ('state', 'in', ('forecast', 'confirmed', 'planned')), ('qty', '>', 0),
            ('order_id.state', '=', 'sale')])
        mandates = mandates.filtered(lambda m: m.date <= date_to or m.date <= today + timedelta(
            days=min(days + sum(sheet_lead.get(m.order_id, (0, 0))), 130)))
        needs, meals, missing = self._ecs_explode(company, mandates)

        # Stock on hand and confirmed incoming goods cover the earliest needs first; goods already ordered
        # through this forecast are part of incoming, so the lines they cover use their share first.
        cover = {}

        def cover_for(product):
            if product not in cover:
                prod = product.with_company(company)
                cover[product] = max(prod.qty_available + prod.incoming_qty, 0.0)
            return cover[product]

        for line in kept.filtered(lambda l: l.stage in ('po', 'grn')):
            cover[line.product_id] = max(cover_for(line.product_id) - line.to_buy, 0.0)

        # Released per order and day: events once planning is handed over, industrial weeks once confirmed.
        ready_days = {(m.order_id, m.date) for m in mandates if m._ecs_released()}
        keys = sorted(needs, key=lambda k: ((k[3], k[1]) not in ready_days, k[1], k[3].name or '', k[0].id))
        seller_cache = {}
        vals = []
        for key in keys:
            raw, day, kitchen, order = key
            if (day, order.id, kitchen.id, raw.id) in kept_keys:
                continue
            qty = needs[key]
            ready = (order, day) in ready_days
            available = cover_for(raw)
            used = min(available, qty)
            cover[raw] = available - used
            if raw not in seller_cache:
                seller_cache[raw] = self._ecs_seller(company, raw)
            vendor, price, lead, source = seller_cache[raw]
            prep, proc = sheet_lead.get(order, (0, 0))
            order_by = day - timedelta(days=max(lead + 1, prep + max(proc, lead)))
            vals.append({
                'company_id': company.id, 'date': day, 'order_id': order.id, 'kitchen_id': kitchen.id or False,
                'product_id': raw.id, 'qty': qty, 'stock_used': used, 'to_buy': qty - used,
                'meals': meals.get((day, order), 0), 'vendor_id': vendor.id or False, 'price_source': source,
                'price': price, 'lead_days': max(lead, proc), 'order_by': order_by,
                'ready': ready,
                'issue': 'awaiting' if not ready else ('no_vendor' if not vendor and qty - used > 0 else False),
            })
        for (day, order, product), portions in missing.items():
            vals.append({'company_id': company.id, 'date': day, 'order_id': order.id, 'product_id': product.id,
                         'qty': 0, 'to_buy': 0, 'meals': portions, 'issue': 'no_recipe',
                         'ready': (order, day) in ready_days, 'order_by': day})
        Line.create(vals)
        company.sudo().ecs_proc_forecast_at = fields.Datetime.now()
        return True

    @api.model
    def _ecs_seller(self, company, product):
        product = product.with_company(company)
        sellers = product.seller_ids.filtered(lambda s: not s.company_id or s.company_id == company)
        agreed = sellers.filtered(lambda s: 'purchase_requisition_id' in s._fields and s.purchase_requisition_id
                                  and s.purchase_requisition_id.state in ('confirmed', 'ongoing', 'open'))
        seller = (agreed or sellers)[:1]
        if seller:
            return seller.partner_id, (seller.price or product.standard_price), seller.delay or 0, \
                ('agreement' if agreed else 'pricelist')
        # No vendor price list: suggest the vendor it was last bought from, at that price.
        last = self.env['purchase.order.line'].sudo().search([
            ('product_id', '=', product.id), ('company_id', '=', company.id),
            ('order_id.state', 'in', ('purchase', 'done'))], order='date_approve desc, id desc', limit=1)
        if last:
            price = last.product_uom_id._compute_price(last.price_unit, product.uom_id)
            return last.partner_id, price, 0, 'last'
        return self.env['res.partner'], product.standard_price, 0, False

    @api.model
    def _ecs_explode(self, company, mandates):
        """Raw materials per (item, day, kitchen, order), meals per (day, order), dishes without a recipe."""
        Plan = self.env['ecs.production.plan']
        Sub = self.env['ecs.ingredient.substitution']
        factor = 1 + (company.ecs_variance_pct or 0.0) / 100.0
        needs = defaultdict(float)
        meals = defaultdict(int)
        missing = defaultdict(int)          # (day, order, dish product) -> portions
        bom_cache, sub_cache, unit_cache, dish_cache = {}, {}, {}, {}

        def per_portion(product):
            """[(raw, gross qty)] for one portion of a dish product (recipes are linear)."""
            if product not in unit_cache:
                if product not in bom_cache:
                    bom_cache[product] = self.env['mrp.bom']._bom_find(
                        product, company_id=company.id, bom_type='normal').get(product)
                bom = bom_cache[product]
                if not bom:
                    unit_cache[product] = None
                else:
                    batches = product.uom_id._compute_quantity(1.0, bom.product_uom_id) / bom.product_qty
                    _boms, exploded = bom._ecs_explode_deep(product, batches)
                    rows = []
                    for bom_line, data in exploded:
                        raw = bom_line.product_id
                        if raw.type != 'consu':
                            continue
                        net = bom_line.product_uom_id._compute_quantity(data['qty'], raw.uom_id)
                        rows.append((raw, net * 100.0 / (raw.product_tmpl_id.ecs_yield_pct or 100.0)))
                    unit_cache[product] = rows
            return unit_cache[product]

        for mandate in mandates:
            order = mandate.order_id
            kitchen = mandate.kitchen_id or order.ecs_kitchen_ids[:1]
            meals[(mandate.date, order)] += mandate.qty
            key_sub = (mandate.date, kitchen.id)
            if key_sub not in sub_cache:
                sub_cache[key_sub] = Sub._ecs_active(company, mandate.date, kitchen)
            subs = sub_cache[key_sub]
            dkey = (order.id, mandate.date, mandate.meal)
            if dkey not in dish_cache:
                dish_cache[dkey] = Plan._ecs_dishes_for(order, mandate)
            for dish, portions_factor in dish_cache[dkey]:
                product = dish.ecs_product_id
                if not product:
                    continue
                rows = per_portion(product)
                if rows is None:
                    missing[(mandate.date, order, product)] += mandate.qty
                    continue
                portions = mandate.qty * factor * portions_factor
                for raw, gross in rows:
                    qty = gross * portions
                    sub = subs.get(raw)
                    if sub:
                        raw, qty = sub.alternative_id, qty * (sub.factor or 1.0)
                    needs[(raw, mandate.date, kitchen, order)] += qty
        return needs, meals, missing

    # ------------------------------------------------------------------ purchase request
    def action_create_purchase_request(self):
        """Raise one Purchase Request from the selected lines; vendors are chosen later, for the RFQs."""
        lines = self.filtered(lambda l: not l.purchase_line_id and not l.request_line_id and l.to_buy > 0)
        if not lines:
            raise UserError(_('Nothing to request in the selection: those lines are covered by stock or already '
                              'in a purchase request.'))
        waiting = lines.filtered(lambda l: not l.ready)
        if waiting:
            raise UserError(_('Not released by planning yet, so procurement cannot request for them: %s.',
                              ', '.join(sorted(set(waiting.mapped('order_id.name'))))))
        if len(lines.company_id) > 1:
            raise UserError(_('Select lines of one company at a time.'))
        request = self.env['ecs.purchase.request']._ecs_from_forecast(lines)
        return {'type': 'ir.actions.act_window', 'res_model': 'ecs.purchase.request', 'res_id': request.id,
                'view_mode': 'form', 'views': [(False, 'form')], 'name': request.name}

    def action_open_purchase(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'purchase.order', 'view_mode': 'form',
                'res_id': self.purchase_id.id}


class EcsForecastRefreshHooks(models.Model):
    _inherit = 'ecs.order.planning'

    def action_hand_over(self):
        result = super().action_hand_over()
        Line = self.env['ecs.procurement.forecast.line'].sudo()
        for company in self.company_id:
            Line._ecs_refresh(company)
        return result

    def action_ecs_procurement_forecast(self):
        self.ensure_one()
        self.env['ecs.procurement.forecast.line'].sudo()._ecs_refresh(self.company_id)
        return {'type': 'ir.actions.act_window', 'name': _('Procurement Forecast · %s', self.order_id.name),
                'res_model': 'ecs.procurement.forecast.line', 'view_mode': 'list,pivot',
                'domain': [('order_id', '=', self.order_id.id)],
                'context': {'search_default_group_date': 1}}


class EcsForecastCron(models.Model):
    _inherit = 'ecs.procurement.plan'

    @api.model
    def _ecs_cron_rolling(self):
        result = super()._ecs_cron_rolling()
        Line = self.env['ecs.procurement.forecast.line'].sudo()
        for company in self.env['res.company'].sudo().search([('ecs_delivery_enabled', '=', True)]):
            Line._ecs_refresh(company)
        return result
