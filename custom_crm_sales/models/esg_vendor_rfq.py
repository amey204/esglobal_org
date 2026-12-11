# -*- coding: utf-8 -*-
# Part of custom_crm_sales. See LICENSE file for full copyright and licensing details.
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError


class EsgCrmVendorRfq(models.Model):
    """A request for quote raised from an opportunity for one BOM component. Vendors already
    holding an active price list entry (product.supplierinfo) for the component are filled in
    immediately; other vendors are actually emailed. Matches the manager artifact's "Vendor
    quotes" tab: request once, compare replies, then apply the selected vendor's rate onto the
    opportunity's BOQ component line(s) for that same component.
    """
    _name = 'esg.crm.vendor.rfq'
    _description = 'CRM Vendor RFQ'
    _order = 'id desc'
    _check_company_auto = True

    lead_id = fields.Many2one('crm.lead', string='Opportunity', required=True, ondelete='cascade', index=True, check_company=True)
    company_id = fields.Many2one(related='lead_id.company_id', store=True)
    currency_id = fields.Many2one(related='company_id.currency_id', readonly=True)
    name = fields.Char(string='Reference', required=True, copy=False, readonly=True, default=lambda self: _('New'))
    component_id = fields.Many2one(
        'product.product', string='Component', required=True, check_company=True, ondelete='restrict',
        help='The BOM component being priced.',
    )
    quantity = fields.Float(string='Qty', default=1.0, required=True)
    product_uom_id = fields.Many2one('uom.uom', string='Unit of Measure')
    request_date = fields.Date(string='Requested On', default=fields.Date.context_today, readonly=True)
    state = fields.Selection(
        [('draft', 'Draft'), ('sent', 'Sent'), ('applied', 'Applied')],
        default='draft', string='Status', readonly=True, copy=False,
    )
    line_ids = fields.One2many('esg.crm.vendor.rfq.line', 'rfq_id', string='Vendor Quotes', copy=False)
    selected_line_id = fields.Many2one(
        'esg.crm.vendor.rfq.line', string='Selected Vendor',
        domain="[('rfq_id', '=', id)]",
        help='Which vendor quote to apply onto the opportunity\'s BOQ.',
    )
    reply_count = fields.Integer(compute='_compute_reply_count')
    line_count = fields.Integer(compute='_compute_reply_count')

    @api.depends('line_ids.status')
    def _compute_reply_count(self):
        for rfq in self:
            rfq.line_count = len(rfq.line_ids)
            rfq.reply_count = len(rfq.line_ids.filtered(lambda l: l.status in ('price_list', 'replied')))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            lead_id = vals.get('lead_id') or self.env.context.get('default_lead_id')
            if lead_id:
                self.env['crm.lead'].browse(lead_id).check_access('write')
            if not vals.get('name') or vals['name'] == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('esg.crm.vendor.rfq') or _('New')
        return super().create(vals_list)

    def write(self, values):
        if values.get('lead_id'):
            self.env['crm.lead'].browse(values['lead_id']).check_access('write')
        return super().write(values)

    def _check_access(self, operation):
        result = super()._check_access(operation)
        if result or self.env.su or not self:
            return result
        access_operation = 'read' if operation == 'read' else 'write'
        inaccessible = self.sudo().filtered(
            lambda rfq: not rfq.lead_id.with_env(self.env).has_access(access_operation)
        ).with_env(self.env)
        if inaccessible:
            return inaccessible, lambda: AccessError(_('You cannot access vendor quotes for this CRM opportunity.'))
        return None

    def _candidate_vendors(self):
        """Vendors to consider for this component: every supplier that has ever priced it
        (active price list or not), so a lapsed vendor can be re-quoted."""
        self.ensure_one()
        return self.component_id.seller_ids.mapped('partner_id')

    def action_esg_open_lead(self):
        """Go back to the opportunity this quote was split from.

        Split RFQ is reached from inside the BOQ dialog, so the quote opens
        with nothing on screen pointing back; closing it is the only exit and
        it is not obvious that it returns rather than discards.
        """
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'crm.lead',
            'res_id': self.lead_id.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_request_quote(self, vendor_ids=None):
        """(Re)build the vendor lines for this RFQ: vendors with a currently active price
        list entry are filled in directly (no email needed); any other vendor passed in
        `vendor_ids` - or, if none given, every vendor that has ever priced this component -
        is actually emailed and recorded as awaiting a reply.
        """
        self.ensure_one()
        self.check_access('write')
        today = fields.Date.context_today(self)
        vendors = self.env['res.partner'].browse(vendor_ids) if vendor_ids else self._candidate_vendors()
        self.line_ids.filtered(lambda l: l.status == 'awaiting_reply' and not l.vendor_id in vendors).unlink()
        existing_vendors = self.line_ids.mapped('vendor_id')
        emailed = self.env['res.partner']
        for vendor in vendors - existing_vendors:
            supplierinfo = self.component_id.seller_ids.filtered(
                lambda s: s.partner_id == vendor and (not s.date_end or s.date_end >= today)
            )[:1]
            if supplierinfo:
                self.env['esg.crm.vendor.rfq.line'].create({
                    'rfq_id': self.id, 'vendor_id': vendor.id, 'source_type': 'contract',
                    'status': 'price_list', 'unit_price': supplierinfo.price,
                    'valid_until': supplierinfo.date_end,
                })
            else:
                self.env['esg.crm.vendor.rfq.line'].create({
                    'rfq_id': self.id, 'vendor_id': vendor.id, 'source_type': 'rfq',
                    'status': 'awaiting_reply',
                })
                emailed += vendor
        if emailed:
            self._send_rfq_email(emailed)
        self.state = 'sent'
        return True

    def _send_rfq_email(self, vendors):
        self.ensure_one()
        subject = _('Request for Quote — %(component)s (%(qty)s)', component=self.component_id.display_name, qty=self.quantity)
        body = _(
            'Dear Supplier,<br/><br/>Please send us your best rate for the following, referencing %(ref)s in your reply:'
            '<br/><br/><b>%(component)s</b> — Qty: %(qty)s<br/><br/>Thank you.',
            ref=self.name, component=self.component_id.display_name, qty=self.quantity,
        )
        for vendor in vendors.filtered('email'):
            mail = self.env['mail.mail'].sudo().create({
                'subject': subject, 'body_html': body, 'email_to': vendor.email,
                'model': self._name, 'res_id': self.id,
            })
            mail.send(raise_exception=False)

    def action_apply_selected_rate(self):
        self.ensure_one()
        self.check_access('write')
        line = self.selected_line_id
        if not line:
            raise UserError(_('Select a vendor quote to apply first.'))
        if line.status not in ('price_list', 'replied'):
            raise UserError(_('Record the vendor\'s reply (price and validity) before applying it.'))
        components = self.lead_id.esg_boq_line_ids.mapped('component_line_ids').filtered(
            lambda c: c.component_id == self.component_id
        )
        components.write({
            'source_type': 'vendor', 'vendor_id': line.vendor_id.id,
            'unit_cost': line.unit_price, 'valid_until': line.valid_until,
            'cost_basis': _('Vendor quote %s', self.name), 'rfq_id': self.id,
        })
        # A straightforward service (launch hire, pilotage) is one BOQ line
        # with no components behind it. The quote used to find nothing to
        # write to and still report Applied. Price the line itself.
        plain_lines = self.lead_id.esg_boq_line_ids.filtered(
            lambda l: l.product_id == self.component_id and not l.component_line_ids)
        if plain_lines:
            plain_lines.write({
                'esg_source_type': 'vendor', 'esg_vendor_id': line.vendor_id.id,
                'unit_cost': line.unit_price, 'esg_valid_until': line.valid_until,
                'esg_cost_basis': _('Vendor quote %s', self.name),
            })
        if not components and not plain_lines:
            raise UserError(_(
                '%(component)s is not on this opportunity, as a service line or as a '
                'component of one, so there is nothing to apply the rate to. Add it on '
                'Service Required & BOQ first.', component=self.component_id.display_name))
        self.state = 'applied'
        return True

    def action_create_purchase_order(self):
        """Create an actual Purchase Order for the selected vendor's quoted rate -
        matches the artifact's "Create Purchase Order" button on the Vendor Quotes tab,
        which the artifact itself only mocks with a fake reference string; here it's a
        real purchase.order, linked back to this opportunity via 'origin' and to the
        RFQ line it came from so it's traceable both ways."""
        self.ensure_one()
        self.check_access('write')
        line = self.selected_line_id
        if not line:
            raise UserError(_('Select a vendor quote to create a Purchase Order for.'))
        if line.status not in ('price_list', 'replied') or not line.unit_price:
            raise UserError(_('Record the vendor\'s reply (price) before creating a Purchase Order.'))
        if line.purchase_order_id:
            return self._esg_open_purchase_order(line.purchase_order_id)
        uom = self.product_uom_id or self.component_id.uom_id
        # Creating a Purchase Order is a cross-app action from the Sales side; a
        # salesperson is not expected to also hold Purchase app access, so this one
        # write goes through sudo() - the action itself stays gated by the write-access
        # check on the opportunity just above.
        po = self.env['purchase.order'].sudo().create({
            'partner_id': line.vendor_id.id,
            'company_id': self.company_id.id,
            'origin': self.lead_id.esg_enquiry_number or self.lead_id.name,
            'order_line': [(0, 0, {
                'product_id': self.component_id.id,
                'name': self.component_id.display_name,
                'product_qty': self.quantity,
                'product_uom_id': uom.id,
                'price_unit': line.unit_price,
            })],
        })
        line.sudo().purchase_order_id = po.id
        self.lead_id.message_post(body=_(
            'Purchase Order %(po)s created for %(vendor)s: %(component)s × %(qty)s at %(rate)s.',
            po=po.name, vendor=line.vendor_id.display_name, component=self.component_id.display_name,
            qty=self.quantity, rate=line.unit_price,
        ), subtype_xmlid='mail.mt_note')
        return self._esg_open_purchase_order(po)

    def _esg_open_purchase_order(self, po):
        return {
            'type': 'ir.actions.act_window', 'name': _('Purchase Order'),
            'res_model': 'purchase.order', 'res_id': po.id, 'view_mode': 'form',
        }


