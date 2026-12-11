import json
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError

class ProductTemplate(models.Model):
    _inherit = 'product.template'
    esg_service_type_ids = fields.Many2many('esg.crm.service.type', 'esg_crm_service_type_product_template_rel', 'product_template_id', 'esg_crm_service_type_id', string='Enquiry Service Types',
        help='Offers this service product in matching CRM requirement selectors. Multiple offerings may share a product. Unclassified legacy trade products remain available for manpower only.')

class ServiceTypeProducts(models.Model):
    _inherit = 'esg.crm.service.type'
    product_template_ids = fields.Many2many('product.template', 'esg_crm_service_type_product_template_rel',
        'esg_crm_service_type_id', 'product_template_id', string='Service Products',
        domain=[('type','=','service'),('sale_ok','=',True)],
        help='Existing saleable service products offered for this Service Type. This is the same mapping shown on the product form.')

class ServiceRequirement(models.Model):
    _name = 'esg.crm.service.requirement'
    _description = 'CRM Service Scope Requirement'
    _order = 'sequence, id'
    _check_company_auto = True
    lead_id = fields.Many2one('crm.lead', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='lead_id.company_id')
    service_type_id = fields.Many2one('esg.crm.service.type', required=True, ondelete='restrict', string='Entered for Service Type')
    sequence = fields.Integer(default=10)
    product_id = fields.Many2one('product.product', string='Service Product', ondelete='restrict', check_company=True)
    name = fields.Char(required=True, string='Service / Scope Item')
    description = fields.Text(string='Description / Area & Assets')
    quantity = fields.Float(required=True, default=1, string='Quantity')
    product_uom_id = fields.Many2one('uom.uom', string='Unit of Measure', ondelete='restrict')
    # -- Costing, rolled up from the BOQ ------------------------------------
    # The BOQ is internal costing and is never shared with the customer, so
    # adding a service there has to show here instead: this is the line the
    # customer is quoted, and until now it carried no cost at all.
    esg_boq_line_ids = fields.One2many(
        'esg.boq.line', 'esg_requirement_id', string='BOQ Lines')
    esg_boq_line_id = fields.Many2one(
        'esg.boq.line', string='Calculator Service Line', ondelete='set null', copy=False,
        help='The internal BOQ service rate available to this requirement.',
    )
    esg_use_boq_rate = fields.Boolean(
        string='Use BOQ Rate', default=False,
        help='When enabled, quotations use the linked BOQ client rate instead of the product pricelist rate.',
    )
    esg_boq_rate = fields.Monetary(
        string='BOQ Client Rate / UoM', currency_field='currency_id',
        related='esg_boq_line_id.unit_price', readonly=True,
    )
    esg_boq_line_count = fields.Integer(compute='_compute_esg_boq_counts')
    esg_boq_is_bundle = fields.Boolean(
        string='Costed from Components', compute='_compute_esg_boq_counts',
        help='True when the BOQ behind this scope item is a bundle built from '
             'components. A standalone item has no BOQ: it is costed and priced '
             'on the line itself.')
    esg_boq_component_count = fields.Integer(
        string='BOQ', compute='_compute_esg_boq_counts',
        help='How many BOQ components cost this scope item. A standalone item '
             'has none, so this reads zero rather than counting the one costing '
             'line that every scope item carries.')
    currency_id = fields.Many2one(related='company_id.currency_id', readonly=True)
    esg_cost_total = fields.Monetary(
        string='Cost', currency_field='currency_id',
        compute='_compute_esg_boq_rollup', store=True,
        help='Total cost of the BOQ lines costing this scope item.')
    esg_price_total = fields.Monetary(
        string='Price', currency_field='currency_id',
        compute='_compute_esg_boq_rollup', store=True)
    esg_margin_total = fields.Monetary(
        string='Margin', currency_field='currency_id',
        compute='_compute_esg_boq_rollup', store=True)
    esg_base_price = fields.Monetary(
        string='Product Price', currency_field='currency_id',
        compute='_compute_esg_boq_rollup', store=True,
        help="What this scope item's product sells for, before anything this "
             "deal adds.")
    # Superseded, deliberately kept -- the same reason as the two on crm.lead.
    # The per-line extra cost became the margin uplift below, so nothing writes
    # or reads this. But a view arch saved in the database still names it, and
    # that arch is only replaced when the module's data files load. Until an
    # upgrade gets that far, the model has moved on while the saved view has
    # not, and opening an opportunity fails with "field is undefined" before
    # anything can fix itself. Safe to drop one version after a build has run
    # with no stored view referencing it.
    esg_extra_cost = fields.Monetary(
        string='Extra Cost', currency_field='currency_id', copy=False,
        help='No longer used. The uplift a line adds is Margin %.')
    esg_margin_percent = fields.Float(
        string='Margin %', digits=(16, 2), default=0.0, copy=True,
        help='The uplift this line adds to its product price: 1,000 at 10% is '
             'quoted at 1,100. Typed directly, because it is a judgement about '
             'this client, scope or risk rather than something derived from cost.')
    esg_margin_on_price_percent = fields.Float(
        string='Margin on Price %', compute='_compute_esg_boq_rollup', store=True,
        digits=(16, 2),
        help='What the line earns over its cost, measured on the selling price. '
             'This is the figure the margin policy and the approval bands read.')

    # The counts and the money cannot share one compute. Odoo refuses to build
    # the registry when a single method writes both stored and non-stored
    # fields, because reading one of the non-stored ones would then recompute
    # and write the stored ones. Adding the price fields to this method put the
    # two kinds together and the module stopped loading.
    @api.depends('esg_boq_line_ids',
                 'esg_boq_line_ids.component_line_ids',
                 'esg_boq_line_ids.product_id.product_tmpl_id.esg_product_kind')
    def _compute_esg_boq_counts(self):
        for requirement in self:
            lines = requirement.esg_boq_line_ids
            requirement.esg_boq_line_count = len(lines)
            # Every scope item carries one costing line, so counting those said
            # "BOQ 1" for a standalone item that has no BOQ at all. What makes a
            # BOQ worth the name is components, so count those instead.
            requirement.esg_boq_is_bundle = any(
                line.product_id.product_tmpl_id.esg_product_kind == 'bundle'
                for line in lines)
            requirement.esg_boq_component_count = sum(
                len(line.component_line_ids) for line in lines)

    @api.depends('esg_boq_line_ids.cost_total', 'esg_boq_line_ids.price_total',
                 'esg_boq_line_ids.unit_cost', 'esg_boq_line_ids.unit_price',
                 'esg_boq_line_ids.quantity', 'quantity', 'esg_margin_percent')
    def _compute_esg_boq_rollup(self):
        for requirement in self:
            lines = requirement.esg_boq_line_ids
            # Price this row off ITS OWN quantity rather than the costing
            # line's total. The two agree once saved -- the line's quantity is
            # synced from here -- but that sync only runs on write, so while
            # the row was being edited the price was the figure from before the
            # edit. Typing 4 changed nothing until something forced a reload,
            # which is why the price appeared to move only when the breakdown
            # was opened. Reading the rate and multiplying here depends on a
            # field of this row, so the figure follows the keystroke.
            #
            # A manpower line is billed on hours or days worked out elsewhere,
            # and its costing line carries that quantity rather than a count of
            # people; those lines keep their own total.
            own_quantity = requirement.quantity or 0.0
            priced_here = lines.filtered(lambda l: not l.esg_quantity_manual)
            requirement.esg_cost_total = sum(
                (line.unit_cost * own_quantity) if line in priced_here else line.cost_total
                for line in lines)
            # The BOQ gives the product's rate; the margin typed on the line is
            # an uplift on top of it. Holding the two apart is what lets the
            # uplift be retyped without compounding on what it produced before.
            requirement.esg_base_price = sum(
                (line.unit_price * own_quantity) if line in priced_here else line.price_total
                for line in lines)
            requirement.esg_price_total = requirement.esg_base_price * (
                1.0 + requirement.esg_margin_percent / 100.0)
            requirement.esg_margin_total = (
                requirement.esg_price_total - requirement.esg_cost_total)
            requirement.esg_margin_on_price_percent = (
                requirement.esg_margin_total / requirement.esg_price_total * 100.0
                if requirement.esg_price_total else 0.0)

    # -- "How is this priced?" ---------------------------------------------
    # Read-only mirrors of the product's build-up, so the salesperson can see
    # where the number came from without opening the product or being given
    # rights to change it.
    esg_bd_has_boq = fields.Boolean(
        related='product_id.product_tmpl_id.esg_has_boq', readonly=True,
        string='Priced from a BOQ')
    esg_bd_base_rate = fields.Monetary(
        related='product_id.product_tmpl_id.esg_base_rate', readonly=True,
        currency_field='currency_id', string='Base Rate')
    esg_bd_components = fields.Monetary(
        related='product_id.product_tmpl_id.esg_bom_sell_base', readonly=True,
        currency_field='currency_id', string='Components, after their own markup')
    esg_bd_overhead_percent = fields.Float(
        related='product_id.product_tmpl_id.esg_overhead_percent', readonly=True,
        string='Overhead & Admin %')
    esg_bd_after_overhead = fields.Monetary(
        related='product_id.product_tmpl_id.esg_sell_with_overhead', readonly=True,
        currency_field='currency_id', string='After Overhead')
    esg_bd_markup_percent = fields.Float(
        related='product_id.product_tmpl_id.esg_markup_percent', readonly=True,
        string='Additional Markup %')
    esg_bd_client_rate = fields.Monetary(
        related='product_id.product_tmpl_id.esg_client_rate', readonly=True,
        currency_field='currency_id', string='Rate per Unit')
    esg_bd_note = fields.Char(
        related='product_id.product_tmpl_id.esg_rate_sync_note', readonly=True,
        string='How the rate is set')

    esg_bd_line_rate = fields.Monetary(
        string='Rate on this line', currency_field='currency_id',
        compute='_compute_esg_bd_line_rate',
        help='What this line actually charges per unit, after any margin added '
             'on the line itself. Compare it with the product rate to see the '
             'uplift.')

    @api.depends('esg_price_total', 'quantity')
    def _compute_esg_bd_line_rate(self):
        for requirement in self:
            requirement.esg_bd_line_rate = (
                requirement.esg_price_total / requirement.quantity
                if requirement.quantity else 0.0)

    esg_bd_buildup_share = fields.Monetary(
        string='Share of the build-up', currency_field='currency_id',
        compute='_compute_esg_bd_shares')
    esg_bd_markup_share = fields.Monetary(
        string='Share of the markup', currency_field='currency_id',
        compute='_compute_esg_bd_shares')
    esg_bd_effective_price = fields.Monetary(
        string='Effective price', currency_field='currency_id',
        compute='_compute_esg_bd_shares',
        help='What this line amounts to once the deal-level build-up and markup '
             'are counted. These add up to the client rate.')

    @api.depends('esg_price_total', 'lead_id.esg_buildup_amount', 'lead_id.esg_uplift_allocation',
                 'lead_id.esg_price_after_buildup', 'lead_id.esg_boq_client_rate',
                 'lead_id.esg_service_requirement_ids')
    def _compute_esg_bd_shares(self):
        """Give each line its share of the two deal-level steps.

        The build-up and the markup are decided once for the whole deal and
        never written back to the lines. Each line takes them in proportion to
        what it sells for, so every line carries the same deal-level uplift in
        percentage terms and the shares add up to the client rate. An even
        split gave a 2,300 transport line the same 7,000 as a 33,000 food line,
        which a line-by-line quotation then showed the client.
        """
        for requirement in self:
            lead = requirement.lead_id
            siblings = lead.esg_service_requirement_ids
            base = sum(siblings.mapped('esg_price_total'))
            markup_amount = lead.esg_boq_client_rate - lead.esg_price_after_buildup
            main = siblings.sorted(lambda r: (-r.esg_price_total, r.sequence, r.id))[:1]
            if lead.esg_uplift_allocation == 'main' and main:
                weight = 1.0 if requirement == main else 0.0
            elif base:
                weight = requirement.esg_price_total / base
            else:
                weight = 1.0 / (len(siblings) or 1)
            requirement.esg_bd_buildup_share = lead.esg_buildup_amount * weight
            requirement.esg_bd_markup_share = markup_amount * weight
            requirement.esg_bd_effective_price = (
                requirement.esg_price_total
                + requirement.esg_bd_buildup_share
                + requirement.esg_bd_markup_share)

    def action_esg_open_cost_breakdown(self):
        """Show how this line's price was arrived at, without letting it be changed.

        The build-up lives on the product, which most salespeople cannot open
        and should not edit mid-quotation. Showing the same chain read-only on
        the line means a rate can be explained to a client on the spot instead
        of being taken on trust.
        """
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('How this price is built up'),
            'res_model': 'esg.crm.service.requirement',
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(self.env.ref(
                'custom_crm_sales.esg_requirement_cost_breakdown_form').id, 'form')],
            'target': 'new',
            'context': {'create': False, 'edit': False},
        }

    def action_esg_open_boq_lines(self):
        """Open the BOQ behind this scope item, in one action where we can.

        A scope item almost always has exactly one BOQ line, so sending someone
        to a list to click through to it costs three actions and loses their
        place on the opportunity. Open that line's own form as a dialog
        instead - it already carries the rate, the margin and the component
        list - and keep the list only for the uncommon many-line case.
        """
        self.ensure_one()
        lines = self.esg_boq_line_ids
        if len(lines) == 1:
            return lines.action_open_boq_detail()
        return {
            'type': 'ir.actions.act_window',
            'name': _('BOQ for %s', self.name),
            'res_model': 'esg.boq.line',
            'view_mode': 'list,form',
            'domain': [('esg_requirement_id', '=', self.id)],
            'context': {'default_lead_id': self.lead_id.id,
                        'default_esg_requirement_id': self.id},
        }

    sla = fields.Char(string='SLA', help='Required response and resolution times.')
    ppm_plan = fields.Char(string='PPM Plan', help='Planned preventive maintenance frequency or schedule.')
    service_period = fields.Char(string='Service Period', help='Delivery dates or billing period covered by the entered quantity. Enter the total billable quantity explicitly.')

    def _check_access(self, operation):
        result = super()._check_access(operation)
        if result or self.env.su or not self:
            return result
        op = 'read' if operation == 'read' else 'write'
        forbidden = self.sudo().filtered(lambda row: not row.lead_id.with_env(self.env).has_access(op)).with_env(self.env)
        if forbidden:
            return forbidden, lambda: AccessError(_('You cannot access requirements of this CRM record.'))
        return None

    def read(self, fields=None, load='_classic_read'):
        self.check_access('read')
        return super().read(fields=fields, load=load)

    @api.model_create_multi
    def create(self, vals_list):
        prepared=[]
        for vals in vals_list:
            vals=dict(vals)
            lead=self.env['crm.lead'].browse(vals.get('lead_id') or self.env.context.get('default_lead_id'))
            lead.check_access('write')
            vals.setdefault('service_type_id', lead.esg_service_type_id.id)
            if vals.get('product_id'):
                product=self.env['product.product'].browse(vals['product_id'])
                vals.setdefault('name', product.name)
                vals.setdefault('description', product.description_sale or product.display_name)
                vals.setdefault('product_uom_id', product.uom_id.id)
            prepared.append(vals)
        rows = super().create(prepared)
        rows.filtered('product_id')._esg_sync_boq_line()
        return rows

    def write(self, values):
        if values.get('lead_id'):
            self.env['crm.lead'].browse(values['lead_id']).check_access('write')
        old_product_leads = []
        if 'product_id' in values:
            old_product_leads = [(row.lead_id, row.product_id) for row in self if row.product_id and row.product_id.id != values.get('product_id')]
        result = super().write(values)
        if {'product_id', 'quantity', 'product_uom_id', 'lead_id'} & values.keys():
            rows = self.filtered('product_id')
            if {'quantity', 'product_uom_id'} & values.keys():
                # Editing the quantity HERE is an instruction, not a background
                # recalculation, so it outranks a quantity set by hand on the
                # BOQ line. Without this, changing a scope item from 1 to 4 left
                # the price exactly where it was and said nothing about why.
                rows = rows.with_context(esg_requirement_quantity_edited=True)
            rows._esg_sync_boq_line()
        for lead, old_product in old_product_leads:
            lead._esg_boq_remove_line_if_unused(old_product)
        return result

    def unlink(self):
        leads_products = [(row.lead_id, row.product_id) for row in self if row.product_id]
        result = super().unlink()
        for lead, product in leads_products:
            if lead.exists():
                lead._esg_boq_remove_line_if_unused(product)
        return result

    def _esg_sync_boq_line(self):
        """Selecting a service product here auto-adds it to the opportunity's BOQ. See
        crm.lead._esg_boq_ensure_line_for_product.

        Both directions of the link are written. esg_boq_line_id is what the
        row reads a rate from; esg_requirement_id is what the BOQ line answers
        back through, and it is what esg_boq_line_ids -- and therefore the Cost,
        Price, Margin and BOQ columns on this row -- are built from. The
        manpower path has always written both. This path wrote only the
        forward one, so every non-manpower scope item showed a cost, a price
        and a margin of zero however the BOQ behind it was priced.

        A line already claimed by another live requirement is left alone: the
        BOQ holds one line per product, so two scope items on the same product
        share it and the first claimant keeps the attribution.
        """
        for row in self:
            if row.product_id and row.lead_id:
                line = row.lead_id._esg_boq_ensure_line_for_product(
                    row.product_id, row.quantity, row.product_uom_id)
                row.esg_boq_line_id = line
                if line and not line.esg_requirement_id:
                    line.esg_requirement_id = row.id

    @api.onchange('product_id')
    def _onchange_product(self):
        if self.product_id:
            self.name=self.product_id.name
            self.description=self.product_id.description_sale or self.product_id.display_name
            self.product_uom_id=self.product_id.uom_id

    @api.constrains('quantity', 'product_id', 'service_type_id', 'product_uom_id', 'lead_id')
    def _check_requirement(self):
        for row in self:
            if row.quantity <= 0:
                raise ValidationError(_('Service quantity must be greater than zero.'))
            if row.service_type_id.service_line.code == 'manpower':
                raise ValidationError(_('Use Manpower Requirement for personnel and trade products.'))
            if row.product_id:
                if row.product_id.type != 'service' or not row.product_id.sale_ok:
                    raise ValidationError(_('Select a saleable service product.'))
                if row.service_type_id not in row.product_id.esg_service_type_ids:
                    offered = row.product_id.esg_service_type_ids
                    raise ValidationError(_(
                        '"%(product)s" is not offered for the service type '
                        '"%(wanted)s", so it cannot be put on this enquiry.\n'
                        'It is currently offered for: %(offered)s.\n'
                        'Either pick a product offered for "%(wanted)s", or add '
                        '"%(wanted)s" to Enquiry Service Types on the product '
                        '(Sales > Products > %(product)s > Sales tab). A service '
                        'genuinely sold under more than one type -- stevedoring '
                        'sold on its own and inside a turnkey scope, say -- is '
                        'meant to carry both.',
                        product=row.product_id.display_name,
                        wanted=row.service_type_id.display_name,
                        offered=', '.join(offered.mapped('display_name')) or _('no service type')))
                if not row.product_uom_id:
                    raise ValidationError(_('Select a unit of measure for the service product.'))
                # A service whose BOQ is still being built has a list price that
                # is not yet a real rate, so it must not reach an opportunity.
                row.product_id.product_tmpl_id._esg_assert_sellable()

    def _scope_text(self):
        self.ensure_one()
        parts=[self.name, self.description]
        parts += [label + ': ' + value for label,value in (
            (_('SLA'),self.sla),(_('PPM'),self.ppm_plan),(_('Period'),self.service_period)) if value]
        return '\n'.join(p for p in parts if p)

    def _prepare_sale_line(self):
        self.ensure_one()
        values={'sequence':self.sequence, 'name':self._scope_text(), 'esg_service_requirement_id': self.id}
        if self.product_id:
            values.update(product_id=self.product_id.id, product_uom_id=self.product_uom_id.id,
                          product_uom_qty=self.quantity)
            if self.esg_use_boq_rate and self.esg_boq_line_id:
                company = self.company_id or self.env.company
                pricelist = self.lead_id.partner_id.property_product_pricelist
                currency = pricelist.currency_id if pricelist else company.currency_id
                # The deal's overhead uplift and markup reach the client through
                # the lines: each carries its share, so the quotation adds up to
                # the frozen client rate rather than the bare BOQ.
                unit = self.esg_boq_line_id.unit_price
                if self.lead_id.esg_boq_client_rate and self.quantity and self.esg_price_total:
                    unit = self.esg_bd_effective_price / self.quantity
                rate = company.currency_id._convert(
                    unit, currency, company, fields.Date.context_today(self))
                values.update(price_unit=rate, technical_price_unit=rate)
        else:
            values.update(display_type='line_note', name=self._scope_text() + '\n' + _('Quantity: %s', self.quantity))
        return values

