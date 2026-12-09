# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError
from .esglobal_kyc_request import _KYC_FLOW_TOKEN


class ResPartner(models.Model):
    _inherit = 'res.partner'

    esg_kyc_type_id = fields.Many2one('esglobal.kyc.type', string='KYC Type')
    esg_kyc_activation_pending = fields.Boolean(
        string='Awaiting First KYC Approval', readonly=True, copy=False,
        help='A customer created from a lead stays archived until its first valid KYC approval. Separate Contact approval, if configured, is also required.')

    esg_kyc_vat_registered = fields.Boolean(string='Registered for VAT')
    esg_kyc_origin_lead_id = fields.Many2one('crm.lead', string='Origin Lead', copy=False)
    esg_kyc_requested_credit = fields.Float(
        string='Credit Limit Requested', company_dependent=True,
        digits=(16, 2))
    esg_kyc_document_ids = fields.One2many(
        related='esg_kyc_latest_request_id.document_ids', readonly=False,
        depends=['esg_kyc_request_ids.document_ids'],
        string='KYC Documents')
    esg_kyc_requested_by_id = fields.Many2one(
        related='esg_kyc_latest_request_id.requester_id', string='KYC Requested By',
        depends=['esg_kyc_request_ids.requester_id'])

    @api.onchange('vat')
    def _onchange_esg_kyc_vat(self):
        if self.vat:
            self.esg_kyc_vat_registered = True

    @api.model_create_multi
    def create(self, vals_list):
        vals_list = [dict(vals) for vals in vals_list]
        for vals in vals_list:
            origin = vals.get('esg_kyc_origin_lead_id') or self.env.context.get('default_esg_kyc_origin_lead_id')
            # Only newly created commercial customers from a lead belong to this hold,
            # and only where the company actually runs the KYC gate. Holding a customer
            # in a company with the gate switched off archived it with no route back:
            # the release only happens on a cleared KYC approval, and with the gate off
            # nobody raises one, so 'Verify Customer' silently destroyed the customer
            # the salesperson had just created.
            pending = bool(origin and not (vals.get('parent_id') or self.env.context.get('default_parent_id')))
            if pending:
                lead = self.env['crm.lead'].sudo().browse(int(origin)).exists()
                company = lead.company_id or self.env.company
                pending = bool(company.esg_kyc_gate_enabled)
            # Flag it as awaiting its first KYC approval, but DO NOT archive it.
            # Archiving made the customer disappear the moment the salesperson
            # created it from Verify Customer, which is not the agreed flow and is
            # not in the process-flow dashboard either. It also protected nothing:
            # the KYC gate already refuses an uncleared customer on an opportunity,
            # a quotation and an order, so the archive only added a second, more
            # confusing failure ("This Contact is archived") in place of the clear
            # one ("no valid KYC clearance for this company").
            vals['esg_kyc_activation_pending'] = pending
        partners = super().create(vals_list)
        for partner in partners:
            lead = partner.esg_kyc_origin_lead_id
            if lead:
                lead.check_access('write')
                lead.write({'partner_id': partner.id})
        return partners

    def action_esg_kyc_prepare(self):
        self.ensure_one()
        partner = self._esg_kyc_request_partner()
        if not partner.esg_kyc_type_id:
            raise UserError(_('Select a KYC type first.'))
        request = partner.esg_kyc_latest_request_id
        if request and request.state == 'approved':
            request.action_create_revision()
            partner.invalidate_recordset(['esg_kyc_latest_request_id'])
            request = partner.esg_kyc_latest_request_id
        if not request or request.state != 'draft':
            request = self.env['esglobal.kyc.request'].create({
                'partner_id': partner.id, 'company_id': self.env.company.id,
                'kyc_type_id': partner.esg_kyc_type_id.id,
                'origin_lead_id': self.env.context.get('esg_kyc_origin_lead_id') or partner.esg_kyc_origin_lead_id.id,
                'currency_id': self.env.company.currency_id.id,
                'requested_credit': partner.esg_kyc_requested_credit,
            })
            if self.env.company.esg_kyc_reuse_group:
                request._reuse_group_evidence()
        elif request.kyc_type_id != partner.esg_kyc_type_id:
            request.action_cancel()
            request = self.env['esglobal.kyc.request'].create({
                'partner_id': partner.id, 'company_id': self.env.company.id,
                'kyc_type_id': partner.esg_kyc_type_id.id,
                'origin_lead_id': self.env.context.get('esg_kyc_origin_lead_id') or partner.esg_kyc_origin_lead_id.id,
                'currency_id': self.env.company.currency_id.id,
                'requested_credit': partner.esg_kyc_requested_credit,
            })
        request._prepare_document_checklist()
        return {'type': 'ir.actions.act_window', 'res_model': 'res.partner',
                'res_id': partner.id, 'view_mode': 'form', 'target': 'current'}

    def action_esg_kyc_submit(self):
        self.ensure_one()
        partner = self._esg_kyc_request_partner()
        request = partner.esg_kyc_latest_request_id
        if not request or request.state != 'draft':
            raise UserError(_('Prepare the KYC checklist and upload the required documents first.'))
        if request.kyc_type_id != partner.esg_kyc_type_id:
            raise UserError(_('KYC type changed. Prepare the checklist again before submitting.'))
        request.write({'requested_credit': partner.esg_kyc_requested_credit})
        request.action_submit()
        return {'type': 'ir.actions.client', 'tag': 'reload'}

    def _esg_kyc_release_activation(self, company):
        """Release only the first-KYC hold; never unarchive unrelated Contacts."""
        for partner in self.filtered('esg_kyc_activation_pending'):
            origin_company = partner.esg_kyc_origin_lead_id.company_id or company
            if origin_company != company:
                continue
            requests = partner._esg_kyc_company_requests(company).sorted('id')
            if not requests or not requests[-1].cleared:
                continue
            values = {'esg_kyc_activation_pending': False}
            approval = getattr(partner.sudo().with_company(company), '_get_dyn_approval_config', None)
            config = approval() if approval else False
            generic_required = bool(config and config.has_approval and config.line_ids)
            has_request = bool(partner['dyn_approval_request_id']) if 'dyn_approval_request_id' in partner._fields else False
            generic_done = partner['dyn_approval_state'] == 'approved' if 'dyn_approval_state' in partner._fields else True
            if (not generic_required and not has_request) or generic_done:
                values['active'] = True
            # The authorized KYC decision changes only its own activation hold.
            partner.sudo().with_context(esg_kyc_flow=_KYC_FLOW_TOKEN, skip_dyn_approval_check=True).write(values)

    def write(self, vals):
        if 'esg_kyc_activation_pending' in vals and self.env.context.get('esg_kyc_flow') is not _KYC_FLOW_TOKEN:
            raise UserError(_('The first KYC approval hold is managed by the KYC workflow.'))
        # Customers awaiting their first KYC are no longer archived, so there is
        # no hold to release and nothing to refuse here. Records archived under
        # the previous behaviour can simply be unarchived.
        kyc_fields = {'esg_kyc_type_id', 'esg_kyc_vat_registered', 'esg_kyc_origin_lead_id',
                      'esg_kyc_requested_credit', 'esg_kyc_document_ids',
                      'esg_kyc_licensing_authority', 'esg_kyc_licence_expiry'}
        if kyc_fields & vals.keys():
            if not self.env.su and not self.env.user.has_group('esglobal_kyc.esg_kyc_user'):
                raise UserError(_('KYC data can only be edited by a KYC submitter.'))
            for partner in self:
                request = partner.esg_kyc_latest_request_id
                if request and request.state in ('submitted', 'pending_second', 'approved'):
                    raise UserError(_('KYC is awaiting approval. Reopen or revise it before changing its data.'))
        if vals and set(vals) <= kyc_fields:
            # A KYC-only edit must not restart or bypass the Contact's unrelated
            # generic identity approval. Native identity writes still use super normally.
            return super(ResPartner, self.with_context(skip_dyn_approval_check=True)).write(vals)
        return super().write(vals)

    # ------------------------------------------------------------------
    # Licence / validity identity data (esg_kyc_ prefix on native model).
    # Mapping (documented): Tax ID (TRN) -> native `vat`;
    # trade licence number -> native `company_registry` ("Company ID");
    # no suitable native field exists for authority/expiry -> added here.
    # Mirrors the custom_crm_sales lead vocabulary for licensing_authority.
    # ------------------------------------------------------------------
    esg_kyc_licensing_authority = fields.Selection([
        ('dubai_ded', 'Dubai DED'),
        ('abu_dhabi_ded', 'Abu Dhabi DED'),
        ('sharjah_sedd', 'Sharjah SEDD'),
        ('rak_ded', 'RAK DED'),
        ('rakez', 'RAKEZ'),
        ('jafza', 'JAFZA'),
        ('dmcc', 'DMCC'),
        ('ajman_ded', 'Ajman DED'),
        ('other_foreign', 'Other/Foreign'),
    ], string='Licensing Authority (KYC)')
    # -- Vendor compliance, read by the BOQ ---------------------------------
    # The licence expiry was captured for customer KYC, but it is the same
    # fact for a vendor, and sourcing subcontracted labour in the UAE from a
    # company whose trade licence has lapsed is a real exposure. It lives here
    # because this module owns the field; custom_crm_sales reads it
    # defensively, since it cannot depend on this module - this one depends
    # on IT, and the reverse would be circular.
    esg_licence_state = fields.Selection(
        [('unknown', 'Not recorded'),
         ('valid', 'Valid'),
         ('expiring', 'Expires soon'),
         ('expired', 'Expired')],
        string='Trade Licence Status', compute='_compute_esg_licence_state',
        help='Derived from the trade licence expiry. "Expires soon" is within '
             '90 days, which is the window where a licence lapses part-way '
             'through a contract we are about to sign.')
    esg_licence_days_left = fields.Integer(
        string='Licence Days Left', compute='_compute_esg_licence_state')

    @api.depends('esg_kyc_licence_expiry')
    def _compute_esg_licence_state(self):
        today = fields.Date.context_today(self)
        for partner in self:
            expiry = partner.esg_kyc_licence_expiry
            if not expiry:
                partner.esg_licence_state = 'unknown'
                partner.esg_licence_days_left = 0
                continue
            days = (expiry - today).days
            partner.esg_licence_days_left = days
            if days < 0:
                partner.esg_licence_state = 'expired'
            elif days <= 90:
                partner.esg_licence_state = 'expiring'
            else:
                partner.esg_licence_state = 'valid'

    esg_kyc_licence_expiry = fields.Date(
        string='Trade Licence Expiry (KYC)',
        help="Trade licence expiry; used as the KYC valid-until date when the "
             "uploaded evidence carries no expiry.")
    esg_kyc_request_ids = fields.One2many(
        'esglobal.kyc.request', 'partner_id', string='KYC Requests')

    # ------------------------------------------------------------------
    # Derived, read-only contact summary (never editable approval switches)
    # ------------------------------------------------------------------
    esg_kyc_status = fields.Selection([
        ('none', 'No KYC'),
        ('draft', 'Draft'),
        ('submitted', 'Waiting for Finance'),
        ('pending_second', 'Pending Second Approval'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
        ('expired', 'Expired'),
        ('cancelled', 'Cancelled'),
        ('exempt', 'Exempt (existing customer)'),
    ], compute='_compute_esg_kyc_summary', string='KYC Status')
    esg_kyc_valid_until = fields.Date(
        compute='_compute_esg_kyc_summary', string='KYC Valid Until')
    # One flag, derived once, so every screen says the same thing. Each view
    # deciding for itself what counts as unverified is how a customer ends up
    # flagged on the opportunity and clean on the quotation.
    esg_kyc_flag = fields.Selection([
        ('unverified', 'KYC Pending'),
        ('pending', 'KYC under review'),
        ('expired', 'KYC expired'),
        ('rejected', 'KYC rejected'),
    ], string='KYC', compute='_compute_esg_kyc_flag', compute_sudo=True,
        help='Set while this customer cannot be treated as verified. Empty '
             'once KYC is approved and still in date.')

    @api.depends('esg_kyc_status', 'esg_kyc_valid_until')
    def _compute_esg_kyc_flag(self):
        today = fields.Date.context_today(self)
        for partner in self:
            status = partner.esg_kyc_status
            if status == 'exempt':
                partner.esg_kyc_flag = False
            elif status == 'approved':
                lapsed = partner.esg_kyc_valid_until and partner.esg_kyc_valid_until < today
                partner.esg_kyc_flag = 'expired' if lapsed else False
            elif status in ('draft', 'submitted', 'pending_second'):
                partner.esg_kyc_flag = 'pending'
            elif status in ('rejected', 'expired'):
                partner.esg_kyc_flag = status
            else:
                partner.esg_kyc_flag = 'unverified'

    esg_kyc_approved_credit = fields.Monetary(
        compute='_compute_esg_kyc_summary', currency_field='esg_kyc_currency_id',
        string='Approved Credit (current company)')
    esg_kyc_currency_id = fields.Many2one(
        'res.currency', compute='_compute_esg_kyc_summary')
    esg_kyc_request_count = fields.Integer(
        compute='_compute_esg_kyc_summary', string='KYC Request Count')
    esg_kyc_can_decide = fields.Boolean(compute='_compute_esg_kyc_can_decide', compute_sudo=False)

    @api.depends_context('uid', 'company')
    @api.depends('esg_kyc_latest_request_id', 'esg_kyc_status')
    def _compute_esg_kyc_can_decide(self):
        for partner in self:
            partner.esg_kyc_can_decide = bool(partner.esg_kyc_latest_request_id.can_decide)


    esg_kyc_latest_request_id = fields.Many2one(
        'esglobal.kyc.request', compute='_compute_esg_kyc_summary')

    # ------------------------------------------------------------------
    # Summary compute (company-aware)
    # ------------------------------------------------------------------

    def _esg_kyc_request_partner(self):
        """KYC always attaches to the commercial customer."""
        self.ensure_one()
        return self.commercial_partner_id or self

    def _esg_kyc_company_requests(self, company):
        self.ensure_one()
        target = self._esg_kyc_request_partner()
        return self.env['esglobal.kyc.request'].sudo().search([
            ('partner_id', '=', target.id),
            ('company_id', '=', company.id),
        ])

    @api.model
    def _esg_kyc_find_matches(self, name=None, vat=None, licence=None, authority=None, email=None, phone=None):
        import re
        normalize_phone = lambda value: re.sub(r'\D', '', value or '')
        normalize_id = lambda value: re.sub(r'\s+', '', value or '').upper()
        domain = (email or '').rsplit('@', 1)[-1].lower() if '@' in (email or '') else ''
        if domain in ('gmail.com', 'outlook.com', 'hotmail.com', 'yahoo.com', 'live.com', 'icloud.com'):
            domain = ''
        exact, possible = self.browse(), self.browse()
        reasons = {}
        for partner in self.with_context(active_test=False).search([('parent_id', '=', False)]):
            strong, weak = [], []
            if vat and normalize_id(partner.vat) == normalize_id(vat):
                strong.append(_('Tax ID'))
            if licence and authority and normalize_id(partner.company_registry) == normalize_id(licence) and partner.esg_kyc_licensing_authority == authority:
                strong.append(_('Trade licence and authority'))
            if email and (partner.email or '').strip().lower() == (email or '').strip().lower():
                strong.append(_('Email address'))
            elif domain and (partner.email or '').lower().endswith('@' + domain):
                weak.append(_('Email domain'))
            # Phone and mobile are interchangeable in practice: the same number
            # is filed under either, so a match on one against the other is
            # still the same person.
            digits = normalize_phone(phone)
            # res.partner carries only `phone` in Odoo 19 - `mobile` was folded
            # into it - while crm.lead may still have both, so the field is read
            # only where it exists rather than assumed.
            partner_numbers = {normalize_phone(partner.phone)}
            if 'mobile' in partner._fields:
                partner_numbers.add(normalize_phone(partner.mobile))
            partner_numbers.discard('')
            if digits and len(digits) >= 7 and digits in partner_numbers:
                weak.append(_('Phone or mobile'))
            if name and name.strip().lower() in (partner.name or '').lower():
                weak.append(_('Company name'))
            if strong:
                exact |= partner
            elif weak:
                possible |= partner
            if strong or weak:
                reasons[partner.id] = ', '.join(str(item) for item in strong + weak)
        return exact, possible, reasons

    @api.depends('commercial_partner_id', 'commercial_partner_id.esg_kyc_request_ids',
                 'commercial_partner_id.esg_kyc_request_ids.state',
                 'commercial_partner_id.esg_kyc_request_ids.valid_until',
                 'commercial_partner_id.esg_kyc_request_ids.approved_credit',
                 'commercial_partner_id.esg_kyc_request_ids.step_ids.state',
                 'commercial_partner_id.esg_kyc_request_ids.step_ids.required',
                 'esg_kyc_request_ids.state', 'esg_kyc_request_ids.valid_until',
                 'esg_kyc_request_ids.approved_credit', 'esg_kyc_request_ids.company_id',
                 'commercial_partner_id.esg_kyc_grandfathered')
    @api.depends_context('company')
    def _compute_esg_kyc_summary(self):
        company = self.env.company
        for partner in self:
            if not isinstance(partner.id, int):
                partner.esg_kyc_status = 'none'
                partner.esg_kyc_valid_until = False
                partner.esg_kyc_currency_id = company.currency_id
                partner.esg_kyc_approved_credit = 0.0
                partner.esg_kyc_request_count = 0
                partner.esg_kyc_latest_request_id = False
                continue
            requests = partner._esg_kyc_company_requests(company)
            latest = requests.sorted('id')[-1:] if requests else requests
            partner.esg_kyc_status = latest.state if latest else (
                # The go-live exemption clears the gate; say so rather than
                # showing a cleared customer as "No KYC / KYC Pending".
                'exempt' if partner.commercial_partner_id.esg_kyc_grandfathered else 'none')
            if latest and latest.state == 'approved' and latest.valid_until and latest.valid_until < fields.Date.context_today(partner):
                partner.esg_kyc_status = 'expired'
            partner.esg_kyc_valid_until = latest.valid_until if latest else False
            partner.esg_kyc_currency_id = latest.currency_id if latest else company.currency_id
            approved = requests.filtered(lambda r: r.cleared).sorted('id')[-1:]
            partner.esg_kyc_approved_credit = approved.approved_credit if approved else 0.0
            partner.esg_kyc_request_count = len(requests)
            partner.esg_kyc_latest_request_id = latest.id if latest else False

    # ------------------------------------------------------------------
    # Gate used by opportunity/quotation creation paths
    # ------------------------------------------------------------------

    def _esg_kyc_intercompany_company(self):
        """Intercompany is recognised ONLY through real res.company.partner_id
        relationships (never through a lead/demo flag)."""
        self.ensure_one()
        return self.env['res.company'].sudo().search(
            [('partner_id', 'in', self.commercial_partner_id.ids)], limit=1)

    # --- Go-live grandfathering -------------------------------------------
    # Customers that already existed when the KYC gate was switched on. They
    # are exempt so trading is not stopped on day one, and the exemption is
    # recorded rather than faked: no KYC request is invented, nothing claims to
    # have been approved, and the flag can be cleared per customer as real KYC
    # arrives. New customers are never grandfathered.
    esg_kyc_grandfathered = fields.Boolean(
        string='KYC Grandfathered', copy=False, tracking=True, index=True,
        help='Existing customer at go-live: exempt from the KYC gate until its '
             'KYC is collected. This is an exemption, not an approval.')
    esg_kyc_grandfathered_on = fields.Date(
        string='Grandfathered On', copy=False, readonly=True)

    def action_esg_kyc_clear_grandfather(self):
        """Drop the go-live exemption once real KYC is on file."""
        for partner in self:
            partner.write({'esg_kyc_grandfathered': False})
            partner.message_post(body=_(
                'Go-live KYC exemption removed by %s; this customer now needs '
                'its own KYC approval.', self.env.user.name))
        return True

    def _esg_kyc_cleared_for(self, company):
        self.ensure_one()
        if not company or not company.esg_kyc_gate_enabled:
            return True
        if not self.active or not self.commercial_partner_id.active:
            return False
        requests = self._esg_kyc_company_requests(company).sorted('id')
        if requests and requests[-1].cleared:
            return True
        # Existing customer at go-live, exempt until its KYC is collected. A
        # customer that has since had a KYC decision is judged on that decision
        # above, so the exemption cannot override a rejection.
        if self.commercial_partner_id.esg_kyc_grandfathered and not requests:
            return True
        # Legitimate intercompany exemption: real company partner + company
        # configuration. Forging a partner-level flag cannot trigger it.
        if company.esg_kyc_intercompany_exempt and self._esg_kyc_intercompany_company():
            return True
        return False

    def action_esg_kyc_view_requests(self):
        """KYC history smart button: partner-scoped request list."""
        self.ensure_one()
        target = self._esg_kyc_request_partner()
        return {
            'type': 'ir.actions.act_window',
            'name': _('KYC History'),
            'res_model': 'esglobal.kyc.request',
            'view_mode': 'list,form',
            'domain': [('partner_id', '=', target.id)],
        }

    def _esg_kyc_is_existing_client(self, company):
        """True when this customer has already traded with this company.

        The client's own process flow asks "New client?" at qualification and
        sends an existing client straight to Qualified lead, skipping the KYC
        and credit check. A customer is existing here when the commercial
        partner, or any contact under it, has a confirmed order in this
        company - the same evidence a salesperson would use.

        This is deliberately narrower than it looks: it exempts the customer
        from the check at CONVERSION only. Confirming a sales order still
        requires KYC for everyone (see sale_order.py), which is the separate
        requirement that the documents are verified before an order is
        confirmed.
        """
        self.ensure_one()
        if not company or not company.esg_kyc_existing_client_exempt:
            return False
        commercial = self.commercial_partner_id
        return bool(self.env['sale.order'].sudo().search_count([
            ('company_id', '=', company.id),
            ('state', 'in', ('sale', 'done')),
            ('partner_id', 'child_of', commercial.id),
        ], limit=1))

    def _esg_kyc_assert_usable(self, company, usage):
        """Block uses that explicitly require KYC clearance for the company."""
        for partner in self:
            if company.esg_kyc_gate_enabled and (not partner.active or not partner.commercial_partner_id.active):
                raise UserError(_('This Contact is archived or awaiting its existing Contact approval. Complete that approval before using it on %s; KYC approval does not activate Contacts.', usage))
            if partner._esg_kyc_cleared_for(company):
                continue
            raise UserError(_(
                "Customer '%(partner)s' has no valid KYC clearance for "
                "%(company)s and cannot proceed with %(usage)s.\n"
                "Use 'Verify Customer' on the lead (or Contacts → KYC) to "
                "review the customer, submit KYC evidence and obtain approval "
                "before proceeding.\n"
                "(Intercompany customers are exempt only when linked to a "
                "res.company partner and the company allows the exemption.)",
                partner=partner.display_name,
                company=company.display_name,
                usage=usage))

