# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError


class CrmLead(models.Model):
    _inherit = 'crm.lead'
    # Shown beside the customer wherever one is named, so the state travels
    # with the customer instead of living only on the opportunity.
    esg_partner_kyc_flag = fields.Selection(
        related='partner_id.esg_kyc_flag', string='KYC', readonly=True)

    esg_kyc_similar_count = fields.Integer(compute='_compute_esg_matches')
    esg_kyc_verified = fields.Boolean(compute='_compute_esg_summary')
    esg_kyc_company_partner_id = fields.Many2one(related='partner_id.commercial_partner_id')
    # Where this lead stands on customer identification, as one value the list
    # view can act on. Until now the list only knew "verified or not", so a lead
    # whose customer was created but whose KYC had not been approved kept
    # offering "Verify Customer" with nothing to show for it.
    esg_kyc_gate_state = fields.Selection(
        [('no_customer', 'Customer not identified'),
         ('unverified', 'KYC Pending'),
         ('verified', 'Verified')],
        string='Customer Status', compute='_compute_esg_kyc_gate_state',
        help='Customer not identified: nothing to convert yet, verify the '
             'customer first. Unverified: the customer exists and the lead can '
             'be converted, but its KYC is not approved. Verified: KYC approved '
             '(or an exempt group company).')

    @api.depends('partner_id', 'company_id', 'esg_kyc_verified', 'esg_prospect_confirmed')
    def _compute_esg_kyc_gate_state(self):
        """Identification first, KYC later.

        Gate 1 asks only whether we know who the customer is. Collecting the
        KYC pack is a separate job that happens before the order is confirmed,
        so a lead with an identified customer converts and simply carries the
        Unverified flag until that pack is approved.
        """
        for lead in self:
            if not lead.partner_id and not lead.esg_prospect_confirmed:
                lead.esg_kyc_gate_state = 'no_customer'
            elif lead.esg_kyc_verified:
                lead.esg_kyc_gate_state = 'verified'
            else:
                lead.esg_kyc_gate_state = 'unverified'

    esg_prospect_confirmed = fields.Boolean(
        string='New Prospect Confirmed', copy=False, tracking=True,
        help='The duplicate search found nothing and the salesperson confirmed '
             'this is a new customer. No customer record exists yet: it is '
             'created when the lead converts, so leads that go nowhere leave '
             'nothing behind.')

    esg_kyc_convert_blocked = fields.Boolean(
        compute='_compute_esg_kyc_convert_blocked',
        help="True when this company's 'Block Convert to Opportunity' setting "
             "is on and nothing has cleared the lead yet.")

    @api.depends('company_id', 'partner_id', 'esg_kyc_verified',
                 'esg_gate1_decision', 'esg_gate1_decided_on')
    def _compute_esg_kyc_convert_blocked(self):
        """Honour 'Block Convert to Opportunity' rather than ignoring it.

        The setting is the switch between the two agreed behaviours: off, a
        lead converts as soon as its customer is identified and carries the
        Unverified flag; on, it converts only once KYC is approved or the unit
        head has decided Gate 1 (approve, or approve with the KYC bypass).
        """
        for lead in self:
            company = lead.company_id or self.env.company
            decided = bool(lead.esg_gate1_decided_on) and lead.esg_gate1_decision in ('approve', 'bypass')
            lead.esg_kyc_convert_blocked = bool(
                company.esg_kyc_block_conversion
                and not lead.esg_kyc_verified
                and not decided)

    def _esg_company_ctx(self, company=None):
        """Company context that keeps the user's active company valid.

        Forcing allowed_company_ids to the lead's company alone breaks the
        moment the user is working in a different one: Odoo requires the active
        company to be inside the allowed list and otherwise refuses with
        "Access to unauthorized or invalid companies". ES Global runs five
        companies, so a lead is routinely opened from another of them. The
        lead's company is added to the ones already active rather than
        replacing them.
        """
        self.ensure_one() if len(self) == 1 else None
        company = company or (self[:1].company_id if self else False) or self.env.company
        return (self.env.companies | company).ids

    def action_esg_kyc_open_request(self):
        """Open the KYC request this lead is waiting on."""
        self.ensure_one()
        company = self.company_id or self.env.company
        requests = self.partner_id._esg_kyc_company_requests(company).sorted('id')
        if not requests:
            raise UserError(_('There is no KYC request for this customer yet.'))
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'esglobal.kyc.request',
            'res_id': requests[-1].id,
            'view_mode': 'form',
            'context': {'allowed_company_ids': self._esg_company_ctx(company)},
        }

    esg_kyc_contact_person_id = fields.Many2one(
        'res.partner', string='Contact Person',
        help='Contact person belonging to the verified commercial customer.')

    @api.onchange('esg_kyc_contact_person_id')
    def _onchange_esg_kyc_contact_person(self):
        for lead in self.filtered('esg_kyc_contact_person_id'):
            lead.contact_name = lead.esg_kyc_contact_person_id.name

    @api.constrains('partner_id', 'esg_kyc_contact_person_id')
    def _check_esg_contact_customer(self):
        for lead in self.filtered('esg_kyc_contact_person_id'):
            person = lead.esg_kyc_contact_person_id
            if person.is_company or not lead.partner_id or person.commercial_partner_id != lead.partner_id.commercial_partner_id:
                raise UserError(_('Select a contact person belonging to this customer.'))

    esg_kyc_status = fields.Selection(
        [('none', 'No KYC'), ('draft', 'Draft'), ('submitted', 'Waiting for Finance'),
         ('pending_second', 'Pending Second Approval'), ('approved', 'Approved'),
         ('rejected', 'Rejected'), ('expired', 'Expired'), ('cancelled', 'Cancelled'),
         ('exempt', 'Exempt (existing customer)')],
        compute='_compute_esg_summary', string='KYC Status')
    esg_kyc_valid_until = fields.Date(
        compute='_compute_esg_summary', string='KYC Valid Until')
    esg_kyc_approved_credit = fields.Monetary(
        compute='_compute_esg_summary',
        currency_field='esg_kyc_currency_id', string='Approved Credit')
    esg_kyc_currency_id = fields.Many2one('res.currency', compute='_compute_esg_summary')
    esg_kyc_request_count = fields.Integer(compute='_compute_esg_summary')

    @api.depends('partner_name', 'tax_id_trn', 'trade_licence_no', 'licensing_authority', 'email_from', 'phone')
    def _compute_esg_matches(self):
        for lead in self:
            exact, possible, reasons = self.env['res.partner']._esg_kyc_find_matches(
                lead.partner_name, lead.tax_id_trn, lead.trade_licence_no,
                lead.licensing_authority, lead.email_from, lead.phone)
            lead.esg_kyc_similar_count = len(exact | possible)

    @api.depends('partner_id', 'company_id', 'partner_id.active',
                 'partner_id.esg_kyc_status', 'partner_id.esg_kyc_valid_until',
                 'partner_id.esg_kyc_approved_credit', 'partner_id.esg_kyc_request_count',
                 'partner_id.commercial_partner_id.active',
                 'company_id.esg_kyc_intercompany_exempt')
    @api.depends_context('company')
    def _compute_esg_summary(self):
        for lead in self:
            company = lead.company_id or self.env.company
            partner = lead.partner_id.with_company(company)
            lead.esg_kyc_status = partner.esg_kyc_status if partner else 'none'
            lead.esg_kyc_valid_until = partner.esg_kyc_valid_until if partner else False
            lead.esg_kyc_approved_credit = partner.esg_kyc_approved_credit if partner else 0.0
            lead.esg_kyc_currency_id = partner.esg_kyc_currency_id if partner else company.currency_id
            lead.esg_kyc_request_count = partner.esg_kyc_request_count if partner else 0
            requests = partner._esg_kyc_company_requests(company).sorted('id') if partner else self.env['esglobal.kyc.request']
            lead.esg_kyc_verified = bool(partner and partner.active and partner.commercial_partner_id.active and (
                bool(requests and requests[-1].cleared)
                or company.esg_kyc_intercompany_exempt and partner._esg_kyc_intercompany_company()))

    @api.onchange('partner_id')
    def _onchange_esg_identity(self):
        for lead in self.filtered('partner_id'):
            partner = lead.partner_id.commercial_partner_id
            lead.tax_id_trn = partner.vat
            lead.trade_licence_no = partner.company_registry
            lead.licensing_authority = partner.esg_kyc_licensing_authority

    def _esg_verify_context(self):
        self.ensure_one()
        return {
            'default_lead_id': self.id, 'default_partner_id': self.partner_id.id,
            'default_name': self.partner_name or self.partner_id.commercial_partner_id.name or self.contact_name,
            # A lead with no company name is a person enquiring, not a company.
            # Falling back to the contact's name while still defaulting to
            # "Company" created customers that were companies named after a
            # person - wrong on the invoice, and a duplicate waiting to happen
            # when the real company is entered later.
            'default_customer_kind': 'company' if (
                self.partner_name or self.partner_id.commercial_partner_id.name
            ) else 'individual',
            'default_vat': self.tax_id_trn,
            'default_company_registry': self.trade_licence_no,
            'default_email': self.email_from,
            # The lead may carry the number under either field depending on how
            # it was captured; search with whichever one is filled.
            'default_phone': self.phone or (
                self.mobile if 'mobile' in self._fields else False),
            'default_search_on_open': True,
            'allowed_company_ids': self._esg_company_ctx(),
        }

    # ------------------------------------------------------------------
    # Actions: Verify Customer / Similar Customers / Customer
    # ------------------------------------------------------------------

    def action_esg_kyc_verify_customer(self):
        self.ensure_one()
        context = self._esg_verify_context()
        wizard = self.env['esglobal.kyc.verify'].with_context(**context).create({})
        return {
            'type': 'ir.actions.act_window',
            'name': _('Verify Customer'),
            'res_model': 'esglobal.kyc.verify',
            'res_id': wizard.id,
            'view_mode': 'form',
            'target': 'new',
            'context': context,
        }

    def action_esg_kyc_similar_customers(self):
        self.ensure_one()
        action = self.action_esg_kyc_verify_customer()
        action['name'] = _('Similar Customers')
        return action

    def action_esg_kyc_open_partner(self):
        self.ensure_one()
        if not self.partner_id:
            raise UserError(_("This lead has no linked customer."))
        # KYC belongs to the customer company, not the contact person on the deal.
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'res.partner',
            'res_id': self.partner_id._esg_kyc_request_partner().id,
            'view_mode': 'form',
            'context': {
                'allowed_company_ids': self._esg_company_ctx(),
                'esg_kyc_origin_lead_id': self.id,
            },
        }

    def action_esg_kyc_open_request(self):
        self.ensure_one()
        if not self.partner_id:
            raise UserError(_("This lead has no linked customer."))
        request = self.partner_id.with_company(self.company_id or self.env.company).esg_kyc_latest_request_id
        action = self.env['ir.actions.act_window']._for_xml_id(
            'esglobal_kyc.esg_kyc_request_action')
        if request:
            action['res_id'] = request.id
            action['view_mode'] = 'form'
        else:
            action['domain'] = [('partner_id', '=', self.partner_id.id)]
        return action

    # ------------------------------------------------------------------
    # KYC gate on opportunity usage (RPC/import/create/direct writes too)
    # ------------------------------------------------------------------

    def _esg_kyc_company_for_vals(self, vals, lead=None):
        if vals.get('company_id'):
            return self.env['res.company'].browse(vals['company_id'])
        return lead.company_id or self.env.company

    def _esg_kyc_check_opportunity_partner(self, partner, company):
        """KYC at the opportunity, only when the company asks for it.

        'Block Convert to Opportunity' is the switch for this gate, but two of
        the three callers reached this method without consulting it, so the
        check fired even with the setting off and refused a conversion the
        company had deliberately allowed.

        With the setting off the flow stands as agreed: a lead converts once
        its customer is identified and carries the Unverified flag, and KYC is
        enforced where it belongs - before the sales order is confirmed, in
        sale_order._esg_kyc_check_confirmation, which this never relaxes.
        """
        if not company or not company.esg_kyc_block_conversion:
            return
        if partner:
            # A Gate 1 "Approve - bypass KYC" is the unit head consciously waiving the
            # customer check for THIS CONVERSION, with a reason on the record and in
            # the chatter. It does not travel any further: the order confirmation
            # check (esglobal_kyc/models/sale_order.py) never consults it, so an
            # unverified customer still cannot reach a confirmed sales order.
            if len(self) == 1 and self._esg_gate1_kyc_bypassed():
                return
            # "New client?" - an existing customer of this company is already
            # known and skips the qualification check, as the process flow says.
            if partner._esg_kyc_is_existing_client(company):
                return
            partner._esg_kyc_assert_usable(company, _('an opportunity'))

    @api.model_create_multi
    def create(self, vals_list):
        leads = super().create(vals_list)
        for lead in leads:
            if lead.type == 'opportunity' and not lead.partner_id:
                company = lead.company_id or self.env.company
                if company.esg_kyc_gate_enabled and company.esg_kyc_block_conversion \
                        and not lead._esg_gate1_kyc_bypassed():
                    raise UserError(_('Verify and link a customer before creating an opportunity.'))
            if lead.type == 'opportunity' and lead.partner_id:
                lead._esg_kyc_check_opportunity_partner(
                    lead.partner_id, lead.company_id or self.env.company)
        return leads

    def write(self, vals):
        if vals.get('esg_kyc_contact_person_id'):
            person = self.env['res.partner'].browse(vals['esg_kyc_contact_person_id'])
            vals = dict(vals)
            vals.setdefault('contact_name', person.name)
        if vals.get('partner_id'):
            partner = self.env['res.partner'].browse(vals['partner_id']).commercial_partner_id
            vals = dict(vals, tax_id_trn=partner.vat, trade_licence_no=partner.company_registry,
                        licensing_authority=partner.esg_kyc_licensing_authority)
            if 'esg_kyc_contact_person_id' not in vals and any(
                    lead.esg_kyc_contact_person_id and lead.esg_kyc_contact_person_id.commercial_partner_id != partner for lead in self):
                vals['esg_kyc_contact_person_id'] = False
        if vals.get('type') == 'opportunity':
            self.filtered(lambda l: l.type != 'opportunity')._esg_gate1_assert_convertible()
        res = super().write(vals)
        for lead in self:
            partner = lead.partner_id
            if not partner:
                company = lead.company_id or self.env.company
                if vals.get('type') == 'opportunity' and company.esg_kyc_gate_enabled \
                        and company.esg_kyc_block_conversion \
                        and not lead._esg_gate1_kyc_bypassed():
                    raise UserError(_('Verify and link a customer before converting this lead.'))
                continue
            to_opportunity = lead.type == 'opportunity' and (
                vals.get('type') == 'opportunity' or 'partner_id' in vals
                or 'type' in vals or 'company_id' in vals)
            if to_opportunity:
                if vals.get('type') == 'opportunity' and not (lead.company_id or self.env.company).esg_kyc_block_conversion:
                    continue
                lead._esg_kyc_check_opportunity_partner(
                    partner, lead.company_id or self.env.company)
        return res

    def convert_opportunity(self, customer, user_ids=False, team_id=False):
        """Native conversion method: gate the partner actually being used.

        Odoo 19 hands this a res.partner record and then reads customer.id, so
        an id passed straight through blows up inside core with
        "'int' object has no attribute 'id'". Older callers pass an id, so the
        value is normalised here once and the record is what reaches super().
        """
        if customer and not isinstance(customer, models.BaseModel):
            customer = self.env['res.partner'].browse(customer)
        self._esg_gate1_assert_convertible()
        if not customer:
            for lead in self:
                company = lead.company_id or self.env.company
                if company.esg_kyc_gate_enabled and company.esg_kyc_block_conversion:
                    raise UserError(_('Verify and link a customer before converting this lead.'))
        else:
            for lead in self:
                if not (lead.company_id or self.env.company).esg_kyc_block_conversion:
                    continue
                lead._esg_kyc_check_opportunity_partner(
                    customer, lead.company_id or self.env.company)
        return super().convert_opportunity(customer, user_ids=user_ids,
                                           team_id=team_id)


