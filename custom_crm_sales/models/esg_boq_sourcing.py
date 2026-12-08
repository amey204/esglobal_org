# -*- coding: utf-8 -*-
"""Where a BOQ line's cost came from, and whether the vendor may be used.

Two things a cost needs to carry that it did not.

PROVENANCE. Six months after a quotation goes out, someone asks why a joining
ticket was priced at 450. ``esg_cost_basis`` held free text, so the answer was
whatever a user happened to type, or nothing. It is now structured - what kind
of price it was, from whom, with what reference, on what date - so the line can
be defended without reopening anything.

COMPLIANCE. ES Global already records trade licence expiry for KYC, and it is
the same fact for a vendor. Sourcing subcontracted labour in the UAE from a
company whose licence has lapsed is a real exposure, so an expired licence
blocks the line and the override is recorded, the way a below-margin price
already is. A licence that expires part-way through the job is allowed but
flagged, because that is the case that bites quietly.

The licence field lives in esglobal_kyc, which depends on THIS module, so it
is read defensively rather than declared as a dependency - the reverse would
be circular.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

ESG_PRICE_SOURCE = [
    ('contract', 'Contract rate card'),
    ('pricelist', 'Vendor price list'),
    ('quote', 'Vendor quote'),
    ('tariff', 'Published tariff'),
    ('last_po', 'Last purchase'),
    ('internal', 'Internal base price'),
    ('intercompany', 'Group transfer rate'),
    ('manual', 'Entered by hand'),
]


class EsgBoqLineSourcing(models.Model):
    _inherit = 'esg.boq.line'

    esg_cost_nature = fields.Selection(
        related='product_id.product_tmpl_id.esg_cost_nature',
        string='Cost Nature', readonly=True, store=True)

    # -- Provenance --------------------------------------------------------
    esg_price_source = fields.Selection(
        ESG_PRICE_SOURCE, string='Price Source', readonly=True, copy=False,
        help='What kind of price this is. Set when a price is taken from a '
             'vendor, a quote or a tariff; left empty when someone typed one.')
    esg_price_source_ref = fields.Char(
        string='Price Reference', readonly=True, copy=False,
        help='The rate card, quote or purchase order this price came from.')
    esg_price_source_date = fields.Date(
        string='Priced On', readonly=True, copy=False)
    esg_price_provenance = fields.Char(
        string='Where This Price Came From', compute='_compute_esg_price_provenance',
        help='The one line that answers "why is this 450?" six months later.')

    @api.depends('esg_price_source', 'esg_price_source_ref', 'esg_price_source_date',
                 'esg_vendor_id', 'esg_valid_until')
    def _compute_esg_price_provenance(self):
        labels = dict(ESG_PRICE_SOURCE)
        for line in self:
            if not line.esg_price_source:
                line.esg_price_provenance = _('Entered by hand')
                continue
            parts = [labels.get(line.esg_price_source, '')]
            if line.esg_vendor_id:
                parts.append(line.esg_vendor_id.display_name)
            if line.esg_price_source_ref:
                parts.append(line.esg_price_source_ref)
            if line.esg_price_source_date:
                parts.append(fields.Date.to_string(line.esg_price_source_date))
            line.esg_price_provenance = ' · '.join(p for p in parts if p)

    # -- Vendor compliance -------------------------------------------------
    esg_vendor_licence_state = fields.Selection(
        [('na', 'Not applicable'),
         ('unknown', 'Not recorded'),
         ('valid', 'Valid'),
         ('expiring', 'Expires soon'),
         ('expired', 'Expired')],
        string='Vendor Licence', compute='_compute_esg_vendor_licence',
        help='Read from the vendor contact. An expired trade licence blocks '
             'the line until someone overrides it with a reason.')
    esg_vendor_licence_expiry = fields.Date(
        string='Licence Expiry', compute='_compute_esg_vendor_licence')
    esg_vendor_blocked = fields.Boolean(
        string='Vendor Blocked', compute='_compute_esg_vendor_licence')
    esg_vendor_override_reason = fields.Text(
        string='Compliance Override', readonly=True, copy=False)
    esg_vendor_override_by = fields.Many2one(
        'res.users', string='Overridden By', readonly=True, copy=False)

    @api.depends('esg_vendor_id', 'esg_source_type', 'esg_vendor_override_reason')
    def _compute_esg_vendor_licence(self):
        for line in self:
            vendor = line.esg_vendor_id
            if line.esg_source_type != 'vendor' or not vendor:
                line.esg_vendor_licence_state = 'na'
                line.esg_vendor_licence_expiry = False
                line.esg_vendor_blocked = False
                continue
            # esglobal_kyc owns these; it depends on this module, so it may
            # not be installed and must never be assumed.
            state = 'unknown'
            expiry = False
            if 'esg_licence_state' in vendor._fields:
                state = vendor.esg_licence_state or 'unknown'
            if 'esg_kyc_licence_expiry' in vendor._fields:
                expiry = vendor.esg_kyc_licence_expiry
            line.esg_vendor_licence_state = state
            line.esg_vendor_licence_expiry = expiry
            line.esg_vendor_blocked = (
                state == 'expired' and not line.esg_vendor_override_reason)

    # -- What we actually paid last time ------------------------------------
    esg_last_paid = fields.Monetary(
        string='Last Paid (avg)', currency_field='currency_id',
        compute='_compute_esg_last_paid',
        help='Average unit price on recent purchase orders for this item from '
             'this vendor. A vendor who quotes 450 and invoices 478 shows it '
             'here, before the margin is committed.')
    esg_last_paid_count = fields.Integer(
        string='Purchases', compute='_compute_esg_last_paid')
    esg_last_paid_drift = fields.Float(
        string='Drift vs Quoted %', compute='_compute_esg_last_paid', digits=(16, 1))

    @api.depends('product_id', 'esg_vendor_id', 'unit_cost')
    def _compute_esg_last_paid(self):
        for line in self:
            line.esg_last_paid = 0.0
            line.esg_last_paid_count = 0
            line.esg_last_paid_drift = 0.0
            if not line.product_id or not line.esg_vendor_id:
                continue
            orders = self.env['purchase.order.line'].sudo().search([
                ('product_id', '=', line.product_id.id),
                ('order_id.partner_id', '=', line.esg_vendor_id.id),
                ('order_id.state', 'in', ('purchase', 'done')),
            ], order='id desc', limit=5)
            if not orders:
                continue
            prices = [o.price_unit for o in orders if o.price_unit]
            if not prices:
                continue
            average = sum(prices) / len(prices)
            line.esg_last_paid = average
            line.esg_last_paid_count = len(prices)
            if line.unit_cost:
                line.esg_last_paid_drift = (average - line.unit_cost) / line.unit_cost * 100.0

    # -- Guards -------------------------------------------------------------
    @api.constrains('esg_vendor_id', 'esg_source_type', 'esg_vendor_override_reason')
    def _check_esg_vendor_licence(self):
        for line in self:
            if line.esg_vendor_blocked:
                raise ValidationError(_(
                    '%(vendor)s cannot be used: their trade licence expired on '
                    '%(date)s.\n\nUse another vendor, or record an override with '
                    'a reason on the line.',
                    vendor=line.esg_vendor_id.display_name,
                    date=line.esg_vendor_licence_expiry or _('an unrecorded date')))

    def action_esg_override_compliance(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Override Vendor Compliance'),
            'res_model': 'esg.vendor.compliance.override',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_boq_line_id': self.id},
        }

    def _esg_apply_vendor_price(self, vendor, price, source, ref=None,
                                valid_until=None, priced_on=None):
        """One way in for a sourced price, so provenance can never be skipped.

        Everything that puts a vendor rate on a line goes through here - the
        comparison screen, the RFQ, the auto-fill - because a price written by
        any other route arrives with no record of where it came from, which is
        exactly the gap this is meant to close.
        """
        self.ensure_one()
        self.write({
            'esg_source_type': 'vendor' if vendor else 'internal',
            'esg_vendor_id': vendor.id if vendor else False,
            'unit_cost': price,
            'esg_price_source': source,
            'esg_price_source_ref': ref or False,
            'esg_price_source_date': priced_on or fields.Date.context_today(self),
            'esg_valid_until': valid_until or False,
            'esg_cost_basis': False,
        })
        return self


class EsgVendorComplianceOverride(models.TransientModel):
    _name = 'esg.vendor.compliance.override'
    _description = 'Override an Expired Vendor Licence'

    boq_line_id = fields.Many2one('esg.boq.line', required=True, ondelete='cascade')
    vendor_id = fields.Many2one(related='boq_line_id.esg_vendor_id', readonly=True)
    expiry = fields.Date(related='boq_line_id.esg_vendor_licence_expiry', readonly=True)
    reason = fields.Text(
        string='Reason', required=True,
        help='Why this vendor may still be used - a renewal already filed, a '
             'one-off under an existing PO, a client instruction. Recorded on '
             'the line and in the opportunity history.')

    def action_override(self):
        self.ensure_one()
        reason = (self.reason or '').strip()
        if not reason:
            raise UserError(_('Record why this vendor may still be used.'))
        self.boq_line_id.write({
            'esg_vendor_override_reason': reason,
            'esg_vendor_override_by': self.env.user.id,
        })
        self.boq_line_id.lead_id.message_post(body=_(
            'Compliance override on %(product)s: %(vendor)s has an expired trade '
            'licence (%(date)s) and was allowed by %(user)s.<br/>Reason: %(reason)s',
            product=self.boq_line_id.product_id.display_name or _('a BOQ line'),
            vendor=self.vendor_id.display_name,
            date=self.expiry or _('unrecorded'),
            user=self.env.user.display_name,
            reason=reason))
        return {'type': 'ir.actions.act_window_close'}