class LeadServiceRequirements(models.Model):
    _inherit = 'crm.lead'
    esg_service_requirement_ids = fields.One2many('esg.crm.service.requirement','lead_id',string='Service Requirements', copy=True)
    esg_requirements_need_review = fields.Boolean(compute='_compute_requirements_need_review')

    @api.depends('esg_service_type_id','esg_service_line_code','esg_service_requirement_ids.service_type_id',
                 'esg_service_requirement_ids.product_id.esg_service_type_ids')
    def _compute_requirements_need_review(self):
        for lead in self:
            lead.esg_requirements_need_review = lead.esg_service_line_code != 'manpower' and any(
                row.service_type_id != lead.esg_service_type_id or row.product_id and lead.esg_service_type_id not in row.product_id.esg_service_type_ids
                for row in lead.esg_service_requirement_ids)

    def _esg_assert_requirements_current(self):
        for lead in self:
            if lead.esg_service_line_code == 'manpower':
                for row in lead.manpower_requirement_ids.filtered('product_id'):
                    tags=row.product_id.esg_service_type_ids
                    if tags and lead.esg_service_type_id not in tags:
                        raise UserError(_('A trade product is classified for another Service Type. Review the manpower requirements.'))
            else:
                lead.esg_service_requirement_ids._check_company()
                lead.esg_service_requirement_ids._check_requirement()
                if lead.esg_requirements_need_review:
                    raise UserError(_('Some requirement lines belong to a previous Service Type or product classification. Remove and recreate those lines for the selected service before starting checks or quoting.'))

    def _esg_prequote_digest(self, include_catalog=True):
        original=super()._esg_prequote_digest(include_catalog=include_catalog)
        if not include_catalog:
            return original
        # Read as superuser: the fingerprint only compares ids and values, and a
        # deal with no company (or opened from another company) may hold
        # another company's products, whose classification the user cannot
        # read -- which made the whole pipeline fail to load.
        lead=self.sudo()
        rows=[(r.id,r.sequence,r.service_type_id.id,r.product_id.id,r.name,r.description,r.quantity,
               r.product_uom_id.id,r.sla,r.ppm_plan,r.service_period,
               sorted(r.product_id.esg_service_type_ids.ids)) for r in lead.esg_service_requirement_ids.sorted('id')]
        if self.env.context.get('esg_digest_skip_lines'):
            # A pending check is still collecting these lines: filling them in
            # is the check being done, not the scope moving under it.
            rows=[]
        tags=[(r.id,sorted(r.product_id.esg_service_type_ids.ids)) for r in lead.manpower_requirement_ids.sorted('id')]
        # Keep the pre-existing digest identical until service rows or classifications exist.
        if not rows and not any(ids for _,ids in tags):
            return original
        import hashlib
        return hashlib.sha256(json.dumps([original,rows,tags],default=str).encode()).hexdigest()

    @api.depends('esg_service_requirement_ids', 'esg_service_requirement_ids.sequence',
        'esg_service_requirement_ids.name','esg_service_requirement_ids.description',
        'esg_service_requirement_ids.service_type_id','esg_service_requirement_ids.product_id',
        'esg_service_requirement_ids.product_id.esg_service_type_ids','manpower_requirement_ids.product_id.esg_service_type_ids',
        'esg_service_requirement_ids.quantity','esg_service_requirement_ids.product_uom_id',
        'esg_service_requirement_ids.sla','esg_service_requirement_ids.ppm_plan','esg_service_requirement_ids.service_period')
    def _compute_esg_prequote_status(self):
        return super()._compute_esg_prequote_status()

    def action_esg_start_prequote(self):
        self._esg_assert_requirements_current()
        return super().action_esg_start_prequote()

    def _esg_assert_prequote_ready(self):
        self._esg_assert_requirements_current()
        # The checklist first: it is the earlier step, so its message is the
        # one a salesperson needs before anything about service lines.
        res = super()._esg_assert_prequote_ready()
        for lead in self.filtered(lambda record: record.type == 'opportunity'):
            has_product = any((lead.manpower_requirement_ids if lead.esg_service_line_code == 'manpower'
                else lead.esg_service_requirement_ids).mapped('product_id'))
            if not has_product:
                raise UserError(_('Add at least one product in the Service Required / Manpower Requirement line before creating a quotation.'))
            if lead.esg_rate_fixed and lead.esg_rate_approval_state == 'pending':
                # A rate outside the margin band is not a rate yet: quoting it
                # would put an unapproved price in front of the client.
                raise UserError(_(
                    'The frozen rate on "%(lead)s" is outside the margin band and is '
                    'still awaiting commercial team approval. Get it approved, or '
                    'reopen and re-price it, before creating a quotation.',
                    lead=lead.display_name))
        return res

    def _esg_service_scope_summary(self):
        self.ensure_one()
        return '\n\n'.join(row._scope_text() + '\n' + _('Quantity: %(qty)s %(unit)s',
            qty=row.quantity,unit=row.product_uom_id.display_name or '') for row in self.esg_service_requirement_ids)

    def _prepare_opportunity_quotation_context(self):
        context=super()._prepare_opportunity_quotation_context()
        if self.esg_service_line_code != 'manpower':
            self._esg_assert_requirements_current()
            context['default_esg_manpower_requirement_ids']=[]
            context['default_order_line']=[fields.Command.create(r._prepare_sale_line()) for r in self.esg_service_requirement_ids]
            context['default_esg_service_requirements_summary']=self._esg_service_scope_summary()
        context['default_order_line'] = (context.get('default_order_line') or []) + [
            fields.Command.create(row._prepare_sale_line()) for row in self.esg_standalone_service_ids
        ]
        return context

