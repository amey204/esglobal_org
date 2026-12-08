from odoo import api, fields, models, _
from odoo.exceptions import UserError


class EsglobalKycVerify(models.TransientModel):
    _name = 'esglobal.kyc.verify'
    _description = 'Customer Verification'
    lead_id = fields.Many2one('crm.lead')
    # Verifying a customer is not a Gate 1 decision, so it must not convert a
    # lead that has none: Save & Convert hides until the unit head decides.
    esg_gate1_convert_locked = fields.Boolean(related='lead_id.esg_gate1_convert_locked')
    partner_id = fields.Many2one('res.partner', string='Current Customer')
    name = fields.Char(string='Company Name')
    vat = fields.Char(string='Tax ID (TRN)')
    company_registry = fields.Char(string='Trade Licence No.')
    licensing_authority = fields.Selection(related='lead_id.licensing_authority')
    email = fields.Char()
    phone = fields.Char()
    customer_kind = fields.Selection([('company', 'Company'), ('individual', 'Individual')], default='company', required=True)
    parent_partner_id = fields.Many2one('res.partner', string='Parent Company')
    search_on_open = fields.Boolean()
    selected_partner_id = fields.Many2one('res.partner', string='Selected Customer')
    exact_match_ids = fields.Many2many('res.partner', 'esg_kyc_verify_exact_rel', string='Exact Matches')
    possible_match_ids = fields.Many2many('res.partner', 'esg_kyc_verify_possible_rel', string='Possible Matches')
    archived_match_ids = fields.Many2many('res.partner', 'esg_kyc_verify_archived_rel', string='Archived Duplicates')
    searched = fields.Boolean()
    candidate_ids = fields.One2many('esglobal.kyc.verify.candidate', 'wizard_id', string='Matching Customers')

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for wizard in records:
            wizard._search_matches()
        return records

    esg_can_create_now = fields.Boolean(
        compute='_compute_esg_can_create_now',
        help='True when the lead carries something that identifies a real '
             'business, so the customer is worth creating now.')
    esg_create_hint = fields.Char(compute='_compute_esg_can_create_now')

    # Free mailboxes identify a person, not a company.
    _ESG_FREE_DOMAINS = (
        'gmail.com', 'outlook.com', 'hotmail.com', 'yahoo.com', 'live.com',
        'icloud.com', 'aol.com', 'protonmail.com', 'rediffmail.com',
    )

    @api.depends('vat', 'company_registry', 'licensing_authority', 'email')
    def _compute_esg_can_create_now(self):
        """Is there enough here to be worth a customer record?

        A name on its own is what fills a database with customers nobody ever
        traded with. A tax ID, a trade licence or a company's own mail domain
        identifies a real business, and that is worth creating at once - the
        salesperson can start KYC without waiting for the lead to convert.
        """
        for wizard in self:
            domain = ''
            if '@' in (wizard.email or ''):
                domain = (wizard.email or '').rsplit('@', 1)[-1].strip().lower()
            business_domain = bool(domain) and domain not in wizard._ESG_FREE_DOMAINS
            wizard.esg_can_create_now = bool(
                wizard.vat
                or (wizard.company_registry and wizard.licensing_authority)
                or business_domain)
            wizard.esg_create_hint = '' if wizard.esg_can_create_now else _(
                'Add the Tax ID (TRN), or the trade licence and its authority, '
                'or a company email address, to create this customer now. '
                'Without one it stays a prospect on the lead and the customer '
                'is created when the lead converts.')

    def _search_matches(self):
        self.ensure_one()
        exact, possible, reasons = self.env['res.partner']._esg_kyc_find_matches(
            self.name, self.vat, self.company_registry, self.licensing_authority, self.email, self.phone)
        archived = (exact | possible).filtered(lambda partner: not partner.active)
        self.write({
            'exact_match_ids': [fields.Command.set(exact.ids)],
            'possible_match_ids': [fields.Command.set(possible.ids)],
            'archived_match_ids': [fields.Command.set(archived.ids)], 'searched': True,
            'candidate_ids': [fields.Command.clear()] + [fields.Command.create({
                'partner_id': partner.id, 'matched_on': reasons[partner.id],
                'match_kind': 'exact' if partner in exact else 'possible',
            }) for partner in exact | possible],
        })
        return exact, possible

    def action_search(self):
        self._search_matches()
        return self._reopen()

    def action_use_existing(self):
        self.ensure_one()
        partner = self.selected_partner_id
        if not partner:
            raise UserError(_('Select a customer explicitly; matches are never linked automatically.'))
        partner.check_access('read')
        if self.lead_id:
            self.lead_id.write({'partner_id': partner.id})
            self.lead_id.message_post(body=_(
                'Customer verified against an existing record: %(partner)s, '
                'chosen by %(user)s from the matches on this lead.',
                partner=partner.display_name, user=self.env.user.name))
        self.partner_id = partner
        return self._esg_next_after_identify(partner)

    def _esg_partner_vals(self):
        """The customer as the wizard has it, ready for create()."""
        self.ensure_one()
        lead = self.lead_id
        return {
            'name': self.name,
            'is_company': self.customer_kind == 'company',
            'parent_id': self.parent_partner_id.id or False,
            'vat': self.vat or False,
            'company_registry': self.company_registry or False,
            'email': self.email or False,
            'phone': self.phone or False,
            'website': lead.website or False,
            'street': lead.street or False,
            'city': lead.city or False,
            'state_id': lead.state_id.id or False,
            'country_id': lead.country_id.id or False,
            'esg_kyc_licensing_authority': self.licensing_authority or False,
            'esg_kyc_vat_registered': bool(self.vat),
            'esg_kyc_origin_lead_id': lead.id,
            'user_id': lead.user_id.id or False,
            'esg_kyc_type_id': self.env.ref('esglobal_kyc.esg_kyc_type_mainland').id,
        }

    def _esg_open_kyc_submit(self, partner):
        """Continue straight into the KYC step.

        The agreed flow is one pass: identify the customer, then raise its KYC.
        Dropping the user on the contact form ended the flow silently - the
        customer was linked, no request was ever raised, and the lead went on
        asking to verify a customer that had already been created.
        """
        self.ensure_one()
        lead = self.lead_id
        company = lead.company_id or self.env.company
        wizard = self.env['esglobal.kyc.submit'].with_company(company).create({
            'partner_id': partner.id,
            'company_id': company.id,
            'origin_lead_id': lead.id,
            'kyc_type_id': (partner.esg_kyc_type_id
                            or self.env.ref('esglobal_kyc.esg_kyc_type_mainland')).id,
            'currency_id': company.currency_id.id,
        })
        wizard._onchange_kyc_type_id()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Submit KYC'),
            'res_model': 'esglobal.kyc.submit',
            'res_id': wizard.id,
            'view_mode': 'form',
            'target': 'new',
            'context': {'allowed_company_ids': (self.env.companies | company).ids},
        }

    def _esg_prospect_vals(self):
        """The prospect's details, kept on the lead until it converts."""
        self.ensure_one()
        return {
            'partner_name': self.name,
            'tax_id_trn': self.vat or False,
            'trade_licence_no': self.company_registry or False,
            'email_from': self.email or self.lead_id.email_from,
            'phone': self.phone or self.lead_id.phone,
            'esg_prospect_confirmed': True,
        }

    def action_confirm_prospect(self):
        """Nothing identifying yet: keep it on the lead, create nothing."""
        self.ensure_one()
        if not self.name:
            raise UserError(_('A company/customer name is required.'))
        lead = self.lead_id
        if not lead:
            raise UserError(_('This wizard is not attached to a lead.'))
        lead.write(self._esg_prospect_vals())
        lead.message_post(body=_(
            'New prospect confirmed by %(user)s: %(name)s. No customer record '
            'is created yet - it is created when this lead is converted.',
            user=self.env.user.name, name=self.name))
        return {'type': 'ir.actions.act_window_close'}

    def action_create_customer(self):
        """Enough to identify a real business: create the customer now."""
        self.ensure_one()
        if not self.name:
            raise UserError(_('A company/customer name is required.'))
        if not self.esg_can_create_now:
            raise UserError(self.esg_create_hint)
        exact, possible = self._search_matches()
        if exact:
            raise UserError(_('An existing customer has this Tax ID or licence. Select that customer to avoid a duplicate.'))
        lead = self.lead_id
        if not lead:
            raise UserError(_('This wizard is not attached to a lead.'))
        company = lead.company_id or self.env.company
        partner = self.env['res.partner'].with_company(company).create(self._esg_partner_vals())
        lead.write(dict(self._esg_prospect_vals(), partner_id=partner.id))
        self.partner_id = partner
        lead.message_post(body=_(
            'Customer created from this lead by %(user)s: %(partner)s. KYC is '
            'not yet approved, so the lead stays flagged Unverified.',
            user=self.env.user.name, partner=partner.display_name))
        return self._esg_next_after_identify(partner)

    def _esg_next_after_identify(self, partner):
        """Identify, then straight into the KYC documents -- one pass, every company.

        A customer already cleared, or whose KYC is already with Finance, has
        nothing to upload, so the wizard just closes.
        """
        self.ensure_one()
        company = (self.lead_id.company_id or self.env.company)
        target = partner.commercial_partner_id or partner
        if target._esg_kyc_cleared_for(company) or \
                target.with_company(company).esg_kyc_status in ('submitted', 'pending_second', 'approved'):
            return {'type': 'ir.actions.act_window_close'}
        return self._esg_open_kyc_submit(target)

    def action_submit_kyc(self):
        self.ensure_one()
        if not self.partner_id:
            raise UserError(_('Create or select a customer first.'))
        if self.lead_id and not self.lead_id.partner_id:
            self.lead_id.partner_id = self.partner_id
        return self._esg_open_kyc_submit(self.partner_id)

    def _esg_link(self, partner):
        """Attach the customer to the lead and say so in the chatter."""
        self.ensure_one()
        lead = self.lead_id
        if lead and lead.partner_id != partner:
            lead.write({'partner_id': partner.id})
        self.partner_id = partner
        return lead

    def action_link_and_convert(self):
        """Verify the customer and convert the lead in one step.

        The flow treats these as one action: the moment the customer is
        settled there is nothing further to decide, so sending the user back
        to a second screen that asks again whether to create or link a
        customer only invites the duplicate this wizard exists to prevent.
        """
        self.ensure_one()
        lead = self.lead_id
        if not lead:
            raise UserError(_('This wizard is not attached to a lead.'))
        partner = self.selected_partner_id or self.partner_id
        if partner:
            partner.check_access('read')
            self._esg_link(partner)
        else:
            # A new customer: this is the moment it earns a record.
            if not self.name:
                raise UserError(_('Select a customer, or enter the name of the '
                                  'new one, before converting.'))
            exact, possible = self._search_matches()
            if exact:
                raise UserError(_('An existing customer has this Tax ID or licence. '
                                  'Select that customer to avoid a duplicate.'))
            company = lead.company_id or self.env.company
            lead.write(self._esg_prospect_vals())
            partner = self.env['res.partner'].with_company(company).create(self._esg_partner_vals())
            self._esg_link(partner)
        if lead.type != 'opportunity':
            lead.convert_opportunity(partner)
        lead.message_post(body=_(
            'Customer verified and lead converted in one step: %(partner)s, by '
            '%(user)s.', partner=partner.display_name, user=self.env.user.name))
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'crm.lead',
            'res_id': lead.id,
            'view_mode': 'form',
            'context': {'allowed_company_ids': (self.env.companies | (lead.company_id or self.env.company)).ids},
        }

    def action_merge_duplicates(self):
        """Hand the matches to Odoo's own merge wizard.

        Finding the duplicate is this wizard's job; merging is not. Odoo's
        merge knows how to carry orders, invoices and messages onto the record
        that is kept, so the matches go there and the decision of what to keep
        stays with the person looking at both records.
        """
        self.ensure_one()
        partners = (self.partner_id | self.selected_partner_id
                    | self.candidate_ids.partner_id | self.exact_match_ids
                    | self.possible_match_ids | self.archived_match_ids)
        if len(partners) < 2:
            raise UserError(_('Search for customers first: there has to be more '
                              'than one record before anything can be merged.'))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Merge Customers'),
            'res_model': 'base.partner.merge.automatic.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'active_model': 'res.partner',
                'active_ids': partners.ids,
                'active_id': partners[:1].id,
            },
        }

    def _reopen(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form', 'target': 'new'}


class EsglobalKycVerifyCandidate(models.TransientModel):
    _name = 'esglobal.kyc.verify.candidate'
    _description = 'Customer Verification Match'
    wizard_id = fields.Many2one('esglobal.kyc.verify', required=True, ondelete='cascade')
    partner_id = fields.Many2one('res.partner', required=True)
    vat = fields.Char(related='partner_id.vat')
    company_registry = fields.Char(related='partner_id.company_registry')
    matched_on = fields.Char()
    match_kind = fields.Selection([('exact', 'Exact'), ('possible', 'Possible')])
    active_customer = fields.Boolean(related='partner_id.active')
    kyc_status = fields.Char(compute='_compute_summary')
    credit_limit = fields.Monetary(compute='_compute_summary', currency_field='currency_id')
    currency_id = fields.Many2one('res.currency', compute='_compute_summary')

    def _compute_summary(self):
        for line in self:
            company = line.wizard_id.lead_id.company_id or self.env.company
            partner = line.partner_id.with_company(company)
            line.kyc_status = dict(partner._fields['esg_kyc_status'].selection).get(partner.esg_kyc_status)
            line.credit_limit = partner.esg_kyc_approved_credit
            line.currency_id = partner.esg_kyc_currency_id

    def action_select(self):
        """One click finishes the job: this row's customer goes on the lead."""
        self.ensure_one()
        if not self.partner_id.active:
            raise UserError(_(
                "'%(partner)s' is archived, so it cannot be put on a lead. If it "
                "is the same customer, use Merge Customers to fold it into the "
                "record you are keeping; otherwise ignore it and carry on.",
                partner=self.partner_id.display_name))
        self.wizard_id.selected_partner_id = self.partner_id
        return self.wizard_id.action_use_existing()
