"""Gate 3: the confirmation document is on file before the order exists.

The ECS process makes the win conditional on a document -- the catering
service contract or client PO for Industrial Catering, the signed booking
confirmation for Event Catering. An order could be confirmed with nothing
behind it, so operations started on a promise. Service types that require it
now refuse confirmation until the document is attached to the quotation.

A customer who signs online is not turned away: the signature is kept and the
order waits as a quotation, exactly as it does for KYC, until the document is
attached and the order is confirmed from the backend. In-house orders for a
group company need no external confirmation and are not held.
"""

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class ServiceTypeConfirmationGate(models.Model):
    _inherit = 'esg.crm.service.type'

    esg_confirmation_doc_required = fields.Boolean(
        string='Confirmation Document Required',
        help='The order cannot be confirmed until one of the Expected '
             'Confirmation Documents is attached to the quotation (Gate 3). '
             'Orders for a group company are exempt.')


class SaleOrderConfirmationGate(models.Model):
    _inherit = 'sale.order'

    esg_confirmation_attachment_ids = fields.Many2many(
        'ir.attachment', 'esg_sale_order_confirmation_doc_rel', 'order_id', 'attachment_id',
        string='Confirmation Documents', copy=False,
        help='The signed contract, client PO or booking confirmation this order rests on.')
    esg_confirmation_required = fields.Boolean(compute='_compute_esg_confirmation_required')
    esg_confirmation_expected = fields.Text(
        related='esg_service_type_id.esg_confirmation_documents', string='Expected Documents')
    esg_confirmation_expected_line = fields.Char(
        compute='_compute_esg_confirmation_expected_line', string='Expected Documents (one line)')

    @api.depends('esg_confirmation_expected')
    def _compute_esg_confirmation_expected_line(self):
        for order in self:
            lines = [line.strip() for line in (order.esg_confirmation_expected or '').splitlines() if line.strip()]
            order.esg_confirmation_expected_line = ' or '.join(lines) or _('contract or client PO')

    @api.depends('esg_service_type_id.esg_confirmation_doc_required', 'partner_id', 'company_id')
    def _compute_esg_confirmation_required(self):
        group_partners = self.env['res.company'].sudo().search([]).partner_id
        for order in self:
            customer = order.partner_id.commercial_partner_id
            order.esg_confirmation_required = bool(
                order.esg_service_type_id.esg_confirmation_doc_required
                and customer and customer not in group_partners)

    def _esg_confirmation_missing(self):
        return self.filtered(lambda order: order.esg_confirmation_required
                             and not order.esg_confirmation_attachment_ids)

    def action_confirm(self):
        missing = self._esg_confirmation_missing()
        portal_signed = missing.filtered(lambda order:
            order.env.context.get('sale_include_signature') and order.signature)
        for order in portal_signed:
            order.message_post(
                body=_('Customer accepted and signed online. The order stays a '
                       'quotation until the confirmation document (%(docs)s) is '
                       'attached and the order is confirmed from the backend.',
                       docs=order.esg_confirmation_expected or _('contract or client PO')),
                subtype_xmlid='mail.mt_note', notify_skip_followers=True)
        blocked = missing - portal_signed
        if blocked:
            order = blocked[0]
            raise UserError(_(
                '%(order)s cannot be confirmed yet: attach the confirmation '
                'document first (%(docs)s), in Confirmation Documents on the '
                'quotation.',
                order=order.name,
                docs=(order.esg_confirmation_expected or _('contract or client PO')).replace('\n', ' / ')))
        to_confirm = self - portal_signed
        if not to_confirm:
            return True
        return super(SaleOrderConfirmationGate, to_confirm).action_confirm()
