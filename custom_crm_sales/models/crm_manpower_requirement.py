# -*- coding: utf-8 -*-
# Part of custom_crm_sales. See LICENSE file for full copyright and licensing details.
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


class CrmManpowerRequirement(models.Model):
    """Structured manpower requirement line linked to a CRM lead."""
    _name = 'crm.manpower.requirement'
    _description = "CRM Manpower Requirement"
    _order = 'sequence, id'
    _rec_name = 'manpower_category'

    sequence = fields.Integer(
        string="Sequence",
        default=10,
        help="Gives the sequence order when displaying a list of manpower requirements.",
    )
    line_type = fields.Selection(
        [('bundle', 'Bundle'), ('standalone', 'Standalone Item')],
        string='Line Type', default='standalone', required=True,
        help='Classifies the captured requirement line. Existing quotation line generation is unchanged.',
    )
    lead_id = fields.Many2one(
        comodel_name='crm.lead',
        string="Lead / Opportunity",
        required=True,
        ondelete='cascade',
        index='btree_not_null',
    )
    manpower_category = fields.Char(
        string="Manpower Category / Position",
        required=True,
        help="Category or position of the manpower required for this lead.",
    )
    quantity = fields.Integer(
        string="Required Quantity",
        default=1,
        required=True,
        help="Number of workers required for this position.",
    )

    remarks = fields.Char(
        string="Remarks",
        help="Additional remarks about this manpower requirement.",
    )

    @api.constrains('quantity')
    def _check_quantity_positive(self):
        for requirement in self:
            if requirement.quantity <= 0:
                raise ValidationError(_(
                    "The Required Quantity must be greater than zero."
                ))


    product_id = fields.Many2one(
        'product.product', string='Product (Trade)', ondelete='restrict',
        domain=[('type', '=', 'service'), ('sale_ok', '=', True)],
    )
    currency_id = fields.Many2one(
        'res.currency', string='Currency', compute='_compute_catalog_rate',
    )
    rate_per_uom = fields.Monetary(
        string='Rate / UoM', currency_field='currency_id', compute='_compute_catalog_rate',
        help='Read-only standard sale price from the selected service product. Odoo pricelist rules remain authoritative on quotations.',
    )
    esg_boq_line_id = fields.Many2one(
        'esg.boq.line', string='Calculator Service Line', ondelete='set null', copy=False,
        help='Internal BOQ line used to cost and optionally price this manpower requirement.',
    )
    esg_use_boq_rate = fields.Boolean(
        string='Use BOQ Rate', default=False,
        help='When enabled, quotations use the linked BOQ client rate instead of the product pricelist rate.',
    )
    # The costing of a trade line belongs on the trade line. Holding it in a
    # second table meant the same service appeared twice on one tab: once for
    # what was asked for, once for what it costs.
    esg_bom_cost = fields.Monetary(
        string='BOM Cost / UoM', currency_field='currency_id',
        related='esg_boq_line_id.component_cost_total', readonly=True)
    # A standalone item has no components, so its cost cannot come from a BOM.
    # unit_cost is the one figure that means the same thing for both kinds: for
    # a bundle the components maintain it, for a standalone it is typed. That is
    # what lets a standalone line carry a margin without a BOQ behind it.
    esg_unit_cost = fields.Monetary(
        string='Cost / UoM', currency_field='currency_id',
        related='esg_boq_line_id.unit_cost', readonly=False,
        help='For a bundle this is the rolled-up cost of its BOQ components. '
             'For a standalone item, type the buying cost here and the margin '
             'follows from it.')
    esg_unit_price = fields.Monetary(
        string='Price / UoM', currency_field='currency_id',
        related='esg_boq_line_id.unit_price', readonly=False,
        help='The client rate for this trade. Typing here moves the margin with it.')
    esg_margin_percent = fields.Float(
        string='Margin %', related='esg_boq_line_id.margin_percent', readonly=False,
        digits=(16, 2),
        help='Type a target margin and the client rate is worked back from the cost.')
    esg_cost_total = fields.Monetary(
        string='Cost / Month', currency_field='currency_id',
        related='esg_boq_line_id.cost_total', readonly=True)
    esg_price_total = fields.Monetary(
        string='Revenue / Month', currency_field='currency_id',
        related='esg_boq_line_id.price_total', readonly=True)
    esg_margin_policy_state = fields.Selection(
        string='Policy', related='esg_boq_line_id.margin_policy_state', readonly=True)

    esg_boq_rate = fields.Monetary(
        string='BOQ Client Rate / UoM', currency_field='currency_id',
        related='esg_boq_line_id.unit_price', readonly=True,
    )
    description = fields.Text(string='Description')
    product_category_id = fields.Many2one(
        'product.category', string='Product Category',
        compute='_compute_product_category_id', store=True, readonly=False,
        help='Defaults from the trade product and can be adjusted for this requirement without changing the product.',
    )

    @api.depends('product_id')
    def _compute_product_category_id(self):
        for requirement in self:
            requirement.product_category_id = requirement.product_id.categ_id

    @api.depends('product_id', 'lead_id.company_id')
    def _compute_catalog_rate(self):
        for requirement in self:
            company = requirement.lead_id.company_id or self.env.company
            requirement.currency_id = company.currency_id
            requirement.rate_per_uom = requirement.product_id.with_company(company).lst_price if requirement.product_id else 0.0
    product_uom_id = fields.Many2one('uom.uom', string='Unit of Measure', ondelete='restrict')
    hours_per_day = fields.Float(string='Hours / Day', default=10)
    minimum_billable_hours = fields.Float(string='Minimum Billed Hours / Day', default=10)
    billing_basis = fields.Selection(
        [('hour', 'Hours'), ('day', 'Days'), ('unit', 'Personnel')],
        string='Rate Basis', default='hour', required=True,
        help='Hours: personnel x working days x minimum billed hours. Days: personnel x working days. Personnel: headcount only.',
    )
    qualification = fields.Char(string='Qualification')
    experience_years = fields.Float(string='Experience (Years)')
    certifications = fields.Text(string='Documents / Certifications')

    @api.onchange('product_id')
    def _onchange_product_id(self):
        for requirement in self:
            if requirement.product_id:
                requirement.manpower_category = requirement.product_id.name
                requirement.description = requirement.product_id.description_sale or requirement.product_id.display_name
                requirement.product_uom_id = requirement.product_id.uom_id
                requirement._onchange_product_uom_id()

    @api.onchange('product_uom_id')
    def _onchange_product_uom_id(self):
        hour = self.env.ref('uom.product_uom_hour')
        day = self.env.ref('uom.product_uom_day')
        for requirement in self:
            if requirement.product_uom_id == hour:
                requirement.billing_basis = 'hour'
            elif requirement.product_uom_id == day:
                requirement.billing_basis = 'day'

    @api.constrains('hours_per_day', 'minimum_billable_hours', 'experience_years', 'product_id')
    def _check_service_requirement(self):
        for requirement in self:
            if not 0 < requirement.hours_per_day <= 24 or not 0 < requirement.minimum_billable_hours <= 24:
                raise ValidationError(_('Scheduled and minimum billed hours must be greater than zero and no more than 24.'))
            if requirement.experience_years < 0:
                raise ValidationError(_('Experience cannot be negative.'))
            if requirement.product_id and requirement.product_id.type != 'service':
                raise ValidationError(_('Manpower requirements must use a service product.'))

    def _check_access(self, operation):
        result = super()._check_access(operation)
        if result or self.env.su or not self:
            return result
        parent_operation = 'read' if operation == 'read' else 'write'
        # Inspect the parent link without recursively checking this child's read access.
        forbidden = self.sudo().filtered(
            lambda requirement: not requirement.lead_id.with_env(self.env).has_access(parent_operation)
        ).with_env(self.env)
        if forbidden:
            return forbidden, lambda: AccessError(_("You do not have permission to access this lead's manpower requirements."))
        return None

    @api.model_create_multi
    def create(self, vals_list):
        lead_ids = {vals.get('lead_id') or self.env.context.get('default_lead_id') for vals in vals_list}
        self.env['crm.lead'].browse([lead_id for lead_id in lead_ids if lead_id]).check_access('write')
        return super().create(vals_list)

    def write(self, vals):
        if vals.get('lead_id'):
            self.env['crm.lead'].browse(vals['lead_id']).check_access('write')
        return super().write(vals)

    def read(self, fields=None, load='_classic_read'):
        # Cached child fields must not bypass the owning opportunity's record rules.
        self.check_access('read')
        return super().read(fields=fields, load=load)

    @api.onchange('product_id')
    def _onchange_product_id_esg_line_type(self):
        """The product already says whether it is a bundle, so stop asking.

        Line type was typed by hand and could disagree with the product, which
        is how the same service ended up listed once as a bundle and once as a
        standalone on the same opportunity. It stays editable - this suggests,
        it does not enforce.
        """
        for row in self:
            if row.product_id:
                row.line_type = (
                    'bundle' if row.product_id.product_tmpl_id.esg_product_kind == 'bundle'
                    else 'standalone')

    def action_esg_open_boq_lines(self):
        """Open this trade's BOQ in a dialog: components, markup, rate, margin.

        Everything the panel under the old summary held lives on this form
        already, so the row opens it directly instead of selecting a line and
        scrolling to a second table.
        """
        self.ensure_one()
        if not self.esg_boq_line_id:
            raise UserError(_(
                'Choose a product on this line first. The BOQ is built from the '
                'product, so there is nothing to open until one is set.'))
        return self.esg_boq_line_id.action_open_boq_detail()

    def _prepare_quotation_line_values(self):
        self.ensure_one()
        if not self.product_id:
            # Existing free-text positions remain usable and are copied as quotation notes.
            return {
                'sequence': self.sequence, 'display_type': 'line_note',
                'esg_requirement_id': self.id,
                'name': _('%(position)s - %(quantity)s personnel%(remarks)s',
                          position=self.manpower_category, quantity=self.quantity,
                          remarks=(' - ' + self.remarks) if self.remarks else ''),
            }
        values = {
            'sequence': self.sequence,
            'product_id': self.product_id.id,
            'name': self.description or self.product_id.display_name,
            'product_uom_id': (self.product_uom_id or self.product_id.uom_id).id,
            'product_uom_qty': self.quantity * (
                self.lead_id.working_days_per_month if self.billing_basis in ('hour', 'day') else 1
            ) * (self.minimum_billable_hours if self.billing_basis == 'hour' else 1),
            'esg_is_manpower': True,
            'esg_personnel_count': self.quantity,
            'esg_hours_per_day': self.hours_per_day,
            'esg_minimum_billable_hours': self.minimum_billable_hours,
            'esg_days_per_month': self.lead_id.working_days_per_month,
            'esg_billing_basis': self.billing_basis,
            'esg_requirement_id': self.id,
        }
        if self.esg_use_boq_rate and self.esg_boq_line_id:
            company = self.lead_id.company_id or self.env.company
            pricelist = self.lead_id.partner_id.property_product_pricelist
            currency = pricelist.currency_id if pricelist else company.currency_id
            rate = company.currency_id._convert(
                self.esg_boq_line_id.unit_price, currency, company, fields.Date.context_today(self))
            values.update(price_unit=rate, technical_price_unit=rate)
        return values