class SaleServiceRequirements(models.Model):
    _inherit = 'sale.order'
    esg_service_requirements_summary = fields.Text(string='Service Requirements at Quotation Creation', readonly=True, copy=True)
    esg_deal_rate_factor = fields.Float(
        string='Deal Uplift Factor', digits=(16, 6), default=1.0, copy=True, readonly=True,
        help='Client rate over what the BOQ lines sell for, taken from the '
             'opportunity when the quotation was created. A BOQ rate synced to '
             'the order lines is multiplied by it, so the overhead uplift and '
             'markup stay in the price.')

    def _esg_land_on_client_rate(self):
        """Absorb rounding so the scope lines add up to the frozen client rate."""
        for order in self:
            lead = order.opportunity_id
            if not lead or not lead.esg_boq_client_rate:
                continue
            lines = order.order_line.filtered(
                lambda line: not line.display_type and line.esg_service_requirement_id)
            if not lines:
                continue
            company = order.company_id or self.env.company
            target = company.currency_id._convert(
                lead.esg_boq_client_rate, order.currency_id, company,
                fields.Date.context_today(order))
            diff = order.currency_id.round(target - sum(lines.mapped('price_subtotal')))
            if not diff or abs(diff) > max(1.0, 0.001 * target):
                continue
            single = lines.filtered(lambda line: line.product_uom_qty == 1.0)
            if lead.esg_uplift_allocation == 'main':
                single = lines.sorted('price_subtotal', reverse=True)[:1]
            line = (single or lines).sorted('price_subtotal', reverse=True)[0]
            price = line.price_unit + diff / (line.product_uom_qty or 1.0)
            line.write({'price_unit': price, 'technical_price_unit': price})

    @api.model_create_multi
    def create(self, vals_list):
        result=[]
        for vals in vals_list:
            vals=dict(vals)
            lead_id=vals.get('opportunity_id') or self.env.context.get('default_opportunity_id')
            if lead_id:
                lead=self.env['crm.lead'].browse(lead_id)
                lead.check_access('read')
                if 'order_line' not in vals or vals.get('order_line') is None:
                    if lead.esg_service_line_code != 'manpower':
                        lead._esg_assert_requirements_current()
                        vals.setdefault('esg_service_requirements_summary',lead._esg_service_scope_summary())
                        vals.setdefault('esg_manpower_requirement_ids',[])
                        order_lines = [fields.Command.create(r._prepare_sale_line()) for r in lead.esg_service_requirement_ids]
                    else:
                        order_lines = [fields.Command.create(r._prepare_quotation_line_values())
                                       for r in lead.manpower_requirement_ids]
                else:
                    order_lines = list(vals.get('order_line') or [])
                if lead.esg_service_line_code != 'manpower':
                    lead._esg_assert_requirements_current()
                    vals.setdefault('esg_service_requirements_summary', lead._esg_service_scope_summary())
                    vals.setdefault('esg_manpower_requirement_ids', [])
                existing_standalone_ids = {
                    command[2].get('esg_standalone_service_id')
                    for command in order_lines
                    if isinstance(command, (tuple, list)) and len(command) > 2
                    and isinstance(command[2], dict) and command[2].get('esg_standalone_service_id')
                }
                order_lines += [
                    fields.Command.create(row._prepare_sale_line())
                    for row in lead.esg_standalone_service_ids
                    if row.id not in existing_standalone_ids
                ]
                if order_lines:
                    vals['order_line'] = order_lines
                if lead.esg_boq_client_rate and lead.esg_boq_total_price:
                    vals.setdefault('esg_deal_rate_factor',
                                    lead.esg_boq_client_rate / lead.esg_boq_total_price)
            result.append(vals)
        orders = super().create(result)
        plain = orders.filtered(lambda order: not order.esg_present_service_lines_as_bundle)
        plain._esg_land_on_client_rate()
        plain._esg_apply_event_package()
        return orders

    def _esg_apply_event_package(self):
        """Fold the scope lines into one all-inclusive line when the client asked.

        Per head, the line is the guest count at the package rate per guest;
        lump sum, it is one line at the total. Standalone services stay on
        their own lines, and the BOQ behind the package is untouched.
        """
        package = self.env.ref('custom_crm_sales.product_esg_event_package',
                               raise_if_not_found=False)
        for order in self:
            lead = order.opportunity_id
            if not lead or not package or lead.esg_cat_mode != 'event' \
                    or lead.esg_evt_layout != 'package':
                continue
            scope = order.order_line.filtered(lambda line: line.esg_service_requirement_id)
            source = scope.filtered(lambda line: not line.display_type)
            if not source:
                continue
            tax_field = 'tax_ids' if 'tax_ids' in source._fields else 'tax_id'
            if len({tuple(sorted(line[tax_field].ids)) for line in source}) > 1:
                raise ValidationError(_(
                    'These lines carry different taxes, so they cannot be shown as one '
                    'package. Align the product taxes or quote itemised lines.'))
            total = sum(source.mapped('price_subtotal'))
            guests = lead.esg_evt_guests if lead.esg_evt_pricing == 'per_head' else 0
            qty = guests or 1
            price = order.currency_id.round(total / qty)
            included = [line.name.split('\n')[0].strip() for line in source if line.name]
            name = lead.esg_bundle_description or _('All-inclusive event catering package')
            if guests:
                name = _('%(name)s for %(guests)s guests', name=name, guests=guests)
            if included:
                name += '\n' + _('Includes: %s', '; '.join(included))
            self.env['sale.order.line'].create({
                'order_id': order.id,
                'sequence': min(source.mapped('sequence') or [10]),
                'product_id': package.id,
                'name': name,
                'product_uom_qty': qty,
                'price_unit': price,
                'technical_price_unit': price,
                tax_field: [fields.Command.set(source[0][tax_field].ids)],
                'analytic_distribution': source[0].analytic_distribution,
            })
            scope.unlink()