class EsgCrmVendorRfqLine(models.Model):
    _name = 'esg.crm.vendor.rfq.line'
    _description = 'CRM Vendor RFQ Line'
    _order = 'rfq_id, unit_price'

    rfq_id = fields.Many2one('esg.crm.vendor.rfq', required=True, ondelete='cascade', index=True)
    lead_id = fields.Many2one(related='rfq_id.lead_id', store=True, readonly=True)
    currency_id = fields.Many2one(related='rfq_id.currency_id', readonly=True)
    vendor_id = fields.Many2one('res.partner', string='Vendor', required=True, domain=[('supplier_rank', '>', 0)])
    source_type = fields.Selection(
        [('contract', 'Rate Contract'), ('rfq', 'RFQ')], required=True, default='rfq',
        help='Rate Contract: filled from the component\'s active vendor price list, no email needed. '
             'RFQ: an email was sent and we are waiting for the vendor\'s reply.',
    )
    status = fields.Selection(
        [('price_list', 'Price List'), ('awaiting_reply', 'Awaiting Reply'),
         ('replied', 'Replied'), ('expired', 'Expired')],
        default='awaiting_reply', required=True,
    )
    unit_price = fields.Monetary(currency_field='currency_id')
    total = fields.Monetary(currency_field='currency_id', compute='_compute_total', store=True)
    valid_until = fields.Date(string='Valid / Arrival')
    is_expired = fields.Boolean(compute='_compute_is_expired')
    is_best_price = fields.Boolean(compute='_compute_is_best_price')
    attachment_ids = fields.Many2many('ir.attachment', string='Quote Document')
    purchase_order_id = fields.Many2one(
        'purchase.order', string='Purchase Order', readonly=True, copy=False,
        help='Set once "Create Purchase Order" has been used on this vendor quote.',
    )

    @api.depends('rfq_id.quantity', 'unit_price')
    def _compute_total(self):
        for line in self:
            line.total = line.unit_price * (line.rfq_id.quantity or 1.0)

    @api.depends('valid_until')
    def _compute_is_expired(self):
        today = fields.Date.context_today(self)
        for line in self:
            line.is_expired = bool(line.valid_until) and line.valid_until < today

    @api.depends('rfq_id.line_ids.status', 'rfq_id.line_ids.unit_price')
    def _compute_is_best_price(self):
        for line in self:
            priced = line.rfq_id.line_ids.filtered(lambda l: l.status in ('price_list', 'replied') and l.unit_price > 0)
            line.is_best_price = bool(priced) and line == priced.sorted('unit_price')[0]

    def _check_access(self, operation):
        result = super()._check_access(operation)
        if result or self.env.su or not self:
            return result
        access_operation = 'read' if operation == 'read' else 'write'
        inaccessible = self.sudo().filtered(
            lambda line: not line.rfq_id.lead_id.with_env(self.env).has_access(access_operation)
        ).with_env(self.env)
        if inaccessible:
            return inaccessible, lambda: AccessError(_('You cannot access this vendor quote.'))
        return None

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            rfq_id = vals.get('rfq_id') or self.env.context.get('default_rfq_id')
            if rfq_id:
                self.env['esg.crm.vendor.rfq'].browse(rfq_id).lead_id.check_access('write')
        return super().create(vals_list)

    def write(self, values):
        if values.get('rfq_id'):
            self.env['esg.crm.vendor.rfq'].browse(values['rfq_id']).lead_id.check_access('write')
        return super().write(values)

    def action_record_reply(self):
        """Mark a vendor's RFQ line as replied - call after manually entering their quoted
        price, validity and (optionally) attaching their reply."""
        for line in self:
            line.check_access('write')
            if line.source_type != 'rfq':
                raise UserError(_('Only an emailed RFQ line can be marked as replied.'))
            if not line.unit_price:
                raise UserError(_('Enter the quoted unit price before recording the reply.'))
            line.status = 'replied'
        return True
