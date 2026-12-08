from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from .crm_lead import RESPONSIBILITY_SELECTION

class SaleOrder(models.Model):
    _inherit = 'sale.order'
    esg_service_type = fields.Selection([('manpower', 'Manpower Services'), ('hr_outsourcing', 'HR Outsourcing'), ('payroll', 'Payroll Management'), ('recruitment', 'Recruitment'), ('interim', 'Interim Management'), ('other', 'Other Services')], string='Service Type')
    esg_contract_period = fields.Selection([('short_term', 'Short-term'), ('long_term', 'Long-term'), ('other', 'Other')], string='Contract Period')
    esg_expected_start_date = fields.Date(string='Expected Start Date')
    esg_duration = fields.Float(string='Duration')
    esg_duration_unit = fields.Selection([('days','Days'),('weeks','Weeks'),('months','Months'),('years','Years')], string='Duration Unit')
    esg_duration_extendable = fields.Boolean(string='Extendable Contract')
    esg_site_location = fields.Char(string='Site / Location')
    esg_working_hours_shift = fields.Char(string='Working Hours / Shift')
    esg_supplies_manpower = fields.Boolean(
        string='Manpower Supply Terms Apply', compute='_compute_esg_supplies_manpower',
        help='The working-days, Ramadan and accommodation/transport/food terms '
             'are terms of a manpower-supply contract. They are hidden on an '
             'order that delivers a service with our own crews, where they have '
             'no meaning.')

    @api.depends('esg_manpower_requirement_ids', 'esg_service_type_id')
    def _compute_esg_supplies_manpower(self):
        for order in self:
            order.esg_supplies_manpower = bool(
                order.esg_manpower_requirement_ids
                or order.esg_service_type_id.service_line.code == 'manpower')

    esg_working_days_per_month = fields.Float(string='Working Days / Month')
    esg_working_days_confirmed = fields.Boolean(string='Working Days Confirmed')
    esg_ramadan_worked_hours = fields.Float(string='Ramadan Worked Hours / Day')
    esg_ramadan_billed_hours = fields.Float(string='Ramadan Billed Hours / Day')
    esg_documents_certifications = fields.Text(string='Documents / Certifications')
    esg_pass_requirements = fields.Char(string='Pass Requirements')
    esg_other_requirements = fields.Char(string='Other Requirements')
    esg_enquiry_reference = fields.Char(string='Enquiry Reference')
    # Shipment-level values for the logistics customer offer. These are deliberately
    # stored per quotation; the portal reads every value from this sale order.
    esg_logistics_carrier_line = fields.Char(string='Freight Forwarder / Carrier Line')
    esg_logistics_service = fields.Char(string='Logistics Service')
    esg_logistics_commodity = fields.Char(string='Commodity')
    esg_logistics_transport_mode = fields.Char(string='Transport Mode')
    esg_logistics_shipment_type = fields.Char(string='Shipment Type')
    esg_logistics_volume = fields.Float(string='Estimated Volume')
    esg_logistics_volume_uom = fields.Char(string='Volume Unit', default='CBM')
    esg_logistics_gross_weight = fields.Float(string='Gross Shipment Weight')
    esg_logistics_weight_uom = fields.Char(string='Weight Unit', default='KG')
    esg_logistics_chargeable_weight = fields.Float(string='Chargeable Weight')
    esg_logistics_chargeable_weight_uom = fields.Char(string='Chargeable Weight Unit', default='KG')
    esg_logistics_package_count = fields.Integer(string='Number of Packages')
    esg_logistics_origin_address = fields.Text(string='Origin Address')
    esg_logistics_destination_address = fields.Text(string='Destination Address')
    esg_logistics_port_of_exit = fields.Char(string='Port of Exit')
    esg_logistics_port_of_entry = fields.Char(string='Port of Entry')
    esg_logistics_transit_time = fields.Char(string='Estimated Transit Time')
    esg_logistics_collection_from = fields.Text(string='Collection From')
    esg_logistics_delivery_to = fields.Text(string='Delivery To')
    esg_logistics_incoterms = fields.Char(string='Incoterms')
    # Shipping PDA details exist before a job is opened; job linkage may be
    # added after acceptance and is used as a fallback only in the report.
    esg_shipping_vessel_name = fields.Char(string='Vessel Name')
    esg_shipping_attention = fields.Char(string='Shipping Attention')
    esg_shipping_port = fields.Char(string='Port / Country')
    esg_shipping_operation = fields.Char(string='Vessel Operation / Cargo')
    esg_shipping_duration = fields.Char(string='Estimated Days / Hours')
    esg_shipping_gt = fields.Float(string='Gross Tonnage (GT)', digits=(16, 2))
    esg_shipping_nt = fields.Float(string='Net Tonnage (NT)', digits=(16, 2))
    esg_shipping_loa = fields.Float(string='Length Overall (m)', digits=(16, 2))
    esg_shipping_arrival_date = fields.Date(string='Estimated Arrival Date')
    esg_shipping_departure_date = fields.Date(string='Estimated Departure Date')
    esg_shipping_proforma_date = fields.Date(string='Pro Forma Date')
    esg_shipping_usd_rate = fields.Float(
        string='AED per USD (PDA rate)', digits=(16, 6),
        help='Optional agreed PDA conversion rate. Leave zero to use the Odoo currency rate on the quotation date.',
    )
    esg_shipping_pda_note = fields.Text(string='Voyage-specific PDA Notes')
    esg_accommodation_responsibility = fields.Selection(RESPONSIBILITY_SELECTION, string='Accommodation Responsibility')
    esg_transport_responsibility = fields.Selection(RESPONSIBILITY_SELECTION, string='Transport Responsibility')
    esg_food_responsibility = fields.Selection(RESPONSIBILITY_SELECTION, string='Food Responsibility')

    esg_service_product_ids = fields.Many2many('product.template', string='Services Required')
    esg_assignment_status = fields.Selection([('unassigned', 'Unassigned'), ('assigned', 'Assigned')], string='CRM Assignment Status', readonly=True)
    esg_contact_name = fields.Char(string='CRM Contact Person')
    esg_email_from = fields.Char(string='CRM Contact Email')
    esg_phone = fields.Char(string='CRM Contact Phone')
    esg_crm_notes = fields.Html(string='CRM Notes')
    esg_assigned_by_id = fields.Many2one('res.users', string='CRM Assigned By', readonly=True)
    esg_assigned_on = fields.Datetime(string='CRM Assigned On', readonly=True)
    esg_crm_currency_id = fields.Many2one('res.currency', string='CRM Revenue Currency')
    esg_expected_revenue = fields.Monetary(string='CRM Expected Revenue', currency_field='esg_crm_currency_id')
    esg_manpower_requirement_ids = fields.One2many('esg.quotation.manpower', 'order_id', string='CRM Manpower Requirements', copy=True)
    esg_total_personnel = fields.Integer(string='Total Personnel', compute='_compute_esg_total_personnel')

    esg_boq_line_ids = fields.One2many('esg.quotation.boq.line', 'order_id', string='BOQ Snapshot', copy=True)
    esg_boq_selected_service_line_id = fields.Many2one(
        'esg.quotation.boq.line', string='Service to cost', copy=False, ondelete='set null',
        domain="[('order_id', '=', id)]",
        help='Choose a service from the quotation BOQ summary. Its component lines appear below for inline editing.',
    )
    esg_boq_selected_component_line_ids = fields.One2many(
        related='esg_boq_selected_service_line_id.component_line_ids',
        string='Selected Service BOQ Components', readonly=False,
    )
    esg_selected_boq_unit_cost = fields.Monetary(
        string='Cost / Service Unit', currency_field='currency_id',
        compute='_compute_esg_selected_boq_controls',
    )
    esg_selected_boq_unit_price = fields.Monetary(
        string='Client Rate / Service Unit', currency_field='currency_id',
        compute='_compute_esg_selected_boq_controls', inverse='_inverse_esg_selected_boq_unit_price',
    )
    esg_selected_boq_markup_percent = fields.Float(
        string='Markup %', compute='_compute_esg_selected_boq_controls',
        inverse='_inverse_esg_selected_boq_markup_percent', digits=(16, 2),
    )
    esg_selected_boq_margin_percent = fields.Float(
        string='Margin % (target)', compute='_compute_esg_selected_boq_controls',
        inverse='_inverse_esg_selected_boq_margin_percent', digits=(16, 2),
    )
    esg_selected_boq_component_cost = fields.Monetary(
        string='BOQ Component Cost', currency_field='currency_id', compute='_compute_esg_selected_boq_controls',
    )
    esg_selected_boq_component_price = fields.Monetary(
        string='BOQ Component Price', currency_field='currency_id', compute='_compute_esg_selected_boq_controls',
    )
    esg_present_service_lines_as_bundle = fields.Boolean(
        string='Present Service Lines as One Bundle', default=False, copy=False,
    )
    esg_bundle_product_id = fields.Many2one(
        'product.product', string='Customer-Facing Bundle Product', copy=False,
        domain="[('type', '=', 'service'), ('sale_ok', '=', True),"
               " ('product_tmpl_id.esg_product_kind', '=', 'bundle'),"
               " '|', ('product_tmpl_id.esg_service_type_ids', '=', False),"
               " ('product_tmpl_id.esg_service_type_ids', 'in', [esg_service_type_id])]",
        check_company=True,
    )
    esg_bundle_description = fields.Char(string='Bundle Quotation Description', copy=False)
    esg_boq_total_cost = fields.Monetary(string='BOQ Total Cost', currency_field='currency_id', compute='_compute_esg_boq_totals')
    esg_boq_total_price = fields.Monetary(string='BOQ Total Selling Price', currency_field='currency_id', compute='_compute_esg_boq_totals')
    esg_boq_total_margin = fields.Monetary(string='BOQ Total Gross Margin', currency_field='currency_id', compute='_compute_esg_boq_totals')
    esg_boq_total_margin_percent = fields.Float(string='Overall Margin %', compute='_compute_esg_boq_totals', digits=(16, 2))
    esg_below_margin_min = fields.Boolean(
        string='Below Minimum Margin', compute='_compute_esg_below_margin_min', store=True,
        help='Set when any BOQ line at quotation creation was priced below its Service Type\'s '
             'minimum margin. Usable as an approval condition in Dynamic Approval Workflow.',
    )

    @api.depends(
        'esg_boq_selected_service_line_id.unit_cost',
        'esg_boq_selected_service_line_id.unit_price',
        'esg_boq_selected_service_line_id.markup_percent',
        'esg_boq_selected_service_line_id.margin_percent',
        'esg_boq_selected_service_line_id.component_cost_total',
        'esg_boq_selected_service_line_id.component_price_total',
    )
    def _compute_esg_selected_boq_controls(self):
        for order in self:
            line = order.esg_boq_selected_service_line_id
            order.esg_selected_boq_unit_cost = line.unit_cost if line else 0.0
            order.esg_selected_boq_unit_price = line.unit_price if line else 0.0
            order.esg_selected_boq_markup_percent = line.markup_percent if line else 0.0
            order.esg_selected_boq_margin_percent = line.margin_percent if line else 0.0
            order.esg_selected_boq_component_cost = line.component_cost_total if line else 0.0
            order.esg_selected_boq_component_price = line.component_price_total if line else 0.0

    def _inverse_esg_selected_boq_unit_price(self):
        for order in self:
            if order.esg_boq_selected_service_line_id:
                order.esg_boq_selected_service_line_id.unit_price = order.esg_selected_boq_unit_price

    def _inverse_esg_selected_boq_markup_percent(self):
        for order in self:
            line = order.esg_boq_selected_service_line_id
            if line:
                line.markup_percent = order.esg_selected_boq_markup_percent
                line.component_line_ids.write({'markup_percent': order.esg_selected_boq_markup_percent})

    def _inverse_esg_selected_boq_margin_percent(self):
        for order in self:
            if order.esg_boq_selected_service_line_id:
                order.esg_boq_selected_service_line_id.margin_percent = order.esg_selected_boq_margin_percent

    def _esg_get_selected_boq_line(self):
        self.ensure_one()
        line = self.esg_boq_selected_service_line_id
        if not line or line.order_id != self:
            raise ValidationError(_('Choose a service row in the quotation BOQ summary first.'))
        self.check_access('write')
        return line

    def action_esg_reset_selected_boq(self):
        self._esg_get_selected_boq_line().action_load_bom_from_product()
        return True

    def action_esg_clear_selected_boq(self):
        self._esg_get_selected_boq_line().action_clear_components()
        return True

    def action_esg_save_selected_boq_as_product_rate(self):
        self._esg_get_selected_boq_line().action_save_as_product_rate()
        return True

    def _esg_sync_boq_rate_to_order_lines(self, boq_line):
        """Keep this draft quotation's generated service price aligned with its BOQ rate."""
        for order in self:
            if order.state not in ('draft', 'sent') or boq_line.order_id != order:
                continue
            if order.esg_present_service_lines_as_bundle:
                bundle_lines = order.order_line.filtered(
                    lambda row: not row.display_type and row.product_id == order.esg_bundle_product_id
                )
                bundle_rate = sum(order.esg_boq_line_ids.mapped('price_total')) * (
                    order.esg_deal_rate_factor or 1.0)
                bundle_lines.write({'price_unit': bundle_rate, 'technical_price_unit': bundle_rate})
                continue
            generated_lines = order.order_line.filtered(
                lambda row: not row.display_type
                and not row.esg_is_standalone_service
                and row.product_id == boq_line.product_id
                and (row.esg_requirement_id or row.esg_service_requirement_id)
            )
            rate = boq_line.unit_price * (order.esg_deal_rate_factor or 1.0)
            generated_lines.write({'price_unit': rate, 'technical_price_unit': rate})

    @api.depends('esg_manpower_requirement_ids.quantity')
    def _compute_esg_total_personnel(self):
        for order in self:
            order.esg_total_personnel = sum(order.esg_manpower_requirement_ids.mapped('quantity'))

    @api.depends('esg_boq_line_ids.cost_total', 'esg_boq_line_ids.price_total', 'esg_boq_line_ids.esg_margin')
    def _compute_esg_boq_totals(self):
        for order in self:
            order.esg_boq_total_cost = sum(order.esg_boq_line_ids.mapped('cost_total'))
            order.esg_boq_total_price = sum(order.esg_boq_line_ids.mapped('price_total'))
            order.esg_boq_total_margin = sum(order.esg_boq_line_ids.mapped('esg_margin'))
            order.esg_boq_total_margin_percent = (
                order.esg_boq_total_margin / order.esg_boq_total_price * 100.0
                if order.esg_boq_total_price else 0.0
            )

    @api.depends('esg_boq_line_ids.below_margin_min')
    def _compute_esg_below_margin_min(self):
        for order in self:
            order.esg_below_margin_min = any(order.esg_boq_line_ids.mapped('below_margin_min'))

    @api.model_create_multi
    def create(self, vals_list):
        orders = super().create(vals_list)
        for order in orders:
            order._esg_apply_bundle_presentation()
            # _prepare_opportunity_quotation_context() seeds esg_boq_line_ids (including each
            # line's component_line_ids) as a context default for the "New Quotation" window
            # action. In practice, the web client's new-record flow carries the top-level BOQ
            # lines (product/quantity/cost) through fine, but can silently drop each line's
            # NESTED component_line_ids - so checking only "did any BOQ lines land" isn't
            # enough; each individual line also needs checking for its own missing components.
            if order.opportunity_id:
                order._esg_backfill_boq_snapshot_from_opportunity()
        return orders

    def _esg_apply_bundle_presentation(self):
        """Optionally combine generated requirement lines into one customer-facing bundle.

        This runs only when the salesperson explicitly chose bundle presentation on
        the opportunity. The internal requirement snapshots and BOQ remain intact;
        standalone services and unrelated native order lines are never touched.
        """
        for order in self.filtered('esg_present_service_lines_as_bundle'):
            bundle = order.esg_bundle_product_id
            if not bundle:
                raise ValidationError(_('Select a bundle service product before creating a bundled quotation.'))
            if bundle.type != 'service' or not bundle.sale_ok or bundle.product_tmpl_id.esg_product_kind != 'bundle':
                raise ValidationError(_('The selected customer-facing product must be a saleable service with a configured BOQ.'))
            bundle.product_tmpl_id._esg_assert_sellable()
            scope_lines = order.order_line.filtered(
                lambda line: not line.esg_is_standalone_service
                and (line.esg_requirement_id or line.esg_service_requirement_id)
            )
            source_lines = scope_lines.filtered(lambda line: not line.display_type)
            if not source_lines:
                raise ValidationError(_('No billable service requirement lines are available to combine into a bundle.'))
            tax_field = 'tax_ids' if 'tax_ids' in source_lines._fields else 'tax_id'
            tax_sets = {tuple(sorted(line[tax_field].ids)) for line in source_lines}
            if len(tax_sets) > 1:
                raise ValidationError(_(
                    'These service lines use different tax treatments. They cannot be combined safely; '
                    'keep itemized presentation or align the product taxes first.'
                ))
            analytic_distributions = {repr(line.analytic_distribution or {}) for line in source_lines}
            if len(analytic_distributions) > 1:
                raise ValidationError(_('These service lines use different analytic distributions. Align them before combining the lines.'))
            taxes = source_lines[0][tax_field]
            bundle_price = sum(
                line.price_unit * line.product_uom_qty * (1.0 - (line.discount or 0.0) / 100.0)
                for line in source_lines
            )
            descriptions = list(dict.fromkeys(
                name.strip() for name in scope_lines.mapped('name') if name and name.strip()
            ))
            description = order.esg_bundle_description or bundle.display_name
            if descriptions:
                description = '%s\n%s' % (description, _('Services included: %s', '; '.join(descriptions)))
            order.env['sale.order.line'].create({
                'order_id': order.id,
                'sequence': min(source_lines.mapped('sequence') or [10]),
                'product_id': bundle.id,
                'name': description,
                'product_uom_id': bundle.uom_id.id,
                'product_uom_qty': 1.0,
                'price_unit': bundle_price,
                'technical_price_unit': bundle_price,
                'discount': 0.0,
                tax_field: [Command.set(taxes.ids)],
                'analytic_distribution': source_lines[0].analytic_distribution,
            })
            scope_lines.unlink()
    def _esg_backfill_boq_snapshot_from_opportunity(self):
        self.ensure_one()
        lead = self.opportunity_id
        if not lead or not lead.esg_boq_line_ids:
            return
        component_vals = lambda c: {
            'sequence': c.sequence, 'component_id': c.component_id.id,
            'product_uom_id': c.product_uom_id.id,
            'description': c.description, 'source_type': c.source_type,
            'vendor_id': c.vendor_id.id, 'cost_basis': c.cost_basis,
            'valid_until': c.valid_until, 'quantity': c.quantity,
            'unit_cost': c.unit_cost, 'markup_percent': c.markup_percent,
            'unit_price': c.unit_price, 'rfq_requested': c.rfq_requested,
        }
        if not self.esg_boq_line_ids:
            # Nothing at all landed on the order - copy the whole snapshot, lines and all.
            for line in lead.esg_boq_line_ids:
                self.env['esg.quotation.boq.line'].with_context(
                    esg_boq_skip_rate_sync=True).create({
                    'order_id': self.id, 'sequence': line.sequence, 'product_id': line.product_id.id,
                    'description': line.description, 'quantity': line.quantity,
                    'product_uom_id': line.product_uom_id.id, 'unit_cost': line.unit_cost,
                    'unit_price': line.unit_price, 'is_bundle': line.is_bundle,
                    'esg_charge_rule': line.esg_charge_rule,
                    'esg_minimum_charge': line.esg_minimum_charge,
                    'esg_minimum_quantity': line.esg_minimum_quantity,
                    'esg_source_currency_id': line.esg_source_currency_id.id,
                    'esg_source_unit_cost': line.esg_source_unit_cost,
                    'esg_source_rate_date': line.esg_source_rate_date,
                    'markup_percent': line.markup_percent,
                    'component_line_ids': [Command.create(component_vals(c)) for c in line.component_line_ids],
                })
            return
        # The top-level lines came through (e.g. product/quantity via the context default) but
        # one or more may be missing their own nested component breakdown - backfill just those,
        # matched to the opportunity's corresponding line by product.
        opp_lines_by_product = {}
        for opp_line in lead.esg_boq_line_ids:
            if opp_line.product_id:
                opp_lines_by_product.setdefault(opp_line.product_id.id, opp_line)
        for quot_line in self.esg_boq_line_ids.filtered(lambda l: l.product_id and not l.component_line_ids):
            opp_line = opp_lines_by_product.get(quot_line.product_id.id)
            if opp_line and opp_line.component_line_ids:
                quot_line.component_line_ids = [Command.create(component_vals(c)) for c in opp_line.component_line_ids]

    def _esg_shipping_report_data(self):
        """The PDA and pro forma share one quotation snapshot and FX calculation."""
        self.ensure_one()
        currencies = self.env['res.currency'].with_context(active_test=False)
        aed = currencies.search([('name', '=', 'AED')], limit=1)
        usd = currencies.search([('name', '=', 'USD')], limit=1)
        date = fields.Date.to_date(self.date_order) or fields.Date.context_today(self)
        def has_rate(currency):
            return bool(currency and (
                currency == self.company_id.currency_id or self.env['res.currency.rate'].search_count([
                    ('currency_id', '=', currency.id),
                    ('company_id', 'in', [False, self.company_id.id]),
                    ('name', '<=', date),
                ], limit=1)
            ))

        rate = self.esg_shipping_usd_rate or (
            usd._convert(1.0, aed, self.company_id, date, round=False)
            if usd and aed and has_rate(usd) and has_rate(aed) else 0.0
        )

        def in_aed(amount):
            if not aed:
                return 0.0
            if self.currency_id == aed:
                return amount
            if self.currency_id == usd and rate:
                return amount * rate
            if not has_rate(self.currency_id) or not has_rate(aed):
                raise UserError('Add an applicable currency rate before printing this shipping quotation in AED.')
            return self.currency_id._convert(amount, aed, self.company_id, date, round=False)

        def amounts(amount):
            aed_amount = in_aed(amount)
            return {
                'aed': aed.round(aed_amount) if aed else 0.0,
                'usd': usd.round(aed_amount / rate) if usd and rate else 0.0,
            }

        rows = []
        section_aed = section_usd = 0.0
        section_open = False
        for line in self.order_line.sorted(lambda row: (row.sequence, row.id)):
            if line.display_type in ('line_section', 'line_subsection'):
                if section_open:
                    rows.append({'kind': 'subtotal', 'aed': aed.round(section_aed) if aed else 0.0,
                                 'usd': usd.round(section_usd) if usd and rate else 0.0})
                rows.append({'kind': 'section', 'name': line.name})
                section_aed = section_usd = 0.0
                section_open = True
            elif line.display_type == 'line_note':
                rows.append({'kind': 'note', 'name': line.name})
            elif not line.display_type:
                untaxed = amounts(line.price_subtotal)
                tax = amounts(line.price_tax)
                total = amounts(line.price_total)
                quantity = line.product_uom_qty
                rows.append({
                    'kind': 'line', 'line': line, 'name': line.name,
                    'quantity': quantity,
                    'unit_aed': amounts(line.price_subtotal / quantity)['aed'] if quantity else 0.0,
                    'untaxed_aed': untaxed['aed'], 'tax_aed': tax['aed'],
                    'total_aed': total['aed'], 'untaxed_usd': untaxed['usd'],
                    'total_usd': total['usd'],
                    'tax_label': ', '.join(tax.tax_label or tax.name for tax in line.tax_ids),
                })
                section_aed += untaxed['aed']
                section_usd += untaxed['usd']
        if section_open:
            rows.append({'kind': 'subtotal', 'aed': aed.round(section_aed) if aed else 0.0,
                         'usd': usd.round(section_usd) if usd and rate else 0.0})
        return {
            'rows': rows, 'aed': aed, 'usd': usd, 'rate': rate, 'date': date,
            'untaxed': amounts(self.amount_untaxed),
            'tax': amounts(self.amount_tax),
            'total': amounts(self.amount_total),
            'vessel': self.esg_shipping_vessel_name or self.esg_job_anchor_id.name or '',
            'job': self.esg_job_id.name if self.esg_job_id else '',
        }

