# -*- coding: utf-8 -*-
"""Discount / margin approval bands per company and service type.

A band says: a discount up to N% needs these approvers. Example used with ECS:
up to 5% no approval, up to 20% Sales Manager, up to 30% General Manager, up to
40% CEO, above the last band not allowed at all. The discount is measured on
the opportunity (client rate against the price after uplift) and on the
quotation (its line discounts). Pricing cannot be released to the client until
the band's approver has signed it off.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class EsgDiscountBand(models.Model):
    _name = 'esg.discount.band'
    _description = 'Discount Approval Band'
    _order = 'company_id, service_type_id, max_pct'

    name = fields.Char(compute='_compute_name', store=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    service_type_id = fields.Many2one('esg.crm.service.type', string='Service Type',
                                      help='Empty = every service of the company.')
    max_pct = fields.Float(string='Discount up to %', required=True)
    approver_ids = fields.Many2many('res.users', 'esg_discount_band_user_rel', 'band_id', 'user_id',
                                    string='Approvers', help='Empty = no approval needed in this band.')
    min_amount = fields.Monetary(string='From Order Value', currency_field='currency_id',
                                 help='Band applies only to deals of at least this value. 0 = any value.')
    currency_id = fields.Many2one(related='company_id.currency_id')
    active = fields.Boolean(default=True)

    @api.depends('max_pct', 'service_type_id', 'approver_ids')
    def _compute_name(self):
        for band in self:
            who = ', '.join(band.approver_ids.mapped('name')) or _('no approval')
            band.name = _('Up to %(pct)s%% · %(who)s', pct=round(band.max_pct, 2), who=who)

    @api.model
    def _esg_bands(self, company, service_type, amount=0.0):
        bands = self.search([('company_id', '=', company.id)])
        specific = bands.filtered(lambda b: b.service_type_id == service_type) if service_type else bands.browse()
        bands = specific or bands.filtered(lambda b: not b.service_type_id)
        return bands.filtered(lambda b: not b.min_amount or amount >= b.min_amount).sorted('max_pct')

    @api.model
    def _esg_band_for(self, company, service_type, pct, amount=0.0):
        """(band, blocked): the band covering pct; blocked when bands exist and pct is above them all."""
        bands = self._esg_bands(company, service_type, amount)
        if not bands or pct <= 0.0001:
            return self.browse(), False
        for band in bands:
            if pct <= band.max_pct + 1e-6:
                return band, False
        return self.browse(), True


class CrmLeadDiscountBand(models.Model):
    _inherit = 'crm.lead'

    esg_discount_pct = fields.Float(string='Discount %', compute='_compute_esg_discount_band', digits=(16, 2),
                                    help='Client rate below the price after uplift.')
    esg_discount_band_id = fields.Many2one('esg.discount.band', compute='_compute_esg_discount_band',
                                           string='Approval Band')
    esg_discount_blocked = fields.Boolean(compute='_compute_esg_discount_band')
    esg_discount_approvers = fields.Char(compute='_compute_esg_discount_band', string='Must Be Approved By')

    @api.depends('esg_price_after_buildup', 'esg_boq_client_rate', 'esg_service_type_id', 'company_id')
    def _compute_esg_discount_band(self):
        Band = self.env['esg.discount.band']
        for lead in self:
            base = lead.esg_price_after_buildup
            pct = max(0.0, (base - lead.esg_boq_client_rate) / base * 100.0) if base else 0.0
            band, blocked = Band._esg_band_for(lead.company_id or self.env.company, lead.esg_service_type_id,
                                               pct, lead.esg_boq_client_rate)
            lead.esg_discount_pct = pct
            lead.esg_discount_band_id = band
            lead.esg_discount_blocked = blocked
            lead.esg_discount_approvers = ', '.join(band.approver_ids.mapped('name')) if band else False

    def action_esg_fix_rate(self):
        self.ensure_one()
        if self.esg_discount_blocked:
            raise UserError(_(
                'A %(pct).1f%% discount is above the highest approval band for this service. '
                'It cannot be quoted; raise the client rate.', pct=self.esg_discount_pct))
        res = super().action_esg_fix_rate()
        band = self.esg_discount_band_id
        if band.approver_ids:
            if self.esg_rate_approval_state != 'pending':
                self.esg_rate_approval_state = 'pending'
            for user in band.approver_ids:
                self.activity_schedule(
                    'mail.mail_activity_data_todo', user_id=user.id,
                    summary=_('Approve %(pct).1f%% discount on %(deal)s', pct=self.esg_discount_pct,
                              deal=self.display_name),
                    note=_('Band: %s', band.name))
        return res


class EsgLeadMarginApprovalBand(models.TransientModel):
    _inherit = 'esg.lead.margin.approval'

    def action_approve(self):
        self.ensure_one()
        lead = self.lead_id
        band = lead.esg_discount_band_id
        if band.approver_ids:
            if self.env.user not in band.approver_ids and not self.env.is_superuser():
                raise UserError(_('This discount (%(pct).1f%%) must be approved by: %(who)s.',
                                  pct=lead.esg_discount_pct, who=', '.join(band.approver_ids.mapped('name'))))
            reason = (self.reason or '').strip()
            if not reason:
                raise UserError(_('Record why this rate is acceptable.'))
            if lead.esg_rate_approval_state != 'pending':
                raise UserError(_('This rate is not waiting for approval.'))
            lead.sudo().write({'esg_rate_approval_state': 'approved', 'esg_rate_approval_reason': reason})
            lead.activity_feedback(['mail.mail_activity_data_todo'], feedback=_('Approved'))
            lead.message_post(body=_(
                '%(pct).1f%% discount approved by %(user)s (band: %(band)s). Reason: %(reason)s',
                pct=lead.esg_discount_pct, user=self.env.user.name, band=band.name, reason=reason))
            return {'type': 'ir.actions.act_window_close'}
        return super().action_approve()


class SaleOrderDiscountBand(models.Model):
    _inherit = 'sale.order'

    esg_discount_pct = fields.Float(string='Discount %', compute='_compute_esg_discount_band', digits=(16, 2))
    esg_discount_band_id = fields.Many2one('esg.discount.band', compute='_compute_esg_discount_band',
                                           string='Approval Band')
    esg_discount_blocked = fields.Boolean(compute='_compute_esg_discount_band')
    esg_discount_needs_approval = fields.Boolean(compute='_compute_esg_discount_band')
    esg_discount_approved_pct = fields.Float(copy=False, readonly=True, string='Approved Discount %')
    esg_discount_approved_by = fields.Many2one('res.users', copy=False, readonly=True)

    @api.depends('order_line.discount', 'order_line.price_unit', 'order_line.product_uom_qty',
                 'amount_untaxed', 'esg_discount_approved_pct')
    def _compute_esg_discount_band(self):
        Band = self.env['esg.discount.band']
        for order in self:
            gross = sum(l.price_unit * l.product_uom_qty for l in order.order_line if not l.display_type)
            disc = sum(l.price_unit * l.product_uom_qty * (l.discount or 0.0) / 100.0
                       for l in order.order_line if not l.display_type)
            pct = (disc / gross * 100.0) if gross else 0.0
            service = order.esg_service_type_id if 'esg_service_type_id' in order._fields else False
            band, blocked = Band._esg_band_for(order.company_id, service, pct, order.amount_untaxed)
            order.esg_discount_pct = pct
            order.esg_discount_band_id = band
            order.esg_discount_blocked = blocked
            order.esg_discount_needs_approval = bool(
                band.approver_ids and pct > (order.esg_discount_approved_pct or 0.0) + 1e-6)

    def _esg_check_discount_released(self):
        for order in self:
            if order.esg_discount_blocked:
                raise UserError(_(
                    '%(order)s: a %(pct).1f%% discount is above the highest approval band. It cannot be sent '
                    'or confirmed.', order=order.name, pct=order.esg_discount_pct))
            if order.esg_discount_needs_approval:
                raise UserError(_(
                    '%(order)s: the %(pct).1f%% discount needs approval by %(who)s before the price is released. '
                    'Use "Request Discount Approval".', order=order.name, pct=order.esg_discount_pct,
                    who=', '.join(order.esg_discount_band_id.approver_ids.mapped('name'))))

    def action_esg_request_discount_approval(self):
        for order in self:
            for user in order.esg_discount_band_id.approver_ids:
                order.activity_schedule(
                    'mail.mail_activity_data_todo', user_id=user.id,
                    summary=_('Approve %(pct).1f%% discount on %(order)s', pct=order.esg_discount_pct,
                              order=order.name))
            order.message_post(body=_('Discount approval requested (%(pct).1f%%, band %(band)s).',
                                      pct=order.esg_discount_pct, band=order.esg_discount_band_id.name))
        return True

    def action_esg_approve_discount(self):
        for order in self:
            band = order.esg_discount_band_id
            if band.approver_ids and self.env.user not in band.approver_ids and not self.env.is_superuser():
                raise UserError(_('Only %s can approve this discount.', ', '.join(band.approver_ids.mapped('name'))))
            order.write({'esg_discount_approved_pct': order.esg_discount_pct,
                         'esg_discount_approved_by': self.env.user.id})
            order.activity_feedback(['mail.mail_activity_data_todo'], feedback=_('Discount approved'))
            order.message_post(body=_('%(pct).1f%% discount approved by %(user)s.', pct=order.esg_discount_pct,
                                      user=self.env.user.name))
        return True

    def action_quotation_send(self):
        self._esg_check_discount_released()
        return super().action_quotation_send()

    def action_confirm(self):
        if not self.env.context.get('esg_skip_discount_gate'):
            self._esg_check_discount_released()
        return super().action_confirm()
