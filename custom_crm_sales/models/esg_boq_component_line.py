# -*- coding: utf-8 -*-
# Part of custom_crm_sales. See LICENSE file for full copyright and licensing details.
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


class EsgBoqComponentLine(models.Model):
    """The cost-component breakdown of one opportunity BOQ line.

    Each component is an ordinary product (product.product), same as on the Service's BOM
    (``esg.service.bom.line``) it was loaded from. Expanded at deal time and editable per
    opportunity, mirroring the mockup's "Profit calculator" line expansion (Source/basis,
    Qty, Unit cost, Markup %, Price) — the deal-local edits never touch the product master.
    """

    _name = 'esg.boq.component.line'
    _description = 'Opportunity BOQ Cost Component'
    _order = 'boq_line_id, sequence, id'

    boq_line_id = fields.Many2one(
        'esg.boq.line', string='BOQ Line', required=True, ondelete='cascade', index=True,
    )
    # Stored as a real inverse as well as the existing BOQ-line link so an
    # opportunity can render all cost rows inline, filtered to the selected service.
    lead_id = fields.Many2one(
        'crm.lead', string='Opportunity', required=True, ondelete='cascade', index=True,
        copy=False, check_company=True,
    )
    currency_id = fields.Many2one(related='boq_line_id.currency_id', readonly=True)
    sequence = fields.Integer(default=10)
    component_id = fields.Many2one(
        'product.product', string='Component', ondelete='restrict',
        help='The cost component, as an ordinary product.',
    )
    product_uom_id = fields.Many2one('uom.uom', string='Unit of Measure', ondelete='restrict')
    description = fields.Char()
    source_type = fields.Selection(
        [('internal', 'Internal'), ('vendor', 'Vendor')],
        string='Source', default='internal',
        help='Where this deal priced the component from. Independent of the product record — '
             'the same component can be costed internally on one deal and from a vendor quote on another.',
    )
    vendor_id = fields.Many2one(
        'res.partner', string='Vendor', domain=[('supplier_rank', '>', 0)],
        help='Named vendor this cost is sourced from, when Source is Vendor.',
    )
    cost_basis = fields.Char(
        string='Cost Basis',
        help='Free-text note on how the cost was set, e.g. "Government tariff" or a quote reference.',
    )
    valid_until = fields.Date(string='Valid Until', help='Leave empty if the rate does not expire.')
    is_expired = fields.Boolean(compute='_compute_is_expired')
    quantity = fields.Float(string='Qty', default=1.0, required=True)
    unit_cost = fields.Monetary(string='Unit Cost', currency_field='currency_id')
    markup_percent = fields.Float(string='Markup %', digits=(16, 2))
    # Markup and margin are different numbers for the same line: 1,000 at 10%
    # markup prices at 1,100, which is a 9.09% margin. Everything else on this
    # screen - the service line, the policy bands - is stated as margin, so the
    # component is shown as margin too. markup_percent stays as the mechanism
    # that drives the price; this is the figure people read and type.
    esg_margin_percent = fields.Float(
        string='Margin %', compute='_compute_esg_margin_percent',
        inverse='_inverse_esg_margin_percent', digits=(16, 2),
        help='(price - cost) / price. Type a margin and the price is worked '
             'back from the cost.')

    @api.depends('unit_cost', 'unit_price')
    def _compute_esg_margin_percent(self):
        for line in self:
            line.esg_margin_percent = (
                (line.unit_price - line.unit_cost) / line.unit_price * 100.0
                if line.unit_price else 0.0)

    def _inverse_esg_margin_percent(self):
        for line in self:
            if line.esg_margin_percent >= 100.0:
                raise ValidationError(_(
                    'A margin of 100% or more cannot be priced: the client rate '
                    'would be infinite. Enter a margin below 100%.'))
            if not line.unit_cost:
                continue
            line.unit_price = line.unit_cost / (1.0 - line.esg_margin_percent / 100.0)
            line.markup_percent = (
                (line.unit_price / line.unit_cost - 1.0) * 100.0 if line.unit_cost else 0.0)
    unit_price = fields.Monetary(string='Unit Price', currency_field='currency_id')
    cost_subtotal = fields.Monetary(
        string='Cost Subtotal', currency_field='currency_id', compute='_compute_subtotals', store=True,
    )
    price_subtotal = fields.Monetary(
        string='Price Subtotal', currency_field='currency_id', compute='_compute_subtotals', store=True,
    )
    rfq_requested = fields.Boolean(
        string='RFQ Requested',
        help='A vendor quote (RFQ) has been raised for this cost component.',
    )
    rfq_id = fields.Many2one(
        'esg.crm.vendor.rfq', string='Applied From RFQ', readonly=True, copy=False,
        help='The Vendor Quote this component\'s rate was last applied from, for traceability.',
    )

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

    @api.onchange('unit_cost', 'markup_percent')
    def _onchange_cost_or_markup(self):
        for line in self:
            line.unit_price = line.unit_cost * (1.0 + line.markup_percent / 100.0)

    @api.onchange('unit_price')
    def _onchange_unit_price(self):
        for line in self:
            if line.unit_cost:
                line.markup_percent = (line.unit_price / line.unit_cost - 1.0) * 100.0

    def action_esg_refresh_rate(self):
        """Pull this component's rate again from where it came from.

        The flow carries a per-line refresh beside the markup: a vendor
        price moves, a cost master is corrected, and the quote being built
        has to be able to take the current figure rather than the one that
        was true when the row was added. Without it the only way back was to
        delete the row and pick the product again, which loses the markup.
        """
        for line in self:
            if not line.component_id:
                raise UserError(_('Pick a service item first; there is no rate to refresh.'))
            cost = line.component_id.standard_price
            if line.source_type == 'vendor':
                sellers = line.component_id.seller_ids
                if line.vendor_id:
                    sellers = sellers.filtered(lambda s: s.partner_id == line.vendor_id)
                seller = sellers[:1]
                if not seller:
                    raise UserError(_(
                        'No price on file for %(product)s from %(vendor)s. Request a '
                        'quote, or compare the vendors who can supply it.',
                        product=line.component_id.display_name,
                        vendor=line.vendor_id.display_name or _('this vendor')))
                cost = seller.price
                line.valid_until = seller.date_end
            template_line = line.boq_line_id.product_id.product_tmpl_id.esg_bom_line_ids.filtered(
                lambda bom: bom.component_id == line.component_id)[:1]
            values = {'unit_cost': cost}
            if template_line:
                values['markup_percent'] = template_line.esg_markup_percent
            line.write(values)
        return False

    def action_apply_markup(self):
        """Set Unit Price from Unit Cost and Markup % on these lines."""
        for line in self:
            line.unit_price = line.unit_cost * (1 + line.markup_percent / 100.0)

    def action_request_vendor_quote(self):
        """"split RFQ": jump to (or start) a Vendor Quote request for this component,
        reusing an existing open RFQ for the same opportunity/component if one exists."""
        self.ensure_one()
        self.check_access('write')
        if not self.component_id:
            raise ValidationError(_('Select a component before requesting a vendor quote.'))
        lead = self.boq_line_id.lead_id
        rfq = self.env['esg.crm.vendor.rfq'].search([
            ('lead_id', '=', lead.id), ('component_id', '=', self.component_id.id), ('state', '!=', 'applied'),
        ], limit=1)
        if not rfq:
            rfq = self.env['esg.crm.vendor.rfq'].create({
                'lead_id': lead.id, 'component_id': self.component_id.id,
                'quantity': self.quantity, 'product_uom_id': self.component_id.uom_id.id,
            })
        self.rfq_requested = True
        return {
            'type': 'ir.actions.act_window', 'name': _('Vendor Quote'),
            'res_model': 'esg.crm.vendor.rfq', 'res_id': rfq.id, 'view_mode': 'form',
            'views': [(self.env.ref('custom_crm_sales.esg_crm_vendor_rfq_form').id, 'form')],
            'target': 'new',
        }

    @api.constrains('quantity', 'unit_cost', 'unit_price')
    def _check_component_values(self):
        for line in self:
            if line.quantity <= 0:
                raise ValidationError(_('BOQ cost component quantity must be greater than zero.'))
            if line.unit_cost < 0 or line.unit_price < 0:
                raise ValidationError(_('BOQ cost component cost and price cannot be negative.'))

    @api.constrains('lead_id', 'boq_line_id')
    def _check_lead_matches_boq_line(self):
        for line in self:
            if line.boq_line_id and line.lead_id != line.boq_line_id.lead_id:
                raise ValidationError(_('A BOQ component must belong to the same opportunity as its service line.'))

    def _check_access(self, operation):
        result = super()._check_access(operation)
        if result or self.env.su or not self:
            return result
        access_operation = 'read' if operation == 'read' else 'write'
        inaccessible = self.sudo().filtered(
            lambda line: not line.boq_line_id.lead_id.with_env(self.env).has_access(access_operation)
        ).with_env(self.env)
        if inaccessible:
            return inaccessible, lambda: AccessError(
                _('You cannot access BOQ cost components for this CRM opportunity.')
            )
        return None

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            boq_line_id = vals.get('boq_line_id') or self.env.context.get('default_boq_line_id')
            if boq_line_id:
                boq_line = self.env['esg.boq.line'].browse(boq_line_id)
                boq_line.lead_id.check_access('write')
                vals.setdefault('boq_line_id', boq_line.id)
                vals.setdefault('lead_id', boq_line.lead_id.id)
            if not vals.get('lead_id'):
                raise ValidationError(_('Choose a service line before adding a BOQ component.'))
            self.env['crm.lead'].browse(vals['lead_id']).check_access('write')
            if 'unit_price' not in vals and ('unit_cost' in vals or 'markup_percent' in vals):
                vals['unit_price'] = vals.get('unit_cost', 0.0) * (1.0 + vals.get('markup_percent', 0.0) / 100.0)
        records = super().create(vals_list)
        records._sync_service_rates()
        return records

    def write(self, values):
        values = dict(values)
        if values.get('boq_line_id'):
            boq_line = self.env['esg.boq.line'].browse(values['boq_line_id'])
            boq_line.lead_id.check_access('write')
            values = dict(values, lead_id=boq_line.lead_id.id)
        if values.get('lead_id'):
            self.env['crm.lead'].browse(values['lead_id']).check_access('write')
        if 'unit_price' not in values and {'unit_cost', 'markup_percent'} & values.keys():
            for line in self:
                cost = values.get('unit_cost', line.unit_cost)
                markup = values.get('markup_percent', line.markup_percent)
                line_values = dict(values, unit_price=cost * (1.0 + markup / 100.0))
                super(EsgBoqComponentLine, line).write(line_values)
            self._sync_service_rates()
            return True
        if 'unit_price' in values and 'unit_cost' not in values and 'markup_percent' not in values:
            for line in self:
                if line.unit_cost:
                    line_values = dict(values, markup_percent=(values['unit_price'] / line.unit_cost - 1.0) * 100.0)
                    super(EsgBoqComponentLine, line).write(line_values)
                else:
                    super(EsgBoqComponentLine, line).write(values)
            self._sync_service_rates()
            return True
        result = super().write(values)
        self._sync_service_rates()
        return result

    def unlink(self):
        parents = self.mapped('boq_line_id')
        result = super().unlink()
        parents._esg_sync_rates_from_components()
        return result

    def _sync_service_rates(self):
        self.mapped('boq_line_id')._esg_sync_rates_from_components()
