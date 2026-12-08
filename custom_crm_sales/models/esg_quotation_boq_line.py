# -*- coding: utf-8 -*-
# Part of custom_crm_sales. See LICENSE file for full copyright and licensing details.
from odoo import _, api, fields, models, Command
from odoo.exceptions import AccessError, ValidationError
from .esg_boq_line import _esg_price_for_target_margin


class EsgQuotationBoqLine(models.Model):
    """The quotation's own BOQ & margin calculator - copied from the opportunity's BOQ at
    quotation creation time, then live-editable on the quotation itself (same cost-component
    breakdown, Load/Reset BOM, Apply to Rate, Save as Product Rate as the opportunity's BOQ),
    matching the manager artifact's "BOQ & margin calculator" tab on the quotation. The BOQ
    stays an internal, never-printed margin tool; it does not generate order lines directly -
    Odoo's pricelist / requirement-line pipeline remains the source of what is actually quoted.
    """

    _name = 'esg.quotation.boq.line'
    _description = 'Quotation BOQ & Margin Line'
    _order = 'sequence, id'
    _check_company_auto = True

    order_id = fields.Many2one('sale.order', required=True, ondelete='cascade', index=True, check_company=True)
    company_id = fields.Many2one(related='order_id.company_id', store=True)
    currency_id = fields.Many2one(related='order_id.currency_id', readonly=True)
    sequence = fields.Integer(default=10)
    product_id = fields.Many2one(
        'product.product', string='Service Product',
        domain=[('type', '=', 'service'), ('sale_ok', '=', True)], check_company=True, ondelete='restrict',
    )
    description = fields.Char()
    quantity = fields.Float(string='Quantity', default=1.0, required=True, digits='Product Unit of Measure')
    esg_billable_quantity_label = fields.Char(string='Billable Quantity', compute='_compute_billable_quantity_label')
    product_uom_id = fields.Many2one('uom.uom', string='Unit of Measure', ondelete='restrict')
    unit_cost = fields.Monetary(string='Unit Cost', currency_field='currency_id', default=0.0)
    unit_price = fields.Monetary(string='Unit Selling Price', currency_field='currency_id', default=0.0)
    cost_total = fields.Monetary(string='Total Cost', currency_field='currency_id', compute='_compute_amounts', store=True)
    price_total = fields.Monetary(string='Total Selling Price', currency_field='currency_id', compute='_compute_amounts', store=True)
    esg_margin = fields.Monetary(string='Margin', currency_field='currency_id', compute='_compute_amounts', store=True)
    margin_percent = fields.Float(
        string='Margin %', compute='_compute_margin_percent', inverse='_inverse_margin_percent',
        store=True, readonly=False, digits=(16, 2),
        help='Enter a target margin to calculate the unit selling price. The rate can also be edited directly.',
    )
    is_bundle = fields.Boolean(
        string='Present as One Bundle Line', default=True,
        help='The main service product is customer-facing; the service BOM components remain internal in all presentation modes.',
    )

    component_line_ids = fields.One2many(
        'esg.quotation.boq.component.line', 'boq_line_id', string='Cost Components', copy=True,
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

    service_type_id = fields.Many2one(related='order_id.esg_service_type_id', readonly=True)
    margin_min_percent = fields.Float(related='service_type_id.margin_min_percent', readonly=True)
    # -- Charge-master pricing rules carried over from the opportunity BOQ ----
    esg_charge_rule = fields.Selection(
        [('standard', 'Rate x quantity'),
         ('minimum_charge', 'Rate x quantity, with a minimum charge'),
         ('pass_through', 'Pass-through at actual (no markup)')],
        string='Charge Rule', default='standard', required=True,
    )
    esg_minimum_charge = fields.Monetary(string='Minimum Charge', currency_field='currency_id')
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
        string='Minimum Applied', compute='_compute_amounts', store=True)
    esg_source_currency_id = fields.Many2one('res.currency', string='Quoted In')
    esg_source_unit_cost = fields.Monetary(
        string='Quoted Unit Cost', currency_field='esg_source_currency_id')
    esg_source_rate_date = fields.Date(string='Rate Date')

    below_margin_min = fields.Boolean(string='Below Minimum Margin', compute='_compute_below_margin_min', store=True)
    status = fields.Selection(
        [('ok', 'OK'), ('below_min', 'Below Minimum')],
        string='Status', compute='_compute_below_margin_min', store=True,
    )

    @api.depends(
        'product_id', 'quantity', 'product_uom_id', 'order_id.esg_working_days_per_month',
        'order_id.esg_manpower_requirement_ids.product_id',
        'order_id.esg_manpower_requirement_ids.quantity',
        'order_id.esg_manpower_requirement_ids.billing_basis',
        'order_id.esg_manpower_requirement_ids.minimum_billable_hours',
        'order_id.esg_manpower_requirement_ids.product_uom_id',
    )
    def _compute_billable_quantity_label(self):
        for line in self:
            rows = line.order_id.esg_manpower_requirement_ids.filtered(
                lambda row: row.product_id == line.product_id
            )
            if rows:
                days = line.order_id.esg_working_days_per_month or 0.0
                quantity = sum(
                    row.quantity
                    * (days if row.billing_basis in ('hour', 'day') else 1.0)
                    * (row.minimum_billable_hours if row.billing_basis == 'hour' else 1.0)
                    for row in rows
                )
                uom = rows[0].product_uom_id.display_name or line.product_uom_id.display_name
                line.esg_billable_quantity_label = _('%(qty)s %(uom)s / month', qty=quantity, uom=uom or '')
            else:
                line.esg_billable_quantity_label = _('%(qty)s %(uom)s', qty=line.quantity, uom=line.product_uom_id.display_name or '')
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
                calculated = line.cost_total
            # Then the value floor, on top of whatever the quantity floor gave.
            minimum = line.esg_minimum_charge if line.esg_charge_rule == 'minimum_charge' else 0.0
            line.esg_minimum_applied = bool(minimum and minimum > calculated)
            line.price_total = max(calculated, minimum)
            line.esg_margin = line.price_total - line.cost_total

    @api.depends('price_total', 'cost_total')
    def _compute_margin_percent(self):
        for line in self:
            line.margin_percent = (
                (line.price_total - line.cost_total) / line.price_total * 100.0
                if line.price_total else 0.0
            )

    def _inverse_margin_percent(self):
        for line in self:
            price = _esg_price_for_target_margin(
                line.unit_cost, line.quantity, line.margin_percent,
                line.esg_charge_rule, line.esg_minimum_quantity,
            )
            if price is not None:
                line.unit_price = price
        # Report the achieved margin if a charge floor overrides the target.
        self._compute_amounts()
        self._compute_margin_percent()

    @api.depends('component_line_ids.cost_subtotal', 'component_line_ids.price_subtotal')
    def _compute_component_totals(self):
        for line in self:
            line.component_cost_total = sum(line.component_line_ids.mapped('cost_subtotal'))
            line.component_price_total = sum(line.component_line_ids.mapped('price_subtotal'))

    @api.onchange('component_line_ids')
    def _onchange_component_line_ids_sync_rate(self):
        for line in self:
            line.unit_cost = sum(line.component_line_ids.mapped('cost_subtotal'))
            line.unit_price = sum(line.component_line_ids.mapped('price_subtotal'))

    @api.depends('margin_percent', 'margin_min_percent', 'price_total',
                 'cost_total', 'esg_charge_rule')
    def _compute_below_margin_min(self):
        for line in self:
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

    @api.onchange('product_id')
    def _onchange_product_id(self):
        if self.product_id:
            self.description = self.product_id.description_sale or self.product_id.display_name
            self.product_uom_id = self.product_id.uom_id
            pricing = self.product_id.product_tmpl_id._esg_boq_pricing_defaults(
                self.company_id or self.env.company)
            self.unit_cost = pricing['unit_cost']
            self.unit_price = pricing['unit_price']
            for field_name, value in self.product_id.product_tmpl_id._esg_charge_defaults().items():
                self[field_name] = value
            # Match the opportunity calculator: a selected service immediately
            # brings its reusable product-master BOQ into the internal detail.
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

    def action_apply_markup_to_components(self):
        for line in self:
            line.check_access('write')
            for component in line.component_line_ids:
                component.markup_percent = line.markup_percent
            line.component_line_ids.action_apply_markup()

    def action_apply_rate_to_quote_lines(self):
        """Apply this calculator's rate to the matching native, draft quote lines."""
        for line in self:
            order = line.order_id
            order.check_access('write')
            if order.state not in ('draft', 'sent'):
                raise ValidationError(_('The BOQ rate can only be applied while the quotation is unconfirmed.'))
            if order.esg_present_service_lines_as_bundle:
                raise ValidationError(_('This quotation uses one bundle line. Set the bundle rate on the quotation order line instead.'))
            if not line.product_id:
                raise ValidationError(_('Select a service product before applying its rate to the quotation.'))
            order_lines = order.order_line.filtered(
                lambda row: not row.display_type
                and not row.esg_is_standalone_service
                and row.product_id == line.product_id
                and (row.esg_requirement_id or row.esg_service_requirement_id)
            )
            if not order_lines:
                raise ValidationError(_('There are no matching generated requirement lines on this quotation.'))
            company = order.company_id or self.env.company
            rate = company.currency_id._convert(
                line.unit_price * (order.esg_deal_rate_factor or 1.0),
                order.currency_id, company, fields.Date.context_today(order),
            )
            order_lines.write({'price_unit': rate, 'technical_price_unit': rate})
        return True
    def action_open_boq_detail(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('BOQ Line – Cost Breakdown'),
            'res_model': 'esg.quotation.boq.line',
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(self.env.ref('custom_crm_sales.esg_quotation_boq_line_form').id, 'form')],
            'target': 'new',
        }

    def action_clear_components(self):
        """"Clear - build ad hoc": drop the loaded BOM and start from a blank breakdown."""
        for line in self:
            line.check_access('write')
            line.component_line_ids.unlink()

    def action_save_as_product_rate(self):
        """Write this quotation's cost-component breakdown, and its unit selling price, back
        onto the product (Service BOM + list price), same as the opportunity BOQ's action.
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
            if line.unit_price:
                product_tmpl.list_price = line.unit_price
            if line.unit_cost:
                product_tmpl.standard_price = line.unit_cost

    @api.constrains('quantity', 'unit_cost', 'unit_price', 'product_id', 'order_id')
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
            lambda line: not line.order_id.with_env(self.env).has_access(access_operation)
        ).with_env(self.env)
        if inaccessible:
            return inaccessible, lambda: AccessError(_('You cannot access the BOQ of this quotation.'))
        return None

    @api.model_create_multi
    def create(self, vals_list):
        ids = {vals.get('order_id') or self.env.context.get('default_order_id') for vals in vals_list}
        self.env['sale.order'].browse([i for i in ids if i]).check_access('write')
        return super().create(vals_list)

    def write(self, vals):
        if vals.get('order_id'):
            self.env['sale.order'].browse(vals['order_id']).check_access('write')
        result = super().write(vals)
        if {'unit_price', 'unit_cost'} & vals.keys() and not self.env.context.get('esg_boq_component_sync'):
            for line in self:
                line.order_id._esg_sync_boq_rate_to_order_lines(line)
        return result

    def _esg_sync_rates_from_components(self):
        """Make component edits the source of truth for this quotation's service rate."""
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
            components = line.component_line_ids
            cost = sum(components.mapped('cost_subtotal'))
            price = sum(components.mapped('price_subtotal'))
            # Markup % is an input, not a derivation -- same reasoning as on
            # the opportunity side: deriving it back from cost and price is
            # what made a markup of 30 arrive here as the BOM's own 42.11.
            line.with_context(esg_boq_component_sync=True).write(
                {'unit_cost': cost, 'unit_price': price})
            line.order_id._esg_sync_boq_rate_to_order_lines(line)