class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    esg_is_standalone_service = fields.Boolean(string='Standalone Service', copy=False, index=True)
    esg_standalone_service_id = fields.Many2one(
        'esg.crm.standalone.service', string='Opportunity Standalone Service',
        ondelete='set null', copy=False, index=True,
    )
    esg_service_requirement_id = fields.Many2one(
        'esg.crm.service.requirement', string='Original Service Requirement', ondelete='set null', copy=False,
    )
    esg_is_manpower = fields.Boolean(string='Manpower Line')
    esg_personnel_count = fields.Integer(string='Personnel', default=1)
    esg_hours_per_day = fields.Float(string='Hours / Day', default=10)
    esg_minimum_billable_hours = fields.Float(string='Minimum Billed Hours / Day', default=10)
    esg_days_per_month = fields.Float(string='Working Days / Month', default=26)
    esg_billing_basis = fields.Selection([('hour','Hours'),('day','Days'),('unit','Personnel')], string='Rate Basis', default='hour')
    esg_requirement_id = fields.Many2one('crm.manpower.requirement', string='Original Requirement', ondelete='set null', copy=False)

    @api.depends('display_type', 'product_id', 'esg_is_manpower', 'esg_personnel_count', 'esg_minimum_billable_hours', 'esg_days_per_month', 'esg_billing_basis')
    def _compute_product_uom_qty(self):
        super()._compute_product_uom_qty()
        for line in self.filtered(lambda line: line.esg_is_manpower and not line.display_type):
            quantity = line.esg_personnel_count
            if line.esg_billing_basis in ('hour', 'day'):
                quantity *= line.esg_days_per_month
            if line.esg_billing_basis == 'hour':
                quantity *= line.esg_minimum_billable_hours
            line.product_uom_qty = quantity

    @api.constrains('esg_is_manpower', 'esg_personnel_count', 'esg_hours_per_day', 'esg_minimum_billable_hours', 'esg_days_per_month')
    def _check_manpower_schedule(self):
        for line in self.filtered('esg_is_manpower'):
            if line.esg_personnel_count <= 0 or not 0 < line.esg_days_per_month <= 31:
                raise ValidationError(_('Manpower lines require positive personnel and working days no greater than 31.'))
            if not 0 < line.esg_hours_per_day <= 24 or not 0 < line.esg_minimum_billable_hours <= 24:
                raise ValidationError(_('Manpower hours must be greater than zero and no more than 24.'))







