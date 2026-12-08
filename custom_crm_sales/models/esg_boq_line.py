# -*- coding: utf-8 -*-
# Part of custom_crm_sales. See LICENSE file for full copyright and licensing details.

from odoo import _, api, fields, models, Command
from odoo.exceptions import AccessError, UserError, ValidationError


def _esg_price_for_target_margin(cost, quantity, margin_percent, charge_rule, minimum_quantity=0.0):
    """Return the unit rate that yields a target margin on the selling price.

    Keep this shared by opportunity and quotation BOQs: the product service
    master and both transactional calculators use margin = (price - cost) / price.
    """
    if not cost or not quantity or charge_rule == 'pass_through':
        return None
    if margin_percent >= 100.0:
        raise ValidationError(_(
            'A margin of 100%% or more has no price to work back to. '
            'Enter a margin below 100%%, or set the unit price directly.'))
    charged_qty = max(quantity, minimum_quantity or 0.0) if charge_rule == 'minimum_charge' else quantity
    return (quantity * cost) / (charged_qty * (1.0 - margin_percent / 100.0))


class EsGBoqLine(models.Model):
    """An internal bill of quantities line belonging to a CRM opportunity."""

    _name = 'esg.boq.line'
    _description = 'Opportunity BOQ Line'
    _order = 'lead_id, sequence, id'
    _rec_name = 'name'
    _check_company_auto = True

    lead_id = fields.Many2one(
        'crm.lead', string='Opportunity', required=True, ondelete='cascade', index=True,
        check_company=True,
    )
    company_id = fields.Many2one(related='lead_id.company_id', store=True, readonly=True)
    currency_id = fields.Many2one(related='company_id.currency_id', readonly=True)
    sequence = fields.Integer(default=10)
    product_id = fields.Many2one(
        'product.product', string='Service Product',
        domain=[('type', '=', 'service'), ('sale_ok', '=', True)],
        check_company=True, ondelete='restrict',
    )
    name = fields.Char(compute='_compute_name', store=True)
    description = fields.Char(string='Description')

    @api.depends('product_id', 'product_id.display_name', 'description')
    def _compute_name(self):
        for line in self:
            product_name = line.product_id.display_name
            description = line.description
            line.name = (
                f'{product_name} – {description}'
                if product_name and description and description != product_name
                else product_name or description or _('New BOQ Service')
            )
    quantity = fields.Float(string='Quantity', default=1.0, required=True, digits='Product Unit of Measure')
    esg_quantity_manual = fields.Boolean(
        string='Quantity Set Manually', default=False, copy=False,
        help='Requirement changes recalculate this quantity until you edit it manually.',
    )
    esg_billable_quantity_label = fields.Char(
        string='Billable Quantity', compute='_compute_billable_quantity_label',
        help='Monthly billable units for manpower requirements, or the explicit quantity for service scope lines.',
    )
    product_uom_id = fields.Many2one('uom.uom', string='Unit of Measure', ondelete='restrict')
    # A bundle is costed and priced from its BOQ components; a standalone
    # item has none, so its figures are typed on the line. That was only ever
    # reconciled when a component row happened to be written, so a bundle
    # created by the requirement sync kept the product's rate while its
    # components said something else entirely. Stored, editable and computed
    # off the components makes the rule hold in both directions.
    unit_cost = fields.Monetary(
        string='Unit Cost', currency_field='currency_id', default=0.0,
        compute='_compute_esg_unit_cost', store=True, readonly=False,
        help='A bundle is costed from its BOQ components. A standalone item has '
             'none, so the buying cost is typed here.')
    unit_price = fields.Monetary(
        string='Unit Selling Price', currency_field='currency_id', default=0.0,
        compute='_compute_esg_unit_price', store=True, readonly=False,
        help='A bundle is priced from its BOQ components, each carrying its own '
             'margin. A standalone item is priced on the line.')
    cost_total = fields.Monetary(
        string='Total Cost', currency_field='currency_id', compute='_compute_amounts', store=True,
    )
    price_total = fields.Monetary(
        string='Total Selling Price', currency_field='currency_id', compute='_compute_amounts', store=True,
    )
    esg_margin = fields.Monetary(
        string='Margin', currency_field='currency_id', compute='_compute_amounts', store=True,
    )
    margin_percent = fields.Float(
        string='Margin %', compute='_compute_margin_percent', inverse='_inverse_margin_percent',
        store=True, readonly=False, digits=(16, 2),
        help='Type a target margin and the unit selling price is worked back '
             'from the cost. Change the price instead and this follows it.')
    esg_product_kind = fields.Selection(
        related='product_id.product_tmpl_id.esg_product_kind', readonly=True,
        string='Kind',
        help='A bundle is costed from its components. A standalone item has '
             'none, so its cost and its source are stated on the line itself.')
    esg_is_selected = fields.Boolean(
        string='Costing Now', compute='_compute_esg_costing_flags',
        help='True while this service is the one whose BOQ is open below the summary.')
    esg_can_be_costed = fields.Boolean(
        string='Costable', compute='_compute_esg_costing_flags',
        help='False once this service is no longer on a Service Required line. '
             'Such a row cannot be selected for costing, so the row control is '
             'hidden rather than failing when pressed.')
    # -- Charge-master pricing rules (minimum charge, pass-through, carrier
    #    currency). Taken from the client's own charge master: storage and
    #    handling carry a minimum charge, municipality fees and duties are
    #    recovered at actual with no markup, and air/sea freight is frequently
    #    quoted by the carrier in USD. ------------------------------------
    esg_charge_rule = fields.Selection(
        [('standard', 'Rate x quantity'),
         ('minimum_charge', 'Rate x quantity, with a minimum charge'),
         ('pass_through', 'Pass-through at actual (no markup)')],
        string='Charge Rule', default='standard', required=True,
        help='"Minimum charge" bills the greater of the calculated amount and the '
             'minimum (handling in/out per CBM, 25 CBM minimum on cool storage). '
             '"Pass-through at actual" recovers the cost with no margin '
             '(duties and taxes, municipality barcode / FIRS / Arabic label fees) '
             'and is excluded from the margin check.',
    )
    esg_minimum_charge = fields.Monetary(
        string='Minimum Charge', currency_field='currency_id',
        help='The floor applied to this line when the Charge Rule is "with a minimum charge".',
    )
    esg_minimum_quantity = fields.Float(
        string='Minimum Quantity', digits='Product Unit of Measure',
        help='Quantity floor from the service master: the customer is billed '
             'for at least this many units however few are used.')
    esg_charged_quantity = fields.Float(
        string='Charged Qty', compute='_compute_amounts', store=True,
        digits='Product Unit of Measure',
        help='The quantity actually billed, after any minimum quantity.')
    esg_minimum_qty_applied = fields.Boolean(
        string='Minimum Qty Applied', compute='_compute_amounts', store=True,
        help='The minimum quantity was higher than what was used, so the '
             'customer is billed for the minimum.')
    esg_minimum_applied = fields.Boolean(
        string='Minimum Applied', compute='_compute_amounts', store=True,
        help='Set when the minimum charge, not the rate x quantity, determined the price.',
    )
    esg_source_currency_id = fields.Many2one(
        'res.currency', string='Quoted In',
        help='The currency the carrier or vendor quoted, when it is not the company '
             'currency. Used by "Convert Quoted Rate" to fill the unit cost.',
    )
    esg_source_unit_cost = fields.Monetary(
        string='Quoted Unit Cost', currency_field='esg_source_currency_id',
        help='The rate exactly as the carrier quoted it, kept for the audit trail.',
    )
    esg_source_rate_date = fields.Date(
        string='Rate Date', help='The date whose exchange rate was used for the conversion.',
    )


    # -- Cost-component breakdown (deal-level "profit calculator") --------
    component_line_ids = fields.One2many(
        'esg.boq.component.line', 'boq_line_id', string='Cost Components', copy=True,
    )
    component_cost_total = fields.Monetary(
        string='Components Cost Total', currency_field='currency_id', compute='_compute_component_totals',
    )
    component_price_total = fields.Monetary(
        string='Components Price Total', currency_field='currency_id', compute='_compute_component_totals',
    )
    markup_percent = fields.Float(
        string='Markup %', digits=(16, 2),
        help='Used by "Apply Markup to Components" to set each component\'s price from its cost.',
    )
    is_bundle = fields.Boolean(
        string='Present as One Bundle Line', default=True,
        help='The main service product is customer-facing; the service BOM components remain internal in all presentation modes.',
    )

    # -- What this line is costing ------------------------------------------
    esg_requirement_id = fields.Many2one(
        'esg.crm.service.requirement', string='Service Required',
        ondelete='set null', index=True,
        domain="[('lead_id', '=', lead_id)]",
        help='The scope item on Service Required that this line costs. The BOQ '
             'is internal and never shown to the customer, so its cost reaches '
             'the customer-facing line through here.')

    # -- Where this cost comes from -----------------------------------------
    # The process flow carries source, vendor, basis and validity on the BOQ
    # item itself. They existed only on the nested component lines, so pricing
    # a straightforward service meant opening a component to say who supplies
    # it - and a line with no components could not record a vendor at all.
    esg_source_type = fields.Selection(
        [('internal', 'Own resource'), ('vendor', 'Third party')],
        string='Source', default='internal', required=True,
        help='Own resource: costed from our own base prices. Third party: '
             'bought in, so the vendor and the price it came from are recorded.')
    esg_vendor_id = fields.Many2one(
        'res.partner', string='Vendor', domain="[('supplier_rank', '>', 0)]",
        help='Supplier this line is bought from.')
    esg_cost_basis = fields.Char(
        string='Cost Basis',
        help='Where the unit cost came from: an internal base price, a vendor '
             'price list, or a quote with its own validity.')
    esg_valid_until = fields.Date(
        string='Rate Valid Until',
        help='Leave empty when the rate does not expire.')
    esg_rate_expired = fields.Boolean(compute='_compute_esg_rate_expired')

    @api.depends('esg_valid_until')
    def _compute_esg_rate_expired(self):
        today = fields.Date.context_today(self)
        for line in self:
            line.esg_rate_expired = bool(line.esg_valid_until and line.esg_valid_until < today)

    @api.onchange('esg_source_type')
    def _onchange_esg_source_type(self):
        """Own resource carries no vendor; third party fills itself where it can.

        The point of the sourcing work is that the common case costs nothing.
        Most lines have one obvious supplier - a visa has exactly one, forever -
        so choosing Third party fills the vendor, the cost and the provenance,
        and the comparison stays one click away for when it is wanted.

        A MARKET rate is deliberately left blank. Filling a spot price silently
        makes a stale number look settled, which is the failure the cost nature
        exists to prevent, so those lines wait to be compared or quoted.
        """
        for line in self:
            if line.esg_source_type == 'internal':
                line.esg_vendor_id = False
                line.esg_valid_until = False
                if not line.esg_cost_basis:
                    line.esg_cost_basis = _('Internal base price')
                # Own resource costs something too. Third party filled the cost
                # from the supplier while this branch filled only a label, so an
                # own-resource line sat at zero cost unless somebody typed one --
                # and a line with no cost reads as pure margin. Our own rate is
                # what the product costs us: the service build-up where there is
                # one, the standard cost otherwise.
                if not line.unit_cost and line.product_id:
                    template = line.product_id.product_tmpl_id
                    line.unit_cost = (
                        template.esg_total_cost_with_overhead
                        or template.standard_price)
                continue
            if line.esg_vendor_id or not line.product_id:
                continue
            template = line.product_id.product_tmpl_id
            if 'esg_cost_nature' in template._fields and not template._esg_autofills_price():
                continue
            best = line._esg_best_seller()
            if not best:
                continue
            line.esg_vendor_id = best.partner_id
            if best.price:
                line.unit_cost = best.price
            line.esg_valid_until = best.date_end
            line.esg_price_source = 'pricelist'
            line.esg_price_source_ref = best.product_code or False
            line.esg_price_source_date = fields.Date.context_today(line)
            line.esg_cost_basis = False

    def _esg_best_seller(self):
        """The cheapest price list entry this line could actually use.

        Respects the minimum quantity, because a price that only applies from
        100 units is not a price for a job of five, and an unusable rate filled
        in automatically is worse than an empty field.
        """
        self.ensure_one()
        if not self.product_id:
            return self.env['product.supplierinfo']
        company = self.company_id or self.env.company
        today = fields.Date.context_today(self)
        sellers = self.env['product.supplierinfo'].sudo().search([
            '|', ('product_id', '=', self.product_id.id),
            ('product_tmpl_id', '=', self.product_id.product_tmpl_id.id),
            '|', ('company_id', '=', False), ('company_id', '=', company.id),
        ])
        usable = sellers.filtered(
            lambda sl: (not sl.date_end or sl.date_end >= today)
            and (not sl.min_qty or (self.quantity or 1.0) >= sl.min_qty))
        if not usable:
            return self.env['product.supplierinfo']
        return min(usable, key=lambda sl: sl.price)

    # -- Margin policy (per Service Type, configured on the opportunity) --
    service_type_id = fields.Many2one(
        related='lead_id.esg_service_type_id', store=True, readonly=True,
    )
    margin_min_percent = fields.Float(related='service_type_id.margin_min_percent', readonly=True)
    margin_target_percent = fields.Float(related='service_type_id.margin_target_percent', readonly=True)
    margin_max_percent = fields.Float(related='service_type_id.margin_max_percent', readonly=True)
    margin_policy_state = fields.Selection(
        [('within', 'Within Policy'), ('below', 'Below Minimum'), ('above', 'Above Maximum'), ('na', 'Not Set')],
        string='Margin Policy', compute='_compute_margin_policy_state',
    )
    esg_rate_applied_to_requirement = fields.Boolean(
        string='Rate Applied to Requirement', compute='_compute_rate_applied_to_requirement',
    )
    esg_manual_requirement_rate = fields.Monetary(
        string='Manual Requirement Rate', currency_field='currency_id',
        compute='_compute_rate_applied_to_requirement',
    )
    below_margin_min = fields.Boolean(
        string='Below Minimum Margin', compute='_compute_below_margin_min', store=True,
    )
    status = fields.Selection(
        [('ok', 'OK'), ('below_min', 'Below Minimum')],
        string='Status', compute='_compute_below_margin_min', store=True,
    )

    @api.depends('price_total', 'cost_total')
    def _compute_margin_percent(self):
        for line in self:
            line.margin_percent = (
                (line.price_total - line.cost_total) / line.price_total * 100.0
                if line.price_total else 0.0)

    @api.depends('quantity', 'unit_cost', 'unit_price', 'esg_charge_rule',
                 'esg_minimum_charge', 'esg_minimum_quantity')
    def _compute_amounts(self):
        for line in self:
            line.cost_total = line.quantity * line.unit_cost
            # Quantity floor first: cool storage is 25 CBM minimum, overtime
            # 2 hours minimum, so a 10 CBM pallet is still billed as 25. The
            # COST stays at what was actually used - the floor is a billing
            # rule, not a pretence about consumption - which is exactly where
            # the margin on a small job comes from.
            charged_qty = line.quantity
            if line.esg_charge_rule == 'minimum_charge' and line.esg_minimum_quantity:
                charged_qty = max(charged_qty, line.esg_minimum_quantity)
            line.esg_minimum_qty_applied = charged_qty > line.quantity
            line.esg_charged_quantity = charged_qty
            calculated = charged_qty * line.unit_price
            if line.esg_charge_rule == 'pass_through':
                # Recovered at actual: the customer is billed the cost itself.
                calculated = line.cost_total
            # Then the value floor, on top of whatever the quantity floor gave.
            minimum = line.esg_minimum_charge if line.esg_charge_rule == 'minimum_charge' else 0.0
            line.esg_minimum_applied = bool(minimum and minimum > calculated)
            line.price_total = max(calculated, minimum)
            line.esg_margin = line.price_total - line.cost_total

    def _inverse_margin_percent(self):
        """Work the selling price back from a target margin.

        The flow's calculator either applies a markup or works back from a
        target rate; margin was compute-only, so the second half of that was
        not possible and the rate had to be reached by trial and error.

        Margin here is on the selling price (price - cost) / price, matching
        _compute_amounts, so price = cost / (1 - margin). A pass-through line
        is recovered at cost by definition and is left alone, and 100% or more
        has no finite price so it is refused rather than silently ignored.
        """
        for line in self:
            # Nothing to mark up yet: leave the price for the user to set,
            # rather than inventing one from a zero cost. Pass-through remains
            # recovered at actual by definition.
            price = _esg_price_for_target_margin(
                line.unit_cost, line.quantity, line.margin_percent,
                line.esg_charge_rule, line.esg_minimum_quantity,
            )
            if price is not None:
                line.unit_price = price
        # Refresh the money the inverse just invalidated. margin_percent is no
        # longer one of these, so nothing here is protected.
        self._compute_amounts()
        # Then report the margin that actually results. A minimum CHARGE can
        # force the line above the requested margin (AED 250 on a single unit
        # asked for 20% really lands at 60%), a pass-through carries none by
        # definition, and a zero-cost line cannot be worked back at all. In
        # each case the number the user typed is not what the customer will be
        # billed, so storing it would be a quiet lie.
        for line in self:
            if line.price_total:
                line.margin_percent = (
                    (line.price_total - line.cost_total) / line.price_total * 100.0)

    def _esg_stored_rates(self, column):
        """The rate as the table holds it.

        Every record handed to a compute has to be assigned, including the
        ones the rule leaves alone. Reading the field being computed would
        recurse, so the row is read straight from the table.
        """
        saved_ids = [line.id for line in self if isinstance(line.id, int)]
        if not saved_ids:
            return {}
        self.env.cr.execute(
            'SELECT id, %s FROM esg_boq_line WHERE id IN %%s' % column,
            (tuple(saved_ids),))
        return {row[0]: row[1] or 0.0 for row in self.env.cr.fetchall()}

    def _esg_product_in_company(self):
        """This line's product template, read in the deal's own company.

        standard_price, esg_client_rate and the cost build-up are all stored
        per company. Reading them in the user's active company is how a deal
        in one company shows a figure belonging to another, or a zero where
        there is no record for that company at all.
        """
        self.ensure_one()
        company = self.lead_id.company_id or self.company_id or self.env.company
        return self.product_id.product_tmpl_id.with_company(company)

    def _esg_rolls_up_from_components(self):
        """A bundle with components is costed and priced from them.

        A bundle with none has nothing to roll up yet, so it keeps the rate
        the product gave it rather than dropping to zero.
        """
        return self.filtered(
            lambda line: line.product_id.product_tmpl_id.esg_product_kind == 'bundle'
            and line.component_line_ids)

    @api.depends('product_id.product_tmpl_id.esg_product_kind',
                 'component_line_ids.cost_subtotal',
                 'product_id.product_tmpl_id.esg_total_cost_with_overhead',
                 'product_id.product_tmpl_id.standard_price')
    def _compute_esg_unit_cost(self):
        rolled = self._esg_rolls_up_from_components()
        stored = self._esg_stored_rates('unit_cost')
        for line in self:
            typed = stored.get(line.id, 0.0)
            if typed:
                # A figure entered on the line is an override and outranks the
                # roll-up. Loading a BOM shows what sits behind a rate; it does
                # not overwrite one that was entered. action_apply_components_to_rate
                # is how the components are deliberately made the rate.
                line.unit_cost = typed
            elif line in rolled:
                line.unit_cost = sum(line.component_line_ids.mapped('cost_subtotal'))
            else:
                # Cost and price are per company, so they must be read in
                # the DEAL's company. Read in whichever company the user
                # happens to have active, an ESGL deal can pick up another
                # company's blank and show a cost of zero for a service that
                # is costed perfectly well.
                product = line._esg_product_in_company()
                line.unit_cost = (stored.get(line.id, 0.0)
                                  or product.esg_total_cost_with_overhead
                                  or product.standard_price)

    @api.depends('product_id.product_tmpl_id.esg_product_kind',
                 'component_line_ids.price_subtotal',
                 'product_id.product_tmpl_id.esg_client_rate',
                 'product_id.product_tmpl_id.list_price')
    def _compute_esg_unit_price(self):
        rolled = self._esg_rolls_up_from_components()
        stored = self._esg_stored_rates('unit_price')
        for line in self:
            if stored.get(line.id, 0.0):
                # A rate entered on the line overrides the roll-up -- see the
                # cost compute above.
                line.unit_price = stored[line.id]
            elif line in rolled:
                line.unit_price = sum(line.component_line_ids.mapped('price_subtotal'))
            else:
                # A line that has never carried a rate follows the product
                # instead of sitting at zero. The service has a rate on its
                # product; a zero on the opportunity is not that rate, it is the
                # absence of one, and it was reaching the quotation as if it were
                # a price. A rate typed on the line is an override and is kept.
                product = line._esg_product_in_company()
                line.unit_price = (stored.get(line.id, 0.0)
                                   or product.esg_client_rate
                                   or product.list_price)

    @api.depends('component_line_ids.cost_subtotal', 'component_line_ids.price_subtotal')
    def _compute_component_totals(self):
        for line in self:
            line.component_cost_total = sum(line.component_line_ids.mapped('cost_subtotal'))
            line.component_price_total = sum(line.component_line_ids.mapped('price_subtotal'))

    def _esg_sync_rates_from_components(self):
        """Keep service pricing and linked requirements in step with edited BOQ rows."""
        if self.env.context.get('esg_boq_skip_rate_sync'):
            # The components are being loaded or copied, not edited. Loading a
            # product's BOM shows what sits behind a rate; it does not reprice
            # the line -- action_apply_components_to_rate is what does that,
            # when asked. Syncing here overwrote a rate the estimator had typed
            # with the product BOM's own total: a line priced at 120 arrived on
            # the quotation at 270, and a rate saved back to a product went out
            # as the BOM total rather than the figure entered.
            return
        for line in self.exists():
            if not line.lead_id or not line.product_id:
                continue
            components = line.component_line_ids
            cost = sum(components.mapped('cost_subtotal'))
            price = sum(components.mapped('price_subtotal'))
            # A service is priced from its own build-up: the
            # components are what it costs to deliver, and the service's
            # overhead -- a catering kitchen's factory cost recovery -- sits
            # on top of them. Syncing to the bare components dropped that
            # overhead from the cost, and, where the components carry no
            # sell price of their own, set the line's rate to zero: editing
            # one component on a lunch line priced at 6.08 quoted it at
            # nothing. The rate now stays where it is unless the components
            # price themselves, so a dearer component shows as less margin.
            gross = 1 + line._esg_product_in_company().esg_overhead_percent / 100.0
            cost *= gross
            if any(components.mapped('price_subtotal')):
                price = sum(row.price_subtotal or row.cost_subtotal
                            for row in components) * gross
            else:
                price = line.unit_price
            # Cost and price are the components' own totals, so they are synced.
            # Markup % is not: it is the figure the estimator types, and the
            # components are what it is applied TO. Deriving it back from cost
            # and price overwrote that figure the moment anything else touched
            # the line -- which is how a typed 50% reached the components as
            # 36.84%, and how a markup set on an opportunity arrived at the
            # quotation as the product BOM's own ratio instead of what was set.
            line.with_context(esg_boq_component_sync=True).write(
                {'unit_cost': cost, 'unit_price': price})
            line.lead_id._esg_link_boq_rate_to_requirements(line)

    @api.onchange('component_line_ids')
    def _onchange_component_line_ids_sync_rate(self):
        for line in self:
            line.unit_cost = sum(line.component_line_ids.mapped('cost_subtotal'))
            line.unit_price = sum(line.component_line_ids.mapped('price_subtotal'))

    @api.depends('margin_percent', 'margin_min_percent', 'price_total',
                 'cost_total', 'esg_charge_rule')
    def _compute_below_margin_min(self):
        for line in self:
            # A pass-through recovery carries no margin by design, so it must not
            # be reported as a pricing exception or trigger a margin approval.
            # A line that sells for nothing while costing something is the
            # one case most worth flagging, and it was the one case the old
            # test skipped: price_total > 0 was required before anything was
            # checked, so giving the work away read as "OK".
            giving_away = line.price_total <= 0 and line.cost_total > 0
            line.below_margin_min = (
                line.esg_charge_rule != 'pass_through'
                and (giving_away
                     or (bool(line.margin_min_percent) and line.price_total > 0
                         and line.margin_percent < line.margin_min_percent)))
            line.status = 'below_min' if line.below_margin_min else 'ok'

    @api.depends('margin_percent', 'margin_min_percent', 'margin_max_percent')
    def _compute_margin_policy_state(self):
        for line in self:
            if line.margin_min_percent and line.margin_percent < line.margin_min_percent:
                line.margin_policy_state = 'below'
            elif line.margin_max_percent and line.margin_percent > line.margin_max_percent:
                line.margin_policy_state = 'above'
            elif line.margin_min_percent or line.margin_max_percent:
                line.margin_policy_state = 'within'
            else:
                line.margin_policy_state = 'na'

    @api.depends('product_id', 'product_id.lst_price', 'company_id', 'lead_id.manpower_requirement_ids.esg_use_boq_rate',
                 'lead_id.manpower_requirement_ids.esg_boq_line_id',
                 'lead_id.esg_service_requirement_ids.esg_use_boq_rate',
                 'lead_id.esg_service_requirement_ids.esg_boq_line_id')
    def _compute_rate_applied_to_requirement(self):
        for line in self:
            manpower = line.lead_id.manpower_requirement_ids.filtered(
                lambda row: row.product_id == line.product_id and row.esg_boq_line_id == line)
            service = line.lead_id.esg_service_requirement_ids.filtered(
                lambda row: row.product_id == line.product_id and row.esg_boq_line_id == line)
            line.esg_rate_applied_to_requirement = (
                any(manpower.mapped('esg_use_boq_rate')) or any(service.mapped('esg_use_boq_rate'))
            )
            company = line.company_id or line.env.company
            line.esg_manual_requirement_rate = line.product_id.with_company(company).lst_price if line.product_id else 0.0

    @api.depends('product_id', 'quantity', 'product_uom_id', 'lead_id.working_days_per_month',
                 'lead_id.manpower_requirement_ids.quantity', 'lead_id.manpower_requirement_ids.billing_basis',
                 'lead_id.manpower_requirement_ids.minimum_billable_hours',
                 'lead_id.manpower_requirement_ids.product_uom_id',
                 'lead_id.manpower_requirement_ids.product_id',
                 'lead_id.esg_service_requirement_ids.quantity', 'lead_id.esg_service_requirement_ids.product_uom_id',
                 'lead_id.esg_service_requirement_ids.product_id')
    def _compute_billable_quantity_label(self):
        for line in self:
            manpower = line.lead_id.manpower_requirement_ids.filtered(lambda row: row.product_id == line.product_id)
            if manpower:
                quantity = sum(
                    row.quantity
                    * (line.lead_id.working_days_per_month if row.billing_basis in ('hour', 'day') else 1.0)
                    * (row.minimum_billable_hours if row.billing_basis == 'hour' else 1.0)
                    for row in manpower
                )
                uom = manpower[0].product_uom_id.display_name or line.product_uom_id.display_name
                line.esg_billable_quantity_label = _('%(qty)s %(uom)s / month', qty=quantity, uom=uom or '')
                continue
            services = line.lead_id.esg_service_requirement_ids.filtered(lambda row: row.product_id == line.product_id)
            if services:
                quantity = sum(services.mapped('quantity'))
                uom = services[0].product_uom_id.display_name or line.product_uom_id.display_name
            else:
                quantity = line.quantity
                uom = line.product_uom_id.display_name
            line.esg_billable_quantity_label = _('%(qty)s %(uom)s', qty=quantity, uom=uom or '')

    @api.onchange('product_id')
    def _onchange_product_id(self):
        if self.product_id:
            self.description = self.product_id.description_sale or self.product_id.display_name
            self.product_uom_id = self.product_id.uom_id
            pricing = self.product_id.product_tmpl_id._esg_boq_pricing_defaults(
                self.company_id or self.env.company)
            self.unit_cost = pricing['unit_cost']
            self.unit_price = pricing['unit_price']
            for field, value in self.product_id.product_tmpl_id._esg_charge_defaults().items():
                self[field] = value
            # Selecting a service on the calculator brings its reusable
            # product-master BOQ into the internal breakdown immediately.
            self.component_line_ids = [Command.clear()] + [
                Command.create({
                    'sequence': bom_line.sequence,
                    'component_id': bom_line.component_id.id,
                    'description': bom_line.component_id.display_name,
                    'source_type': bom_line.esg_source_type,
                    'vendor_id': bom_line.esg_vendor_id.id,
                    'cost_basis': dict(bom_line._fields['esg_price_type'].selection).get(bom_line.esg_price_type, ''),
                    'valid_until': bom_line.esg_valid_until,
                    'quantity': bom_line.quantity,
                    'product_uom_id': bom_line.product_uom_id.id,
                    'unit_cost': bom_line.unit_cost,
                    'markup_percent': bom_line.esg_markup_percent,
                    'unit_price': bom_line.unit_price,
                })
                for bom_line in self.product_id.product_tmpl_id.esg_bom_line_ids
            ]

    def action_load_bom_from_product(self):
        """(Re)load the cost-component breakdown from the product's Service BOM."""
        for line in self:
            if not line.product_id:
                raise ValidationError(_('Select a Service Product before loading its BOM.'))
            line.check_access('write')
            line = line.with_context(esg_boq_skip_rate_sync=True)
            line.component_line_ids.unlink()
            line.component_line_ids = [
                Command.create({
                    'sequence': bom_line.sequence,
                    'component_id': bom_line.component_id.id,
                    'description': bom_line.component_id.display_name,
                    'source_type': bom_line.esg_source_type,
                    'vendor_id': bom_line.esg_vendor_id.id,
                    'cost_basis': dict(bom_line._fields['esg_price_type'].selection).get(bom_line.esg_price_type, ''),
                    'valid_until': bom_line.esg_valid_until,
                    'quantity': bom_line.quantity,
                    'product_uom_id': bom_line.product_uom_id.id,
                    'unit_cost': bom_line.unit_cost,
                    'markup_percent': bom_line.esg_markup_percent,
                    'unit_price': bom_line.unit_price,
                })
                for bom_line in line.product_id.product_tmpl_id.esg_bom_line_ids
            ]

    def action_apply_components_to_rate(self):
        """Pull the cost-component totals into the line's editable Unit Cost / Unit Price."""
        for line in self:
            line.check_access('write')
            line.unit_cost = line.component_cost_total
            line.unit_price = line.component_price_total

    def action_apply_rate_to_requirement(self):
        """Apply the calculator's unit rate to matching requirement/quotation lines."""
        for line in self:
            line.check_access('write')
            if not line.product_id:
                raise ValidationError(_('Select a service product before applying its rate.'))
            manpower = line.lead_id.manpower_requirement_ids.filtered(lambda row: row.product_id == line.product_id)
            services = line.lead_id.esg_service_requirement_ids.filtered(lambda row: row.product_id == line.product_id)
            if not manpower and not services:
                raise ValidationError(_('Add this service to Service Required before applying its rate.'))
            values = {'esg_boq_line_id': line.id, 'esg_use_boq_rate': True}
            manpower.write(values)
            services.write(values)
        return True

    def action_use_manual_requirement_rate(self):
        for line in self:
            line.check_access('write')
            line.lead_id.manpower_requirement_ids.filtered(
                lambda row: row.product_id == line.product_id and row.esg_boq_line_id == line
            ).write({'esg_use_boq_rate': False})
            line.lead_id.esg_service_requirement_ids.filtered(
                lambda row: row.product_id == line.product_id and row.esg_boq_line_id == line
            ).write({'esg_use_boq_rate': False})
        return True

    def write(self, vals):
        if 'quantity' in vals and not self.env.context.get('esg_boq_sync'):
            vals = dict(vals, esg_quantity_manual=True)
        return super().write(vals)

    def action_apply_markup_to_components(self):
        for line in self:
            line.check_access('write')
            # Read the markup once: writing a component re-enters the rate
            # sync, so reading line.markup_percent inside the loop applied a
            # different figure to each component.
            markup = line.markup_percent
            line.component_line_ids.write({'markup_percent': markup})
            line.component_line_ids.action_apply_markup()
            line.action_apply_components_to_rate()

    @api.depends('lead_id.esg_boq_selected_service_line_id',
                 'lead_id.esg_boq_available_product_ids', 'product_id')
    def _compute_esg_costing_flags(self):
        for line in self:
            lead = line.lead_id
            line.esg_is_selected = lead.esg_boq_selected_service_line_id == line
            line.esg_can_be_costed = bool(
                line.product_id and line.product_id in lead.esg_boq_available_product_ids)

    def action_esg_open_boq(self):
        """Open this service's BOQ in the panel below the summary.

        The artifact's instruction on this screen is "click a row above to open
        its BOM". Selecting from a dropdown and then scrolling to find the
        component list is three actions and a hunt for the same result, so the
        row itself carries the control.
        """
        self.ensure_one()
        if not self.esg_can_be_costed:
            raise UserError(_(
                'This service is no longer on a Service Required line, so it '
                'cannot be costed here. Add it back under Service Required, or '
                'remove this BOQ row.'))
        self.lead_id.esg_boq_selected_service_line_id = self
        return False

    def action_open_boq_detail(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('BOQ Line – Cost Breakdown'),
            'res_model': 'esg.boq.line',
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(self.env.ref('custom_crm_sales.esg_boq_line_form').id, 'form')],
            'target': 'new',
        }

    def action_clear_components(self):
        """"Clear - build ad hoc": drop the loaded BOM and start from a blank breakdown."""
        for line in self:
            line.check_access('write')
            line.component_line_ids.unlink()

    def action_save_as_product_rate(self):
        """Write this deal's cost-component breakdown, and its unit selling price, back onto
        the product (Service BOM + list price). Odoo's pricelist/requirement-line pipeline
        remains authoritative for quotation pricing; this is how a BOQ changes what it charges.
        """
        if not self.env.user.has_group('sales_team.group_sale_manager'):
            raise AccessError(_('Only a Sales Manager can save a BOQ breakdown back to the product rate.'))
        for line in self:
            if not line.product_id:
                raise ValidationError(_('Select a Service Product before saving a product rate.'))
            product_tmpl = line.product_id.product_tmpl_id
            product_tmpl.esg_bom_line_ids.unlink()
            product_tmpl.esg_bom_line_ids = [
                Command.create({
                    'sequence': component.sequence,
                    'component_id': component.component_id.id,
                    'product_uom_id': component.product_uom_id.id,
                    'quantity': component.quantity,
                    'unit_cost': component.unit_cost,
                    'unit_price': component.unit_price,
                    'esg_source_type': component.source_type,
                    'esg_vendor_id': component.vendor_id.id,
                    'esg_price_type': 'dynamic' if (component.cost_basis or '').lower().startswith('dynamic') else 'fixed',
                    'esg_markup_percent': component.markup_percent,
                    'esg_valid_until': component.valid_until,
                })
                for component in line.component_line_ids.filtered('component_id')
            ]
            # With a BOM behind it, the product's rate is built from that BOM
            # -- components, then overhead, then markup. Assigning this deal's
            # own rate here was writing a figure the BOM sync then recomputed,
            # so the line read as if a deal could set the product's master
            # price and did not. Without components there is nothing to build
            # from, so the rate typed on the line is what the product gets.
            if not line.component_line_ids.filtered('component_id'):
                if line.unit_price:
                    product_tmpl.list_price = line.unit_price
            # standard_price is not built from the BOM -- the BOM's cost lives
            # in esg_total_cost_with_overhead -- so nothing recomputes it and
            # the deal's cost is the best thing the product has to go on.
            if line.unit_cost:
                product_tmpl.standard_price = line.unit_cost

    @api.constrains('quantity', 'unit_cost', 'unit_price', 'product_id', 'lead_id')
    def _check_boq_values(self):
        for line in self:
            if line.quantity <= 0:
                raise ValidationError(_('BOQ quantity must be greater than zero.'))
            if line.unit_cost < 0 or line.unit_price < 0:
                raise ValidationError(_('BOQ cost and selling price cannot be negative.'))
            if line.product_id and (line.product_id.type != 'service' or not line.product_id.sale_ok):
                raise ValidationError(_('Choose a saleable service product for a BOQ line.'))

    def _check_access(self, operation):
        result = super()._check_access(operation)
        if result or self.env.su or not self:
            return result
        access_operation = 'read' if operation == 'read' else 'write'
        inaccessible = self.sudo().filtered(
            lambda line: not line.lead_id.with_env(self.env).has_access(access_operation)
        ).with_env(self.env)
        if inaccessible:
            return inaccessible, lambda: AccessError(
                _('You cannot access BOQ lines for this CRM opportunity.')
            )
        return None

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            lead_id = vals.get('lead_id') or self.env.context.get('default_lead_id')
            if lead_id:
                self.env['crm.lead'].browse(lead_id).check_access('write')
        return super().create(vals_list)

    def write(self, values):
        if values.get('lead_id'):
            self.env['crm.lead'].browse(values['lead_id']).check_access('write')
        return super().write(values)

    def action_esg_pick_vendor_price(self):
        """Price this line from a vendor's existing price list."""
        self.ensure_one()
        self.check_access('write')
        if not self.product_id:
            raise ValidationError(_(
                'Choose the service item first: vendor prices are held per item.'))
        wizard = self.env['esg.vendor.price.pick'].create({
            'boq_line_id': self.id,
        })
        return {
            'type': 'ir.actions.act_window', 'name': _('Compare Vendors'),
            'res_model': 'esg.vendor.price.pick', 'res_id': wizard.id,
            'view_mode': 'form', 'target': 'new',
        }

    def action_esg_request_vendor_quote(self):
        """No price on file for this item: ask the vendors for one.

        Mirrors the component-level RFQ so a line priced directly - with no
        components under it - can still be sent out for quotes.
        """
        self.ensure_one()
        self.check_access('write')
        if not self.product_id:
            raise ValidationError(_('Select a service item before requesting a vendor quote.'))
        lead = self.lead_id
        rfq = self.env['esg.crm.vendor.rfq'].search([
            ('lead_id', '=', lead.id), ('component_id', '=', self.product_id.id),
            ('state', '!=', 'applied'),
        ], limit=1)
        if not rfq:
            rfq = self.env['esg.crm.vendor.rfq'].create({
                'lead_id': lead.id, 'component_id': self.product_id.id,
                'quantity': self.quantity,
                'product_uom_id': (self.product_uom_id or self.product_id.uom_id).id,
            })
        return {
            'type': 'ir.actions.act_window', 'name': _('Vendor Quote'),
            'res_model': 'esg.crm.vendor.rfq', 'res_id': rfq.id, 'view_mode': 'form',
            'views': [(self.env.ref('custom_crm_sales.esg_crm_vendor_rfq_form').id, 'form')],
            'target': 'new',
        }

    def action_esg_convert_quoted_rate(self):
        """Fill the unit cost from the quoted rate, converted to company currency.

        Freight is quoted per booking, often in USD, and valid only for that
        shipment. Keeping both the quoted figure and the converted cost means
        the quotation can be re-checked against the carrier's own paperwork.
        """
        for line in self:
            if not line.esg_source_currency_id or not line.esg_source_unit_cost:
                raise UserError(_('Enter the quoted currency and rate first.'))
            company = line.company_id or self.env.company
            date = line.esg_source_rate_date or fields.Date.context_today(line)
            line.unit_cost = line.esg_source_currency_id._convert(
                line.esg_source_unit_cost, company.currency_id, company, date)
            line.esg_source_rate_date = date
        return True




