# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError


class ProductTemplateStandaloneService(models.Model):
    _inherit = 'product.template'

    esg_allow_standalone = fields.Boolean(
        string='Can Be Sold as a Standalone Service',
        help='Allows this saleable service to be added separately from an opportunity BOQ or service requirement.',
    )
    # The enquiry picker has to narrow by line type, and a view domain is
    # validated statically: it takes a literal tuple, so the branch cannot live
    # in the domain itself. One stored field answers it instead, and says in one
    # place what the artifact states in words - a Bundle line offers bundles, a
    # Standalone item line offers only what is flagged sellable on its own.
    esg_line_kind = fields.Selection(
        [('bundle', 'Bundle'), ('standalone', 'Standalone item')],
        string='Offerable As', compute='_compute_esg_line_kind', store=True,
        help='Which enquiry line type may offer this service.')

    @api.depends('esg_product_kind', 'esg_allow_standalone')
    def _compute_esg_line_kind(self):
        for product in self:
            if product.esg_product_kind == 'bundle':
                product.esg_line_kind = 'bundle'
            elif product.esg_allow_standalone:
                product.esg_line_kind = 'standalone'
            else:
                product.esg_line_kind = False


class EsgCrmStandaloneService(models.Model):
    _name = 'esg.crm.standalone.service'
    _description = 'Opportunity Standalone Service'
    _order = 'sequence, id'
    _check_company_auto = True

    lead_id = fields.Many2one('crm.lead', required=True, ondelete='cascade', index=True, check_company=True)
    company_id = fields.Many2one(related='lead_id.company_id', store=True, readonly=True)
    sequence = fields.Integer(default=10)
    product_id = fields.Many2one(
        'product.product', string='Standalone Service', required=True,
        domain="[('type', '=', 'service'), ('sale_ok', '=', True), ('product_tmpl_id.esg_allow_standalone', '=', True)]",
        check_company=True, ondelete='restrict',
    )
    name = fields.Char(string='Quotation Description')
    quantity = fields.Float(default=1.0, required=True, digits='Product Unit of Measure')
    product_uom_id = fields.Many2one('uom.uom', string='Unit of Measure', required=True, ondelete='restrict')
    currency_id = fields.Many2one(related='company_id.currency_id', readonly=True)
    unit_price = fields.Monetary(
        string='Catalog Rate', currency_field='currency_id', compute='_compute_catalog_rate',
    )
    price_total = fields.Monetary(
        string='Estimated Revenue', currency_field='currency_id', compute='_compute_catalog_rate',
    )

    @api.depends('product_id', 'quantity', 'company_id')
    def _compute_catalog_rate(self):
        for row in self:
            company = row.company_id or self.env.company
            row.unit_price = row.product_id.with_company(company).lst_price if row.product_id else 0.0
            row.price_total = row.unit_price * row.quantity

    @api.onchange('product_id')
    def _onchange_product_id(self):
        if self.product_id:
            self.name = self.product_id.description_sale or self.product_id.display_name
            self.product_uom_id = self.product_id.uom_id

    @api.constrains('quantity', 'product_id', 'product_uom_id')
    def _check_standalone_item(self):
        for row in self:
            if row.quantity <= 0:
                raise ValidationError(_('Standalone service quantity must be greater than zero.'))
            if row.product_id and row.product_uom_id and row.product_uom_id.category_id != row.product_id.uom_id.category_id:
                raise ValidationError(_('The standalone service unit must belong to the same unit category as the selected product.'))
            if row.product_id and (
                row.product_id.type != 'service'
                or not row.product_id.sale_ok
                or not row.product_id.product_tmpl_id.esg_allow_standalone
            ):
                raise ValidationError(_('Choose a saleable service enabled for standalone sales.'))

    def _check_access(self, operation):
        result = super()._check_access(operation)
        if result or self.env.su or not self:
            return result
        parent_operation = 'read' if operation == 'read' else 'write'
        forbidden = self.sudo().filtered(
            lambda row: not row.lead_id.with_env(self.env).has_access(parent_operation)
        ).with_env(self.env)
        if forbidden:
            return forbidden, lambda: AccessError(_('You cannot access standalone services on this opportunity.'))
        return None

    @api.model_create_multi
    def create(self, vals_list):
        prepared = []
        for values in vals_list:
            values = dict(values)
            lead_id = values.get('lead_id') or self.env.context.get('default_lead_id')
            if lead_id:
                self.env['crm.lead'].browse(lead_id).check_access('write')
            if values.get('product_id'):
                product = self.env['product.product'].browse(values['product_id'])
                values.setdefault('name', product.description_sale or product.display_name)
                values.setdefault('product_uom_id', product.uom_id.id)
            prepared.append(values)
        return super().create(prepared)

    def write(self, vals):
        if vals.get('lead_id'):
            self.env['crm.lead'].browse(vals['lead_id']).check_access('write')
        return super().write(vals)

    def _prepare_sale_line(self):
        self.ensure_one()
        company = self.company_id or self.env.company
        pricelist = self.lead_id.partner_id.property_product_pricelist
        currency = pricelist.currency_id if pricelist else company.currency_id
        rate = company.currency_id._convert(
            self.product_id.with_company(company).lst_price,
            currency, company, fields.Date.context_today(self),
        )
        return {
            'sequence': 9000 + self.sequence,
            'product_id': self.product_id.id,
            'name': self.name or self.product_id.description_sale or self.product_id.display_name,
            'product_uom_id': self.product_uom_id.id,
            'product_uom_qty': self.quantity,
            'price_unit': rate,
            'technical_price_unit': rate,
            'esg_is_standalone_service': True,
            'esg_standalone_service_id': self.id,
        }


