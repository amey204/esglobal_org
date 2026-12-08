# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError


class SaleOrder(models.Model):
    _inherit = 'sale.order'
    # Shown beside the customer wherever one is named, so the state travels
    # with the customer instead of living only on the opportunity.
    esg_partner_kyc_flag = fields.Selection(
        related='partner_id.esg_kyc_flag', string='KYC', readonly=True)

    esg_kyc_status = fields.Selection(
        related='partner_id.esg_kyc_status', string='KYC Status')
    esg_kyc_valid_until = fields.Date(
        related='partner_id.esg_kyc_valid_until', string='KYC Valid Until')

    # Admin-only, per order: confirm this one order while KYC is still open.
    esg_kyc_override = fields.Boolean(string='KYC Overridden', copy=False, readonly=True)
    esg_kyc_override_reason = fields.Text(string='KYC Override Reason', copy=False, readonly=True)
    esg_kyc_override_by = fields.Many2one('res.users', string='KYC Overridden By', copy=False, readonly=True)
    esg_kyc_override_on = fields.Datetime(string='KYC Overridden On', copy=False, readonly=True)
    esg_kyc_blocks_confirm = fields.Boolean(compute='_compute_esg_kyc_blocks_confirm')

    @api.depends('state', 'partner_id', 'company_id', 'esg_kyc_override',
                 'partner_id.esg_kyc_status', 'partner_id.esg_kyc_valid_until')
    def _compute_esg_kyc_blocks_confirm(self):
        for order in self:
            order.esg_kyc_blocks_confirm = bool(
                order.state in ('draft', 'sent') and order.partner_id
                and not order.esg_kyc_override
                and not order.partner_id._esg_kyc_cleared_for(order.company_id))

    def action_esg_kyc_override(self):
        self.ensure_one()
        if not self.env.user.has_group('base.group_system'):
            raise UserError(_('Only an administrator can override the KYC requirement.'))
        return {
            'type': 'ir.actions.act_window', 'name': _('Override KYC for %s', self.name),
            'res_model': 'esg.kyc.override.wizard', 'view_mode': 'form', 'target': 'new',
            'context': {'default_order_id': self.id},
        }

    esg_kyc_order_stage = fields.Selection(
        [('pending', 'KYC Pending')],
        compute='_compute_esg_kyc_order_stage',
        string='KYC Order Stage',
        help='Shown internally while the company KYC gate is still uncleared: '
             'either the customer signed the quotation online, or the deal was '
             'raised on a Gate 1 KYC bypass. This does not change the native '
             'Sales Order state or the customer portal.')

    esg_kyc_order_on_bypass = fields.Boolean(
        string='Raised On KYC Bypass', compute='_compute_esg_kyc_order_stage',
        help='The deal behind this quotation was waived through Gate 1 without '
             'KYC. The quotation is allowed; confirming the order is not, until '
             'KYC is approved.')

    @api.depends(
        'state', 'signature', 'signed_by', 'signed_on', 'partner_id',
        'company_id', 'company_id.esg_kyc_gate_enabled',
        'partner_id.commercial_partner_id.esg_kyc_request_ids.state',
        'partner_id.commercial_partner_id.esg_kyc_request_ids.valid_until',
        'partner_id.commercial_partner_id.esg_kyc_request_ids.company_id',
        'partner_id.esg_kyc_request_ids.state',
        'partner_id.esg_kyc_request_ids.valid_until',
        'partner_id.esg_kyc_request_ids.company_id',
        'opportunity_id.esg_gate1_decision', 'opportunity_id.esg_gate1_decided_on',
    )
    def _compute_esg_kyc_order_stage(self):
        for order in self:
            open_quotation = order.state in ('draft', 'sent')
            signed = bool(order.signature and order.signed_by and order.signed_on)
            # A bypassed deal is allowed to reach a quotation, so the quotation
            # itself has to carry the warning -- otherwise the only notice is a
            # chatter note nobody reads before pressing Confirm.
            bypassed = order._esg_kyc_quotation_bypassed()
            awaiting_kyc = open_quotation and (signed or bypassed)
            uncleared = bool(
                awaiting_kyc and order.partner_id
                and order.company_id.esg_kyc_gate_enabled
                and not order.partner_id._esg_kyc_cleared_for(order.company_id))
            order.esg_kyc_order_stage = 'pending' if uncleared else False
            order.esg_kyc_order_on_bypass = uncleared and bypassed and not signed

    @api.depends('company_id', 'partner_id', 'amount_total', 'state',
                 'company_id.account_use_credit_limit',
                 'partner_id.commercial_partner_id.credit_limit')
    def _compute_partner_credit_warning(self):
        # Preserve Odoo's exposure calculation; refresh after a KYC limit write.
        return super()._compute_partner_credit_warning()

    def _esg_kyc_quotation_bypassed(self):
        """True when the unit head waived KYC at Gate 1 for this deal."""
        self.ensure_one()
        lead = self.opportunity_id
        return bool(lead and lead._esg_gate1_kyc_bypassed())

    def _esg_kyc_check_quotation_partner(self, partner, company, allow_pending=False):
        """Check a partner for the requested sales-order use.

        Draft/sent quotations may be prepared and sent for signature before KYC
        is complete. They remain unconfirmed until KYC clears. Operational job
        linkage calls this helper without ``allow_pending`` and still requires
        an approved clearance. A Gate 1 bypass is recorded in the order chatter.
        """
        if not partner:
            return
        if allow_pending:
            if (company and company.esg_kyc_gate_enabled
                    and (not partner.active or not partner.commercial_partner_id.active)):
                raise UserError(_(
                    'This customer is archived or awaiting a separate Contact '
                    'approval. Complete that approval before preparing a quotation.'))
            if (self and company and company.esg_kyc_gate_enabled
                    and not partner._esg_kyc_cleared_for(company)
                    and self._esg_kyc_quotation_bypassed()):
                self.message_post(
                    body=_(
                        'Raised on a Gate 1 KYC bypass (%(reason)s). KYC approval '
                        'is still required before this order can be confirmed.',
                        reason=self.opportunity_id.esg_gate1_reason or _('no reason recorded')),
                    subtype_xmlid='mail.mt_note',
                    notify_skip_followers=True,
                )
            return
        partner._esg_kyc_assert_usable(company, _('a quotation/order'))

    def _esg_kyc_check_confirmation(self):
        """Re-assert KYC clearance at the moment of confirmation.

        Draft quotations may be prepared before KYC, but confirmation
        revalidates clearance. Internal confirmation requires KYC. A genuine
        portal Accept & Sign is retained on the
        quotation, but confirmation is deferred and the backend marks it KYC
        Pending until the customer is cleared.
        """
        for order in self:
            partner = order.partner_id
            if not partner or order.esg_kyc_override:
                continue
            partner._esg_kyc_assert_usable(
                order.company_id, _('confirming this sales order'))

    def action_confirm(self):
        # Odoo 19 sets `sale_include_signature` for portal Accept & Sign and
        # for confirmation following online payment. Preserve the customer's
        # signature but hold the order in quotation state while KYC is uncleared.
        portal_signed_pending = self.filtered(lambda order:
            order.env.context.get('sale_include_signature')
            and order.signature and order.signed_by and order.signed_on
            and order.partner_id and order.company_id.esg_kyc_gate_enabled
            and not order.partner_id._esg_kyc_cleared_for(order.company_id)
            and order.state in ('draft', 'sent'))
        for order in portal_signed_pending:
            order.message_post(
                body=_(
                    'Customer accepted and signed this quotation online. '
                    'Confirmation is pending KYC approval; the order remains '
                    'a quotation until KYC is cleared.'),
                subtype_xmlid='mail.mt_note',
                notify_skip_followers=True,
            )
        to_confirm = self - portal_signed_pending
        if not to_confirm:
            return True
        to_confirm._esg_kyc_check_confirmation()
        return super(SaleOrder, to_confirm).action_confirm()

    @api.model_create_multi
    def create(self, vals_list):
        orders = super().create(vals_list)
        for order in orders:
            if order.partner_id:
                order._esg_kyc_check_quotation_partner(
                    order.partner_id, order.company_id, allow_pending=True)
        return orders

    def write(self, vals):
        # Confirmation is the KYC gate, but action_confirm is not the only way
        # into the confirmed state: a direct write, an import or an RPC call
        # moves an order to 'sale' without ever reaching it. That is how test
        # orders came to be confirmed in a gated company for a customer with no
        # clearance at all. The check is asserted on the transition itself, so
        # it holds whichever route is taken; orders arriving here from
        # action_confirm have already passed it and pass again harmlessly.
        # Locking a confirmed order ('done') is not re-checked -- that would
        # punish a legitimately confirmed order whose clearance has since
        # lapsed.
        if vals.get('state') == 'sale':
            self.filtered(lambda order: order.state != 'sale')._esg_kyc_check_confirmation()
        res = super().write(vals)
        if 'partner_id' in vals or 'company_id' in vals:
            for order in self:
                order._esg_kyc_check_quotation_partner(
                    order.partner_id, order.company_id, allow_pending=True)
        return res


