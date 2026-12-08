# -*- coding: utf-8 -*-
"""Compare the vendors who could supply one BOQ line.

Two half-comparisons existed and did not talk to each other: this wizard read
the vendor price lists, while esg.crm.vendor.rfq compared live quote replies
and already worked out a best price. A buyer wants one screen.

The screen is built around one correction, which is the reason it is worth
having at all: **the cheapest unit price is frequently not the cheapest line**.
A vendor who prices at 432 but only from 10 units costs more on a 5-unit job
than one at 450, and a minimum charge does the same thing. Sorting on unit
price - which is what comparing by eye does - picks the wrong vendor in
exactly the cases where it matters. So every row carries the total for THIS
line, in the deal's currency, and the rows sort on that.

Rows that cannot actually be used are shown rather than hidden, because
knowing a cheaper vendor exists but is blocked is itself the answer: you can
go and renew their licence.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .esg_cost_nature import ESG_COST_NATURE

# How many past purchase orders to average for "last paid".
ESG_LAST_PAID_SAMPLE = 5


class EsgVendorPricePick(models.TransientModel):
    _name = 'esg.vendor.price.pick'
    _description = 'Compare Vendors for a BOQ Line'

    # The same comparison serves both BOQs. A service's standard BOQ is costed
    # from the same vendors as a deal's, so binding this to the opportunity
    # line alone left the product able to name a vendor but never to compare
    # them - which is where the standard rate is actually decided.
    boq_line_id = fields.Many2one('esg.boq.line', ondelete='cascade')
    bom_line_id = fields.Many2one('esg.service.bom.line', ondelete='cascade')
    product_id = fields.Many2one(
        'product.product', compute='_compute_esg_target', readonly=True)
    company_id = fields.Many2one(
        'res.company', compute='_compute_esg_target', readonly=True)
    currency_id = fields.Many2one(
        'res.currency', compute='_compute_esg_target', readonly=True)
    quantity = fields.Float(compute='_compute_esg_target', readonly=True)
    esg_cost_nature = fields.Selection(
        ESG_COST_NATURE, compute='_compute_esg_target', readonly=True)
    on_product = fields.Boolean(
        compute='_compute_esg_target',
        help='True when comparing for a service\'s standard BOQ rather than a '
             'deal. An RFQ belongs to an opportunity, so it is not offered here.')

    @api.depends('boq_line_id', 'bom_line_id')
    def _compute_esg_target(self):
        for wizard in self:
            deal = wizard.boq_line_id
            std = wizard.bom_line_id
            wizard.on_product = bool(std and not deal)
            if deal:
                wizard.product_id = deal.product_id
                wizard.company_id = deal.company_id or self.env.company
                wizard.currency_id = deal.currency_id
                wizard.quantity = deal.quantity
                wizard.esg_cost_nature = deal.esg_cost_nature
            elif std:
                template = std.product_tmpl_id
                wizard.product_id = std.component_id
                wizard.company_id = template.company_id or self.env.company
                wizard.currency_id = std.currency_id
                wizard.quantity = std.quantity
                wizard.esg_cost_nature = template.esg_cost_nature
            else:
                wizard.product_id = False
                wizard.company_id = self.env.company
                wizard.currency_id = self.env.company.currency_id
                wizard.quantity = 1.0
                wizard.esg_cost_nature = False

    @api.constrains('boq_line_id', 'bom_line_id')
    def _check_one_target(self):
        for wizard in self:
            if bool(wizard.boq_line_id) == bool(wizard.bom_line_id):
                raise ValidationError(_(
                    'Compare vendors for one line: either a deal\'s BOQ line or '
                    "a service's standard BOQ line, not both and not neither."))
    needed_by = fields.Date(
        string='Needed By',
        help='Used to judge lead time. The cheapest vendor is no use if they '
             'cannot deliver until after the job starts.')
    line_ids = fields.One2many(
        'esg.vendor.price.pick.line', 'wizard_id', string='Vendors')
    best_line_id = fields.Many2one('esg.vendor.price.pick.line', string='Recommended')
    verdict = fields.Html(string='Verdict', compute='_compute_verdict')
    has_prices = fields.Boolean(compute='_compute_verdict')

    @api.depends('line_ids', 'best_line_id')
    def _compute_verdict(self):
        for wizard in self:
            usable = wizard.line_ids.filtered(lambda l: l.usable)
            wizard.has_prices = bool(usable)
            best = wizard.best_line_id
            if not best:
                wizard.verdict = _(
                    '<strong>No usable price.</strong> Request quotes from the '
                    'vendors below, or enter a cost by hand.')
                continue
            cheaper = wizard.line_ids.filtered(
                lambda l: l.unit_price_company
                and best.unit_price_company
                and l.unit_price_company < best.unit_price_company
                and l != best)
            text = _(
                '<strong>%(vendor)s — %(total)s for this line.</strong> %(why)s',
                vendor=best.vendor_id.display_name,
                total='%.2f %s' % (best.total_for_line, wizard.currency_id.name or ''),
                why=best.recommend_reason or '')
            if cheaper:
                # Say why each is not the pick, accurately. Calling a vendor
                # "unusable" when it is merely dearer on this quantity is the
                # kind of wrong that makes people stop believing the screen.
                text += _(
                    '<br/>%(n)s vendor(s) show a lower unit price and are not '
                    'the pick: %(detail)s',
                    n=len(cheaper),
                    detail='; '.join(
                        '%s (%s)' % (c.vendor_id.display_name, c._esg_why_not(best))
                        for c in cheaper))
            wizard.verdict = text

    @api.model_create_multi
    def create(self, vals_list):
        wizards = super().create(vals_list)
        wizards._esg_load()
        return wizards

    @api.onchange('needed_by')
    def _onchange_needed_by(self):
        self._esg_load()

    # ------------------------------------------------------------------
    def _esg_load(self):
        """Gather every vendor who could supply this, priced or not."""
        Line = self.env['esg.vendor.price.pick.line']
        for wizard in self:
            wizard.line_ids = [fields.Command.clear()]
            product = wizard.product_id
            if not product:
                continue
            rows = []
            seen_vendors = self.env['res.partner']
            for seller in wizard._esg_sellers(product):
                rows.append(wizard._esg_row_from_seller(seller))
                seen_vendors |= seller.partner_id
            # Vendors we have bought this from before but who have no price on
            # file. Without these the screen quietly implies nobody else can
            # supply it, which is how a usable alternative goes unasked.
            for vendor in wizard._esg_past_vendors(product) - seen_vendors:
                rows.append(wizard._esg_row_bare(vendor))
                seen_vendors |= vendor
            if not rows:
                continue
            created = Line.create([dict(r, wizard_id=wizard.id) for r in rows])
            usable = created.filtered(lambda l: l.usable)
            best = min(usable, key=lambda l: l.total_for_line, default=False)
            # A contract beats a cheaper spot price: it was compared at tender,
            # and breaking it to save a little on one deal is not the buyer's
            # call to make silently.
            contracted = usable.filtered(lambda l: l.price_source == 'contract')
            if contracted:
                best = min(contracted, key=lambda l: l.total_for_line)
            if best:
                best.is_best = True
                wizard.best_line_id = best.id

    def _esg_sellers(self, product):
        self.ensure_one()
        company = self.company_id or self.env.company
        return self.env['product.supplierinfo'].sudo().search([
            '|', ('product_id', '=', product.id),
            ('product_tmpl_id', '=', product.product_tmpl_id.id),
            '|', ('company_id', '=', False), ('company_id', '=', company.id),
        ], order='sequence, price')

    def _esg_past_vendors(self, product):
        self.ensure_one()
        lines = self.env['purchase.order.line'].sudo().search([
            ('product_id', '=', product.id),
            ('order_id.state', 'in', ('purchase', 'done')),
        ], order='id desc', limit=40)
        return lines.mapped('order_id.partner_id')

    def _esg_row_from_seller(self, seller):
        self.ensure_one()
        today = fields.Date.context_today(self)
        qty = self.quantity or 1.0
        # Convert into the deal's currency. Comparing AED against USD by the
        # raw number is not a comparison at all.
        price = seller.price
        source_currency = seller.currency_id
        if source_currency and self.currency_id and source_currency != self.currency_id:
            price = source_currency._convert(
                seller.price, self.currency_id,
                self.company_id or self.env.company, today)
        below_min = bool(seller.min_qty and qty < seller.min_qty)
        charged_qty = max(qty, seller.min_qty or 0.0)
        expired = bool(seller.date_end and seller.date_end < today)
        # A contract is an agreement with THIS vendor for this item, so it is
        # marked on the price list entry. Taking it from the product's cost
        # nature marked every vendor of a contracted item as contracted,
        # including ones we hold no agreement with.
        contracted = seller.esg_is_contracted
        return {
            'vendor_id': seller.partner_id.id,
            'seller_id': seller.id,
            'price_source': 'contract' if contracted else 'pricelist',
            'source_ref': seller.esg_contract_ref or seller.product_code or '',
            'unit_price_vendor': seller.price,
            'vendor_currency_id': source_currency.id if source_currency else False,
            'unit_price_company': price,
            'min_qty': seller.min_qty,
            'below_min_qty': below_min,
            'charged_quantity': charged_qty,
            'total_for_line': price * charged_qty,
            'delay': seller.delay,
            'date_end': seller.date_end,
            'expired': expired,
        }

    def _esg_row_bare(self, vendor):
        self.ensure_one()
        return {
            'vendor_id': vendor.id,
            'price_source': False,
            'unit_price_company': 0.0,
            'total_for_line': 0.0,
            'no_price': True,
        }

    # ------------------------------------------------------------------
    def action_request_quotes(self):
        """Raise an RFQ to the vendors with nothing usable on file."""
        self.ensure_one()
        if self.on_product:
            raise UserError(_(
                'A request for quote belongs to an opportunity, and this is a '
                "service's standard BOQ. Add the service to a deal and request "
                'the quote from there, or enter the vendor price on the price '
                'list directly.'))
        targets = self.line_ids.filtered(lambda l: l.no_price or not l.usable)
        if not targets:
            raise UserError(_('Every vendor here already has a usable price.'))
        rfq = self.env['esg.crm.vendor.rfq'].create({
            'lead_id': self.boq_line_id.lead_id.id,
            'component_id': self.product_id.id,
            'quantity': self.quantity,
            'product_uom_id': self.boq_line_id.product_uom_id.id,
        })
        rfq.action_request_quote(vendor_ids=targets.mapped('vendor_id').ids)
        return {
            'type': 'ir.actions.act_window',
            'name': _('Request for Quote'),
            'res_model': 'esg.crm.vendor.rfq',
            'res_id': rfq.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_use_best(self):
        self.ensure_one()
        if not self.best_line_id:
            raise UserError(_('No vendor here has a usable price.'))
        return self.best_line_id.action_use_price()


class EsgVendorPricePickLine(models.TransientModel):
    _name = 'esg.vendor.price.pick.line'
    _description = 'A Vendor in the Comparison'
    _order = 'no_price, usable desc, total_for_line'

    wizard_id = fields.Many2one('esg.vendor.price.pick', required=True, ondelete='cascade')
    currency_id = fields.Many2one(related='wizard_id.currency_id', readonly=True)
    vendor_id = fields.Many2one('res.partner', string='Vendor', readonly=True)
    seller_id = fields.Many2one('product.supplierinfo', readonly=True)

    price_source = fields.Selection(
        [('contract', 'Contract rate card'), ('pricelist', 'Vendor price list')],
        string='Price From', readonly=True)
    source_ref = fields.Char(string='Reference', readonly=True)
    unit_price_vendor = fields.Float(string='Vendor Price', readonly=True)
    vendor_currency_id = fields.Many2one('res.currency', readonly=True)
    unit_price_company = fields.Monetary(
        string='Unit', currency_field='currency_id', readonly=True)
    min_qty = fields.Float(string='Min Qty', readonly=True)
    below_min_qty = fields.Boolean(readonly=True)
    charged_quantity = fields.Float(string='Charged Qty', readonly=True)
    total_for_line = fields.Monetary(
        string='Total for This Line', currency_field='currency_id', readonly=True,
        help='Unit price times the quantity actually billable, after any '
             'minimum quantity. This is what the rows are sorted on - the '
             'cheapest unit price is often not the cheapest line.')
    delay = fields.Integer(string='Lead (days)', readonly=True)
    date_end = fields.Date(string='Valid Until', readonly=True)
    expired = fields.Boolean(readonly=True)
    no_price = fields.Boolean(string='No Price on File', readonly=True)
    is_best = fields.Boolean(string='Recommended', readonly=True)

    licence_state = fields.Selection(
        [('unknown', 'Not recorded'), ('valid', 'Valid'),
         ('expiring', 'Expires soon'), ('expired', 'Expired')],
        string='Licence', compute='_compute_licence')
    licence_expiry = fields.Date(string='Licence Expiry', compute='_compute_licence')
    last_paid = fields.Monetary(
        string='Last Paid', currency_field='currency_id', compute='_compute_last_paid')
    last_paid_count = fields.Integer(string='Purchases', compute='_compute_last_paid')
    last_paid_drift = fields.Float(string='Drift %', compute='_compute_last_paid', digits=(16, 1))
    # Stored, because _order and the list's default_order sort on them, and a
    # field with no column cannot be ordered by. The green build did not catch
    # this: freshly created transient rows resolve from cache without ever
    # hitting SQL, so it only surfaces when the wizard is actually opened.
    late = fields.Boolean(string='Too Slow', compute='_compute_late', store=True)
    usable = fields.Boolean(compute='_compute_usable', store=True)
    blocked_reason = fields.Char(compute='_compute_usable', store=True)
    recommend_reason = fields.Char(compute='_compute_usable', store=True)

    @api.depends('vendor_id')
    def _compute_licence(self):
        for row in self:
            vendor = row.vendor_id
            row.licence_state = 'unknown'
            row.licence_expiry = False
            if not vendor:
                continue
            if 'esg_licence_state' in vendor._fields:
                row.licence_state = vendor.esg_licence_state or 'unknown'
            if 'esg_kyc_licence_expiry' in vendor._fields:
                row.licence_expiry = vendor.esg_kyc_licence_expiry

    @api.depends('vendor_id', 'unit_price_company')
    def _compute_last_paid(self):
        for row in self:
            row.last_paid = 0.0
            row.last_paid_count = 0
            row.last_paid_drift = 0.0
            product = row.wizard_id.product_id
            if not product or not row.vendor_id:
                continue
            po_lines = self.env['purchase.order.line'].sudo().search([
                ('product_id', '=', product.id),
                ('order_id.partner_id', '=', row.vendor_id.id),
                ('order_id.state', 'in', ('purchase', 'done')),
            ], order='id desc', limit=ESG_LAST_PAID_SAMPLE)
            prices = [p.price_unit for p in po_lines if p.price_unit]
            if not prices:
                continue
            row.last_paid = sum(prices) / len(prices)
            row.last_paid_count = len(prices)
            if row.unit_price_company:
                row.last_paid_drift = (
                    (row.last_paid - row.unit_price_company) / row.unit_price_company * 100.0)

    @api.depends('delay', 'wizard_id.needed_by')
    def _compute_late(self):
        today = fields.Date.context_today(self)
        for row in self:
            needed = row.wizard_id.needed_by
            row.late = bool(needed and row.delay and (needed - today).days < row.delay)

    @api.depends('no_price', 'expired', 'licence_state', 'late', 'price_source',
                 'below_min_qty', 'delay')
    def _compute_usable(self):
        for row in self:
            reason = False
            if row.no_price:
                reason = _('no price on file')
            elif row.licence_state == 'expired':
                reason = _('trade licence expired %s') % (row.licence_expiry or '')
            elif row.expired:
                reason = _('rate expired %s') % (row.date_end or '')
            elif row.late:
                reason = _('lead time of %s days misses the date') % row.delay
            row.blocked_reason = reason
            row.usable = not reason
            notes = []
            if row.price_source == 'contract':
                notes.append(_('contracted'))
            if row.licence_state == 'valid':
                notes.append(_('compliant'))
            if row.delay:
                notes.append(_('%s-day lead') % row.delay)
            row.recommend_reason = ', '.join(notes).capitalize() if notes else ''

    def _esg_why_not(self, best):
        """Why this row lost, in the reader's terms rather than the model's."""
        self.ensure_one()
        if self.blocked_reason:
            return self.blocked_reason
        if self.below_min_qty:
            return _('prices from %(min)s, this line is %(qty)s') % {
                'min': self.min_qty, 'qty': self.wizard_id.quantity}
        if best and self.total_for_line > best.total_for_line:
            return _('higher total for this quantity')
        if best and self.price_source != 'contract' and best.price_source == 'contract':
            return _('we hold a contract with %s') % best.vendor_id.display_name
        return _('not selected')

    # ------------------------------------------------------------------
    def action_use_price(self):
        self.ensure_one()
        if self.no_price:
            raise UserError(_(
                '%s has no price on file. Request a quote instead.',
                self.vendor_id.display_name))
        if self.licence_state == 'expired':
            raise UserError(_(
                "%(vendor)s's trade licence expired on %(date)s. Pick another "
                'vendor, or take the price and record a compliance override on '
                'the line.',
                vendor=self.vendor_id.display_name,
                date=self.licence_expiry or _('an unrecorded date')))
        if self.below_min_qty:
            # Not refused - buying up to the minimum is a legitimate choice -
            # but the line must bill what will actually be invoiced.
            self.wizard_id.boq_line_id.message_post(body=_(
                '%(vendor)s prices from %(min)s; this line is %(qty)s, so the '
                'cost is taken at the minimum.',
                vendor=self.vendor_id.display_name,
                min=self.min_qty, qty=self.wizard_id.quantity))
        wizard = self.wizard_id
        if wizard.boq_line_id:
            wizard.boq_line_id._esg_apply_vendor_price(
                vendor=self.vendor_id,
                price=self.unit_price_company,
                source=self.price_source or 'pricelist',
                ref=self.source_ref,
                valid_until=self.date_end,
            )
        else:
            # The standard BOQ has no provenance fields of its own - it is the
            # recipe, not a priced deal - so the vendor, the cost and the
            # validity are what carry across.
            wizard.bom_line_id.write({
                'esg_source_type': 'vendor',
                'esg_vendor_id': self.vendor_id.id,
                'unit_cost': self.unit_price_company,
                'esg_valid_until': self.date_end or False,
                'esg_price_type': 'fixed' if self.date_end else 'dynamic',
            })
        return {'type': 'ir.actions.act_window_close'}

    def action_request_quote(self):
        self.ensure_one()
        wizard = self.wizard_id
        if wizard.on_product:
            raise UserError(_(
                'A request for quote belongs to an opportunity. Add this '
                "service to a deal to request one, or record the vendor's "
                'price on their price list.'))
        rfq = self.env['esg.crm.vendor.rfq'].create({
            'lead_id': wizard.boq_line_id.lead_id.id,
            'component_id': wizard.product_id.id,
            'quantity': wizard.quantity,
            'product_uom_id': wizard.boq_line_id.product_uom_id.id,
        })
        rfq.action_request_quote(vendor_ids=self.vendor_id.ids)
        return {
            'type': 'ir.actions.act_window',
            'name': _('Request for Quote'),
            'res_model': 'esg.crm.vendor.rfq',
            'res_id': rfq.id,
            'view_mode': 'form',
            'target': 'current',
        }