class EsgQuotationBoqComponentLine(models.Model):
    """The cost-component breakdown of one quotation BOQ line - mirrors esg.boq.component.line
    on the opportunity side, scoped to the quotation instead.
    """

    _name = 'esg.quotation.boq.component.line'
    _description = 'Quotation BOQ Cost Component'
    _order = 'boq_line_id, sequence, id'

    boq_line_id = fields.Many2one(
        'esg.quotation.boq.line', string='BOQ Line', required=True, ondelete='cascade', index=True,
    )
    order_id = fields.Many2one(related='boq_line_id.order_id', store=True, readonly=True)
    currency_id = fields.Many2one(related='boq_line_id.currency_id', readonly=True)
    sequence = fields.Integer(default=10)
    component_id = fields.Many2one('product.product', string='Component', ondelete='restrict')
    esg_billable_quantity_label = fields.Char(string='Billable Quantity', compute='_compute_billable_quantity_label')
    product_uom_id = fields.Many2one('uom.uom', string='Unit of Measure', ondelete='restrict')
    description = fields.Char()
    source_type = fields.Selection(
        [('internal', 'Internal'), ('vendor', 'Vendor')], string='Source', default='internal',
    )
    vendor_id = fields.Many2one('res.partner', string='Vendor', domain=[('supplier_rank', '>', 0)])
    cost_basis = fields.Char(string='Cost Basis')
    valid_until = fields.Date(string='Valid Until')
    is_expired = fields.Boolean(compute='_compute_is_expired')
    quantity = fields.Float(string='Qty', default=1.0, required=True)
    unit_cost = fields.Monetary(string='Unit Cost', currency_field='currency_id')
    markup_percent = fields.Float(string='Markup %', digits=(16, 2))
    unit_price = fields.Monetary(string='Unit Price', currency_field='currency_id')
    cost_subtotal = fields.Monetary(string='Cost Subtotal', currency_field='currency_id', compute='_compute_subtotals', store=True)
    price_subtotal = fields.Monetary(string='Price Subtotal', currency_field='currency_id', compute='_compute_subtotals', store=True)
    rfq_requested = fields.Boolean(string='RFQ Requested')

    @api.depends('valid_until')
    def _compute_is_expired(self):
        today = fields.Date.context_today(self)
        for line in self:
            line.is_expired = bool(line.valid_until) and line.valid_until < today

    @api.depends('quantity', 'unit_cost', 'unit_price')
    def _compute_subtotals(self):
        for line in self:
            line.cost_subtotal = line.quantity * line.unit_cost
            line.price_subtotal = line.quantity * line.unit_price

    @api.onchange('component_id')
    def _onchange_component_id(self):
        if self.component_id:
            self.description = self.component_id.display_name
            self.product_uom_id = self.component_id.uom_id
            self.unit_cost = self.component_id.standard_price
            self.unit_price = self.component_id.list_price
            supplier = self.component_id.seller_ids[:1]
            if supplier:
                self.source_type = 'vendor'
                self.vendor_id = supplier.partner_id
                self.unit_cost = supplier.price
                self.valid_until = supplier.date_end
            else:
                self.source_type = 'internal'
                self.vendor_id = False
                self.valid_until = False

    def action_apply_markup(self):
        for line in self:
            line.unit_price = line.unit_cost * (1 + line.markup_percent / 100.0)

    @api.constrains('quantity', 'unit_cost', 'unit_price')
    def _check_component_values(self):
        for line in self:
            if line.quantity <= 0:
                raise ValidationError(_('BOQ cost component quantity must be greater than zero.'))
            if line.unit_cost < 0 or line.unit_price < 0:
                raise ValidationError(_('BOQ cost component cost and price cannot be negative.'))

    def _check_access(self, operation):
        result = super()._check_access(operation)
        if result or self.env.su or not self:
            return result
        access_operation = 'read' if operation == 'read' else 'write'
        inaccessible = self.sudo().filtered(
            lambda line: not line.boq_line_id.order_id.with_env(self.env).has_access(access_operation)
        ).with_env(self.env)
        if inaccessible:
            return inaccessible, lambda: AccessError(_('You cannot access BOQ cost components for this quotation.'))
        return None

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            boq_line_id = vals.get('boq_line_id') or self.env.context.get('default_boq_line_id')
            if boq_line_id:
                parent = self.env['esg.quotation.boq.line'].browse(boq_line_id)
                parent.order_id.check_access('write')
                vals.setdefault('boq_line_id', parent.id)
            if 'unit_price' not in vals and ('unit_cost' in vals or 'markup_percent' in vals):
                vals['unit_price'] = vals.get('unit_cost', 0.0) * (1.0 + vals.get('markup_percent', 0.0) / 100.0)
        records = super().create(vals_list)
        records.mapped('boq_line_id')._esg_sync_rates_from_components()
        return records

    def write(self, values):
        if values.get('boq_line_id'):
            self.env['esg.quotation.boq.line'].browse(values['boq_line_id']).order_id.check_access('write')
        parents = self.mapped('boq_line_id')
        if values.get('boq_line_id'):
            parents |= self.env['esg.quotation.boq.line'].browse(values['boq_line_id'])
        values = dict(values)
        if {'unit_cost', 'markup_percent'} & values.keys() and 'unit_price' not in values:
            for component in self:
                cost = values.get('unit_cost', component.unit_cost)
                markup = values.get('markup_percent', component.markup_percent)
                super(EsgQuotationBoqComponentLine, component).write(
                    dict(values, unit_price=cost * (1.0 + markup / 100.0))
                )
            parents._esg_sync_rates_from_components()
            return True
        if 'unit_price' in values and 'unit_cost' not in values and 'markup_percent' not in values:
            for component in self:
                if component.unit_cost:
                    super(EsgQuotationBoqComponentLine, component).write(
                        dict(values, markup_percent=(values['unit_price'] / component.unit_cost - 1.0) * 100.0)
                    )
                else:
                    super(EsgQuotationBoqComponentLine, component).write(values)
            parents._esg_sync_rates_from_components()
            return True
        result = super().write(values)
        parents._esg_sync_rates_from_components()
        return result

    def unlink(self):
        parents = self.mapped('boq_line_id')
        result = super().unlink()
        parents._esg_sync_rates_from_components()
        return result