class LeadCreditSummary(models.Model):
    _inherit = 'crm.lead'
    esg_native_credit_limit = fields.Monetary(string='Odoo Credit Limit', compute='_compute_esg_credit_summary', currency_field='esg_credit_company_currency_id', groups='sales_team.group_sale_salesman')
    esg_native_credit_exposure = fields.Monetary(string='Current Credit Exposure', compute='_compute_esg_credit_summary', currency_field='esg_credit_company_currency_id', groups='sales_team.group_sale_salesman')
    esg_native_open_credit = fields.Monetary(string='Available Credit', compute='_compute_esg_credit_summary', currency_field='esg_credit_company_currency_id', groups='sales_team.group_sale_salesman')
    esg_native_credit_enabled = fields.Boolean(compute='_compute_esg_credit_summary', groups='sales_team.group_sale_salesman')
    esg_credit_company_currency_id = fields.Many2one('res.currency', compute='_compute_esg_credit_summary', groups='sales_team.group_sale_salesman')

    @api.depends_context('company', 'allowed_company_ids')
    @api.depends('partner_id', 'company_id', 'partner_id.commercial_partner_id.credit_limit',
        'partner_id.commercial_partner_id.credit', 'partner_id.commercial_partner_id.credit_to_invoice',
        'company_id.account_use_credit_limit')
    def _compute_esg_credit_summary(self):
        for lead in self:
            company = lead.company_id or self.env.company
            lead.esg_credit_company_currency_id = company.currency_id
            lead.esg_native_credit_limit = 0
            lead.esg_native_credit_exposure = 0
            lead.esg_native_open_credit = 0
            lead.esg_native_credit_enabled = False
            if not lead.partner_id or company not in self.env.companies:
                continue
            lead.partner_id.check_access('read')
            # Same narrow financial summary used by native Sales warnings, scoped to this company.
            customer = lead.partner_id.commercial_partner_id.sudo().with_context(allowed_company_ids=company.ids).with_company(company)
            limit = customer.credit_limit
            exposure = customer.credit + customer.credit_to_invoice
            lead.esg_native_credit_limit = limit
            lead.esg_native_credit_exposure = exposure
            lead.esg_native_open_credit = max(limit - exposure, 0.0) if limit > 0 else 0.0
            lead.esg_native_credit_enabled = bool(company.account_use_credit_limit and limit > 0)