class EsgKycOverrideWizard(models.TransientModel):
    _name = 'esg.kyc.override.wizard'
    _description = 'Override KYC on one order'

    order_id = fields.Many2one('sale.order', required=True, readonly=True)
    reason = fields.Text(required=True)

    def action_apply(self):
        self.ensure_one()
        if not self.env.user.has_group('base.group_system'):
            raise UserError(_('Only an administrator can override the KYC requirement.'))
        order = self.order_id
        order.sudo().write({
            'esg_kyc_override': True, 'esg_kyc_override_reason': self.reason,
            'esg_kyc_override_by': self.env.uid, 'esg_kyc_override_on': fields.Datetime.now(),
        })
        order.message_post(
            body=_('KYC requirement overridden by %(user)s for this order only. Reason: %(reason)s',
                   user=self.env.user.name, reason=self.reason),
            subtype_xmlid='mail.mt_note')
        return {'type': 'ir.actions.act_window_close'}


class SaleOrderConvert(models.Model):
    _inherit = 'sale.order'

    esg_convert_label = fields.Char(compute='_compute_esg_convert_label')
    esg_end_document_type = fields.Selection(related='esg_service_type_id.esg_end_document_type')

    @api.depends('esg_service_type_id.esg_end_document_type')
    def _compute_esg_convert_label(self):
        for order in self:
            kind = order.esg_service_type_id.esg_end_document_type
            order.esg_convert_label = (_('Convert to Sales Order') if kind == 'sales_order'
                                       else _('Convert to Service Order'))

    def action_esg_convert_order(self):
        """The client has signed: turn the quotation into the sales / service order.

        KYC is checked first and explained in a popup rather than an error, so
        the salesperson sees where the customer's verification stands and can
        open it. The confirmation document (Gate 3) is checked by Confirm itself.
        """
        self.ensure_one()
        partner = self.partner_id
        if partner and not self.esg_kyc_override \
                and not partner._esg_kyc_cleared_for(self.company_id):
            wizard = self.env['esg.kyc.pending.wizard'].create({'order_id': self.id})
            return {
                'type': 'ir.actions.act_window', 'name': _('KYC pending'),
                'res_model': 'esg.kyc.pending.wizard', 'res_id': wizard.id,
                'view_mode': 'form', 'target': 'new',
            }
        return self.action_confirm()


class EsgKycPendingWizard(models.TransientModel):
    _name = 'esg.kyc.pending.wizard'
    _description = 'KYC pending before converting a quotation'

    order_id = fields.Many2one('sale.order', required=True, readonly=True)
    partner_id = fields.Many2one(related='order_id.partner_id.commercial_partner_id', string='Customer')
    kyc_status = fields.Selection(related='order_id.partner_id.esg_kyc_status', string='KYC Status')

    def action_open_kyc(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'res_model': 'res.partner',
            'res_id': self.partner_id.id, 'view_mode': 'form', 'target': 'current',
        }
