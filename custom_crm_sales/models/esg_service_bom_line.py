# -*- coding: utf-8 -*-
# Part of custom_crm_sales. See LICENSE file for full copyright and licensing details.
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class EsgServiceBomLine(models.Model):
    """One cost component in a sellable Service's BOM (product.template).

    A component is an ordinary product (product.product) — a wage, a visa fee, a vendor
    service, etc. — reusing Odoo's own cost (standard_price), sell rate (list_price), UoM
    and vendor pricing (product.supplierinfo) rather than a parallel master. This is the
    product-master layer of the BOQ & margin calculator: the reusable recipe an opportunity's
    BOQ line (``esg.boq.line`` / ``esg.boq.component.line``) is loaded from, and can be
    saved back to.
    """

    _name = 'esg.service.bom.line'
    _description = 'Service BOM Line'
    _order = 'product_tmpl_id, sequence, id'

    product_tmpl_id = fields.Many2one(
        'product.template', string='Service', required=True, ondelete='cascade', index=True,
    )
    currency_id = fields.Many2one(related='product_tmpl_id.currency_id', readonly=True)
    sequence = fields.Integer(default=10)
    component_id = fields.Many2one(
        'product.product', string='Component', required=True, ondelete='restrict',
        help='The cost component, as an ordinary product (its own cost, sell price, UoM '
             'and vendor pricing are reused as the defaults below).',
    )
    product_uom_id = fields.Many2one('uom.uom', string='Unit of Measure', ondelete='restrict')
    quantity = fields.Float(string='Qty / Unit of Service', default=1.0, required=True)
    unit_cost = fields.Monetary(string='Unit Cost', currency_field='currency_id')
    unit_price = fields.Monetary(string='Unit Sell Rate', currency_field='currency_id')
    cost_subtotal = fields.Monetary(
        string='Cost Subtotal', currency_field='currency_id', compute='_compute_subtotals', store=True,
    )
    price_subtotal = fields.Monetary(
        string='Price Subtotal', currency_field='currency_id', compute='_compute_subtotals', store=True,
    )

    @api.depends('quantity', 'unit_cost', 'unit_price')
    def _compute_subtotals(self):
        for line in self:
            line.cost_subtotal = line.quantity * line.unit_cost
            line.price_subtotal = line.quantity * line.unit_price

    @api.onchange('component_id')
    def _onchange_component_id(self):
        if not self.component_id:
            return
        self.unit_cost = self.component_id.standard_price
        self.unit_price = self.component_id.list_price
        self.product_uom_id = self.component_id.uom_id
        # Offer the vendor price as a starting point, but leave the source
        # decision to the user - having a pricelist does not mean we buy it in.
        seller = self.component_id.seller_ids[:1]
        if seller and self.esg_source_type == 'vendor':
            self.esg_vendor_id = seller.partner_id
            self.unit_cost = seller.price
            self.esg_valid_until = seller.date_end

    @api.constrains('quantity')
    def _check_quantity(self):
        if any(line.quantity <= 0 for line in self):
            raise ValidationError(_('BOM quantity must be greater than zero.'))

    @api.constrains('component_id', 'product_tmpl_id')
    def _check_component_not_self(self):
        for line in self:
            if line.component_id.product_tmpl_id == line.product_tmpl_id:
                raise ValidationError(_('A service cannot use itself as one of its own cost components.'))

    # Anything that changes what a service costs or sells for. Editing a
    # component's description is not re-costing; editing its rate is.
    ESG_RECOSTING_FIELDS = {
        'component_id', 'quantity', 'unit_cost', 'unit_price', 'esg_markup_percent',
        'esg_source_type', 'esg_vendor_id', 'esg_price_type', 'esg_valid_until',
    }

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines.product_tmpl_id._esg_sync_sales_price()
        lines.product_tmpl_id._esg_mark_recosted(
            _('A component was added to the BOQ.'))
        return lines

    def write(self, vals):
        products = self.product_tmpl_id
        res = super().write(vals)
        products |= self.product_tmpl_id
        products._esg_sync_sales_price()
        if self.ESG_RECOSTING_FIELDS & set(vals):
            products._esg_mark_recosted(_('A BOQ component was re-costed.'))
        return res

    def unlink(self):
        products = self.product_tmpl_id
        res = super().unlink()
        products._esg_sync_sales_price()
        products._esg_mark_recosted(_('A component was removed from the BOQ.'))
        return res

    # -- Where the component comes from -----------------------------------
    # This used to be a computed boolean: a component counted as third party
    # the moment its product happened to have any vendor pricelist entry. That
    # is a guess, not a decision - the same wage product can be our own staff
    # on one service and a subcontractor on another, and the costing split
    # (own resource vs third party) was wrong whenever the guess was.
    esg_source_type = fields.Selection(
        [('internal', 'Own resource'), ('vendor', 'Third party')],
        string='Source', default='internal', required=True,
        help='Whether this component is delivered by our own resource or bought '
             'in. It is a decision taken per service, not inferred from the '
             'product, because the same component can be either.',
    )
    esg_vendor_id = fields.Many2one(
        'res.partner', string='Vendor', domain="[('supplier_rank', '>', 0)]",
        help='The third party this component is bought from. Its own price list '
             'is what the Pick Vendor Price button reads.',
    )
    is_vendor_sourced = fields.Boolean(
        string='Third Party', compute='_compute_is_vendor_sourced', store=True,
        help='Set from the Source above. Kept as a field because the cost '
             'build-up and every existing view split on it.',
    )

    @api.depends('esg_source_type')
    def _compute_is_vendor_sourced(self):
        for line in self:
            line.is_vendor_sourced = line.esg_source_type == 'vendor'

    # -- Line-level markup -------------------------------------------------
    # Markup existed only once, on the whole service. Real pricing does not
    # work that way: own labour carries one markup, a bought-in transport leg
    # another, and a disbursement carries none at all. Marking up the total by
    # a single number hides which part of the service is actually earning.
    esg_markup_percent = fields.Float(
        string='Markup %', digits=(16, 2),
        help='Markup applied to THIS component to arrive at its sell rate. '
             'Leave at zero to pass the cost through unmarked.',
    )
    esg_cost_share_percent = fields.Float(
        string='Cost Share %', compute='_compute_esg_cost_share', digits=(16, 2),
        help="This component's share of the service's total cost - what to look "
             'at when deciding where a margin problem actually is.',
    )
    esg_price_type = fields.Selection(
        [('fixed', 'Fixed'), ('dynamic', 'Dynamic')],
        string='Price Type', default='fixed', required=True,
        help='Fixed: the rate holds for the validity below. Dynamic: it moves '
             'with the market (fuel, freight, exchange rate) and must be '
             're-checked before it is quoted.',
    )
    esg_valid_until = fields.Date(
        string='Rate Valid Until',
        help='Only meaningful for a fixed rate. A fixed rate past this date is '
             'treated as expired by the validity check on the service.',
    )
    esg_rate_expired = fields.Boolean(
        string='Rate Expired', compute='_compute_esg_rate_expired',
        help='A fixed rate whose validity has passed, or a dynamic rate, which '
             'is never taken as settled.',
    )

    @api.depends('cost_subtotal', 'product_tmpl_id.esg_bom_line_ids.cost_subtotal')
    def _compute_esg_cost_share(self):
        for line in self:
            total = sum(line.product_tmpl_id.esg_bom_line_ids.mapped('cost_subtotal'))
            line.esg_cost_share_percent = line.cost_subtotal / total * 100.0 if total else 0.0

    def _esg_rate_valid_until(self):
        """When this rate stops being something we can quote.

        esg_valid_until is a copy of the supplier's end date taken once, when
        the row was written. A vendor shortening or ending a price afterwards
        therefore never reached the service, and the validity check went on
        passing on a rate we could no longer buy at -- which is the whole job
        of the check.

        A bought-in rate is the vendor's to change, so the supplier price is
        read as it stands now. Where both a typed date and a supplier date
        exist the earlier one wins: either lapsing is enough to make the rate
        stale, and a validity check is worth having only if it errs that way.
        """
        self.ensure_one()
        dates = [self.esg_valid_until] if self.esg_valid_until else []
        if self.esg_source_type == 'vendor' and self.component_id:
            sellers = self.component_id.seller_ids
            if self.esg_vendor_id:
                sellers = sellers.filtered(
                    lambda s: s.partner_id == self.esg_vendor_id) or sellers
            # The longest-lived price still on offer is the one we would buy at.
            offered = [s.date_end for s in sellers if s.date_end]
            if offered:
                dates.append(max(offered))
        return min(dates) if dates else False

    @api.depends('esg_price_type', 'esg_valid_until', 'esg_source_type',
                 'esg_vendor_id', 'component_id',
                 'component_id.seller_ids.date_end',
                 'component_id.seller_ids.partner_id')
    def _compute_esg_rate_expired(self):
        today = fields.Date.context_today(self)
        for line in self:
            if line.esg_price_type == 'dynamic':
                line.esg_rate_expired = True
            else:
                valid_until = line._esg_rate_valid_until()
                line.esg_rate_expired = bool(valid_until and valid_until < today)

    @api.onchange('unit_cost', 'esg_markup_percent')
    def _onchange_esg_markup_percent(self):
        """Markup is on cost, so the sell rate follows from it, not the reverse."""
        for line in self:
            if line.esg_markup_percent and line.unit_cost:
                line.unit_price = line.unit_cost * (1.0 + line.esg_markup_percent / 100.0)

    @api.onchange('esg_source_type')
    def _onchange_esg_source_type(self):
        """Seed from the vendor price list at the moment the line becomes third party.

        The seeding used to live only on the component onchange, behind a test
        for source == 'vendor'. But source defaults to internal and is picked
        AFTER the component, so in the real order of work that branch never
        ran and the form's promise that the vendor's price list fills the cost
        was never kept.
        """
        for line in self:
            if line.esg_source_type == 'internal':
                line.esg_vendor_id = False
                continue
            seller = line.component_id.seller_ids[:1]
            if seller and not line.esg_vendor_id:
                line.esg_vendor_id = seller.partner_id
                if seller.price:
                    line.unit_cost = seller.price
                line.esg_valid_until = seller.date_end

    @api.constrains('esg_source_type', 'esg_vendor_id')
    def _check_esg_vendor(self):
        for line in self:
            if line.esg_source_type == 'vendor' and not line.esg_vendor_id:
                raise ValidationError(_(
                    'Component "%s" is sourced from a third party, so it needs a vendor.',
                    line.component_id.display_name))

    def action_esg_compare_vendors(self):
        """Compare the vendors who could supply this component.

        The standard BOQ is where a service's own rate is decided, so it needs
        the same comparison the deal gets - otherwise the rate that every
        quotation starts from is the one nobody checked.
        """
        self.ensure_one()
        if not self.component_id:
            raise ValidationError(_('Pick the component first: vendor prices are held per item.'))
        wizard = self.env['esg.vendor.price.pick'].create({'bom_line_id': self.id})
        return {
            'type': 'ir.actions.act_window',
            'name': _('Compare Vendors'),
            'res_model': 'esg.vendor.price.pick',
            'res_id': wizard.id,
            'view_mode': 'form',
            'target': 'new',
        }

    @api.constrains('esg_markup_percent')
    def _check_esg_markup_percent(self):
        for line in self:
            if line.esg_markup_percent < 0:
                raise ValidationError(_('A markup cannot be negative. Use a pass-through instead.'))