class ManpowerServiceProducts(models.Model):
    _inherit = 'crm.manpower.requirement'

    @api.constrains('product_id', 'lead_id')
    def _check_classified_trade(self):
        for row in self.filtered('product_id'):
            tags=row.product_id.esg_service_type_ids
            if tags and row.lead_id.esg_service_type_id not in tags:
                raise ValidationError(_('Select a trade product assigned to this Enquiry Service Type.'))

    @api.model_create_multi
    def create(self, vals_list):
        rows = super().create(vals_list)
        rows.filtered('product_id')._esg_sync_boq_line()
        return rows

    def write(self, values):
        old_product_leads = []
        if 'product_id' in values:
            old_product_leads = [(row.lead_id, row.product_id) for row in self if row.product_id and row.product_id.id != values.get('product_id')]
        result = super().write(values)
        if {'product_id', 'quantity', 'product_uom_id', 'hours_per_day',
                'minimum_billable_hours', 'billing_basis', 'lead_id'} & values.keys():
            self.filtered('product_id')._esg_sync_boq_line()
        for lead, old_product in old_product_leads:
            lead._esg_boq_remove_line_if_unused(old_product)
        return result

    def unlink(self):
        leads_products = [(row.lead_id, row.product_id) for row in self if row.product_id]
        result = super().unlink()
        for lead, product in leads_products:
            if lead.exists():
                lead._esg_boq_remove_line_if_unused(product)
        return result

    def _esg_sync_boq_line(self):
        """Selecting a trade product here auto-adds it to the opportunity's BOQ. See
        crm.lead._esg_boq_ensure_line_for_product."""
        for row in self:
            if row.product_id and row.lead_id:
                line = row.lead_id._esg_boq_ensure_line_for_product(
                    row.product_id, row.quantity, row.product_uom_id)
                row.esg_boq_line_id = line