class ProductTemplateServiceBom(models.Model):
    _inherit = 'product.template'

    def _esg_boq_pricing_defaults(self, company=None):
        """Provide consistent transactional BOQ cost/rate defaults.

        A service with a configured BOM follows the service master calculation
        (component cost, overhead, pricing method and client rate). A service
        without a BOM keeps the standard Odoo cost and list-price defaults.
        """
        self.ensure_one()
        product = self.with_company(company or self.env.company)
        if product.esg_bom_line_ids:
            rate = product.esg_client_rate if product.esg_rate_follows_boq else product.list_price
            return {
                'unit_cost': product.esg_total_cost_with_overhead,
                # A BOQ whose components are not costed yet produces a client rate
                # of zero, and the opportunity line was taking that zero over the
                # Sales Price the product actually carries -- a service quoted at
                # AED 10,000 arrived on the quotation at nothing. A zero is never a
                # rate, so fall back to the Sales Price and let the BOQ take over
                # once it has real costs in it.
                'unit_price': rate or product.list_price,
            }
        # No BOQ: the client rate is the typed Sales Price built up by overhead
        # and markup, so that -- not the raw Sales Price -- is what the line is
        # quoted at. With both percentages at zero the two are the same number.
        return {
            'unit_cost': product.esg_total_cost_with_overhead or product.standard_price,
            'unit_price': product.esg_client_rate or product.list_price,
        }

    esg_bom_line_ids = fields.One2many(
        'esg.service.bom.line', 'product_tmpl_id', string='Service BOQ', copy=True,
    )
    esg_bom_cost_total = fields.Monetary(
        string='BOQ Cost Total', currency_field='currency_id', compute='_compute_esg_bom_totals',
    )
    esg_bom_price_total = fields.Monetary(
        string='BOQ Sell Total', currency_field='currency_id', compute='_compute_esg_bom_totals',
    )
    esg_bom_margin_percent = fields.Float(
        string='BOQ Margin %', compute='_compute_esg_bom_totals', digits=(16, 2),
    )

    @api.depends('esg_bom_line_ids.cost_subtotal', 'esg_bom_line_ids.price_subtotal')
    def _compute_esg_bom_totals(self):
        for product in self:
            cost = sum(product.esg_bom_line_ids.mapped('cost_subtotal'))
            price = sum(product.esg_bom_line_ids.mapped('price_subtotal'))
            product.esg_bom_cost_total = cost
            product.esg_bom_price_total = price
            product.esg_bom_margin_percent = (price - cost) / price * 100.0 if price else 0.0

    # -- Cost Build-Up (Own resource / Third party / Overhead) -------------
    esg_bom_own_cost_total = fields.Monetary(
        string='Own Resource Cost', currency_field='currency_id', compute='_compute_esg_cost_buildup',
    )
    esg_bom_vendor_cost_total = fields.Monetary(
        string='Third Party Cost', currency_field='currency_id', compute='_compute_esg_cost_buildup',
    )
    esg_overhead_percent = fields.Float(string='Overhead & Admin %', digits=(16, 2))
    esg_base_rate = fields.Monetary(
        string='Base Rate', currency_field='currency_id', copy=True,
        help='What the build-up starts from when this service has no BOQ: the '
             'Sales Price as last entered by hand. Overhead and markup are applied '
             'to this and the result becomes the Sales Price. Holding the base '
             'apart from the result is what stops the price climbing every time '
             'the product is saved.')
    esg_total_cost_with_overhead = fields.Monetary(
        string='Total Cost (with Overhead)', currency_field='currency_id', compute='_compute_esg_cost_buildup',
    )

    esg_bom_sell_base = fields.Monetary(
        string='Lines After Markup', currency_field='currency_id',
        compute='_compute_esg_cost_buildup',
        help='What the BOQ lines sell for once each line carries its own '
             'markup. This is the base the service-level figures build on.')
    esg_sell_with_overhead = fields.Monetary(
        string='After Overhead', currency_field='currency_id',
        compute='_compute_esg_cost_buildup',
        help='The marked-up lines, grossed up to recover overhead and admin.')

    @api.depends(
        'esg_bom_line_ids.cost_subtotal', 'esg_bom_line_ids.price_subtotal',
        'esg_bom_line_ids.is_vendor_sourced', 'esg_overhead_percent',
        'standard_price', 'list_price', 'esg_base_rate',
    )
    def _compute_esg_cost_buildup(self):
        for product in self:
            own = sum(product.esg_bom_line_ids.filtered(lambda l: not l.is_vendor_sourced).mapped('cost_subtotal'))
            vendor = sum(product.esg_bom_line_ids.filtered('is_vendor_sourced').mapped('cost_subtotal'))
            gross = 1 + product.esg_overhead_percent / 100.0
            if not product.esg_bom_line_ids:
                # No component list: the Sales Price entered by hand is the base
                # rate, and Overhead and Additional markup build the client rate
                # up from it. The cost side keeps using the real Cost, so the
                # margin still means something.
                #
                # The result IS written back to the Sales Price, which is only
                # safe because the base is a field of its own: reading the base
                # back out of the Sales Price would make the price feed on itself
                # and climb on every save -- 10,000, 13,200, 17,424. esg_base_rate
                # holds the hand-typed figure, so the answer stays the same however
                # often the product is saved.
                product.esg_bom_own_cost_total = product.standard_price
                product.esg_bom_vendor_cost_total = 0.0
                product.esg_total_cost_with_overhead = product.standard_price * gross
                base = product.esg_base_rate or product.list_price
                product.esg_bom_sell_base = base
                product.esg_sell_with_overhead = base * gross
                continue
            product.esg_bom_own_cost_total = own
            product.esg_bom_vendor_cost_total = vendor
            product.esg_total_cost_with_overhead = (own + vendor) * gross
            # The sell side has to start from what the LINES sell for, because
            # that is where per-line markup lives. Building the rate off total
            # cost instead - which is what this did - meant a user could set a
            # markup on every line and watch the client rate not move at all.
            sell = sum(product.esg_bom_line_ids.mapped('price_subtotal'))
            product.esg_bom_sell_base = sell
            product.esg_sell_with_overhead = sell * gross

    # -- Pricing Method (Markup on cost, or Target client rate) ------------
    esg_pricing_method = fields.Selection(
        [('markup', 'Markup on Cost'), ('target', 'Target Client Rate')],
        string='Pricing Method', default='markup', required=True,
    )
    esg_markup_percent = fields.Float(
        string='Additional Markup %', digits=(16, 2),
        help='Applied on top of whatever the BOQ lines already carry. A service-level uplift (risk, management, scarcity), not a substitute for line markup.')
    esg_target_rate = fields.Monetary(string='Target Client Rate', currency_field='currency_id')
    esg_client_rate = fields.Monetary(
        string='Client Rate', currency_field='currency_id', compute='_compute_esg_client_rate', store=True,
    )
    esg_client_margin_percent = fields.Float(
        string='Margin on Client Rate %', compute='_compute_esg_client_rate', store=True, digits=(16, 2),
    )

    @api.depends(
        'esg_total_cost_with_overhead', 'esg_sell_with_overhead',
        'esg_pricing_method', 'esg_markup_percent', 'esg_target_rate',
    )
    def _compute_esg_client_rate(self):
        """cost -> line markups -> overhead -> additional markup -> rate.

        Each step is a field of its own so the chain can be read on the form.
        A rate nobody can follow is a rate nobody will defend in front of the
        client.
        """
        for product in self:
            cost = product.esg_total_cost_with_overhead
            if product.esg_pricing_method == 'target':
                rate = product.esg_target_rate
            else:
                rate = product.esg_sell_with_overhead * (1 + product.esg_markup_percent / 100.0)
            product.esg_client_rate = rate
            product.esg_client_margin_percent = (rate - cost) / rate * 100.0 if rate else 0.0

    # -- The BOQ IS the sales price -----------------------------------------
    esg_has_boq = fields.Boolean(
        string='Priced from a BOQ', compute='_compute_esg_has_boq',
        store=True,
        help='This service is priced from its own BOQ rather than a typed-in '
             'sales price.')
    esg_rate_follows_boq = fields.Boolean(
        string='Sales Price Follows the BOQ', default=True,
        help='On: the Sales Price is kept equal to the calculated client rate, '
             'so the two can never drift apart. Off: the Sales Price is set by '
             'hand and the BOQ is costing information only.')

    @api.depends('esg_bom_line_ids')
    def _compute_esg_has_boq(self):
        for product in self:
            product.esg_has_boq = bool(product.esg_bom_line_ids)

    # A read-only mirror of list_price rather than a second list_price node in
    # the view: Odoo merges duplicate nodes of one field into a single active
    # field, so a readonly="1" here would have made the Sales Price read-only
    # on the General Information tab too.
    esg_sales_price_now = fields.Monetary(
        string='Sales Price Now', currency_field='currency_id',
        compute='_compute_esg_rate_sync_note',
        help='What this service sells at today, shown beside the calculated rate '
             'so the effect of the cost build-up can be read off the same line.')
    esg_rate_sync_note = fields.Char(
        string='Sales Price Status', compute='_compute_esg_rate_sync_note',
        help='Why the Sales Price does or does not match the calculated rate.')

    @api.depends('list_price', 'esg_client_rate', 'esg_rate_follows_boq',
                 'esg_has_boq', 'esg_bom_cost_total', 'standard_price')
    def _compute_esg_rate_sync_note(self):
        for product in self:
            product.esg_sales_price_now = product.list_price
            rate = product.esg_client_rate
            if not product.esg_rate_follows_boq:
                note = _('The Sales Price is set by hand. This build-up is costing '
                         'information only and will not change it.')
            elif product.esg_has_boq and rate and product.currency_id.compare_amounts(
                    product.list_price, rate) != 0:
                note = _('The Sales Price becomes the calculated client rate when this '
                         'is saved.')
            elif product.esg_has_boq and rate:
                note = _('The Sales Price matches this calculation.')
            elif product.esg_has_boq:
                note = _('The BOQ components have no cost yet, so the calculated rate '
                         'is zero and the Sales Price is left as typed. Cost the '
                         'components and the percentages above will have something to '
                         'act on.')
            elif product.esg_base_rate or product.list_price:
                note = _('No BOQ, so the build-up starts from the Base Rate -- the '
                         'Sales Price as you last typed it -- and the result becomes '
                         'the Sales Price. Retype the Sales Price to set a new base; '
                         'the base is kept separately so the price does not climb '
                         'again every time the product is saved.')
            else:
                note = _('Nothing to price from yet. Type a Sales Price to build the '
                         'client rate up from, or add BOQ components to price this '
                         'service from its own costs.')
            product.esg_rate_sync_note = note

    def _esg_sync_sales_price(self, boq_removed=False):
        """Carry the calculated client rate onto the Sales Price.

        The rate the calculator arrives at is the rate the client is quoted, so
        leaving list_price to be typed separately invites the two to disagree -
        and the quotation takes list_price, not the build-up, so the wrong one
        wins silently.
        """
        for product in self:
            if not product.esg_rate_follows_boq:
                continue
            if not product.esg_bom_line_ids and not product.esg_base_rate and product.list_price:
                # First time through: adopt the Sales Price standing on the product
                # as the base, so the build-up has a fixed starting point instead of
                # compounding against its own output.
                super(ProductTemplateServiceBom, product).write(
                    {'esg_base_rate': product.list_price})
            rate = product.esg_client_rate
            if rate:
                if product.list_price != rate:
                    super(ProductTemplateServiceBom, product).write({'list_price': rate})
                continue
            # A BOQ that exists but costs nothing yet: leave the Sales Price
            # alone rather than writing a zero over it.

    @api.model_create_multi
    def create(self, vals_list):
        products = super().create(vals_list)
        products._esg_sync_sales_price()
        return products

    def write(self, vals):
        res = super().write(vals)
        # Only when something that moves the rate changed, so an ordinary edit
        # of an unrelated field does not rewrite a hand-set price.
        # A hand-typed Sales Price is a new BASE for the no-BOQ build-up, never a
        # result. The sync writes list_price through super(), so its own output
        # never reaches here and cannot be mistaken for something the user typed.
        if 'list_price' in vals and 'esg_base_rate' not in vals:
            for product in self.filtered(lambda p: not p.esg_bom_line_ids):
                super(ProductTemplateServiceBom, product).write(
                    {'esg_base_rate': vals['list_price']})
        watched = {'esg_bom_line_ids', 'esg_overhead_percent', 'esg_pricing_method',
                   'esg_markup_percent', 'esg_target_rate', 'esg_rate_follows_boq',
                   'esg_base_rate', 'list_price', 'standard_price'}
        if watched & set(vals):
            self._esg_sync_sales_price(boq_removed='esg_bom_line_ids' in vals)
        return res

    # -- Policy, Approval & Validity ----------------------------------------
    esg_margin_policy_min = fields.Float(
        string='Applicable Minimum Margin %', compute='_compute_esg_policy', digits=(16, 2),
        help='The lowest Minimum Margin % among this product\'s tagged Service Types (most conservative).',
    )
    esg_margin_policy_ok = fields.Boolean(string='Within Margin Policy', compute='_compute_esg_policy')
    esg_rate_validity_ok = fields.Boolean(
        string='Vendor Rates Valid', compute='_compute_esg_policy',
        help='False when any third-party BOM component has an expired vendor rate.',
    )

    @api.depends(lambda model: [
        'esg_client_margin_percent', 'esg_bom_line_ids.esg_rate_expired',
    ] + (['esg_service_type_ids.margin_min_percent'] if 'esg_service_type_ids' in model._fields else []))
    def _compute_esg_policy(self):
        for product in self:
            types = product.esg_service_type_ids if 'esg_service_type_ids' in product._fields else product.browse()
            bands = [t.margin_min_percent for t in types if t.margin_min_percent]
            policy_min = min(bands) if bands else 0.0
            product.esg_margin_policy_min = policy_min
            product.esg_margin_policy_ok = not policy_min or product.esg_client_margin_percent >= policy_min
            expired = any(product.esg_bom_line_ids.mapped('esg_rate_expired'))
            product.esg_rate_validity_ok = not expired
