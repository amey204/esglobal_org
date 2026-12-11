# -*- coding: utf-8 -*-
# Part of custom_crm_sales. See LICENSE file for full copyright and licensing details.
from odoo import _, api, fields, models, Command
from odoo.exceptions import UserError, ValidationError


RESPONSIBILITY_SELECTION = [
    ('company', 'Company'),
    ('employee', 'Employee'),
    ('client', 'Client'),
    ('na', 'Not Applicable'),
]


class CrmLead(models.Model):
    """Service requirement fields added on top of the standard CRM lead."""
    _inherit = 'crm.lead'

    user_id = fields.Many2one(
        string='Assigned To',
        domain=lambda self: [('share', '=', False), ('company_ids', 'in', self.env.company.ids)],
    )

    def _get_lead_quotation_domain(self):
        """Keep the originating quotation in CRM history after confirmation."""
        return [('state', 'in', ('draft', 'sent', 'sale', 'cancel'))]

    def _get_action_view_sale_quotation_domain(self):
        return self._get_lead_quotation_domain()

    def action_view_sale_quotation(self):
        action = super().action_view_sale_quotation()
        # sale_crm applies the Draft search filter even when the action domain
        # includes a confirmed order. Remove that filter for the history view.
        action['context'] = dict(action.get('context') or {})
        action['context'].pop('search_default_draft', None)
        action['name'] = _('Quotation History')
        return action

    # Existing fields
    esg_assignment_approved = fields.Boolean(
        string='Assignment Approved', compute='_compute_esg_assignment_approved',
    )

    # BOQ lines, margin rolled up from the linked BOQ lines.
    # Service line / service type already exist on crm.lead in service_catalog.py.
    esg_boq_line_ids = fields.One2many('esg.boq.line', 'lead_id', string='BOQ Lines', copy=True)
    esg_boq_component_line_ids = fields.One2many(
        'esg.boq.component.line', 'lead_id', string='Opportunity BOQ Components', copy=False,
    )
    esg_boq_available_product_ids = fields.Many2many(
        'product.product', string='Services on requirements',
        compute='_compute_esg_boq_available_product_ids',
    )
    esg_boq_selected_service_line_id = fields.Many2one(
        'esg.boq.line', string='Service line to cost',
        domain="[('lead_id', '=', id), ('product_id', 'in', esg_boq_available_product_ids)]", copy=False,
        help='Choose a service from the summary. Its component BOQ appears directly below.',
    )
    esg_selected_boq_unit_cost = fields.Monetary(
        string='Cost / Service UoM', currency_field='esg_boq_currency_id',
        compute='_compute_esg_selected_boq_controls', inverse='_inverse_esg_selected_boq_unit_cost',
    )
    esg_selected_boq_unit_price = fields.Monetary(
        string='Client Rate / Service UoM', currency_field='esg_boq_currency_id',
        compute='_compute_esg_selected_boq_controls', inverse='_inverse_esg_selected_boq_unit_price',
    )
    esg_selected_boq_markup_percent = fields.Float(
        string='Line Markup %', compute='_compute_esg_selected_boq_controls',
        inverse='_inverse_esg_selected_boq_markup_percent', digits=(16, 2),
    )
    esg_selected_boq_margin_percent = fields.Float(
        string='Margin %', compute='_compute_esg_selected_boq_controls',
        inverse='_inverse_esg_selected_boq_margin_percent', digits=(16, 2),
    )
    esg_selected_boq_component_cost = fields.Monetary(
        string='BOQ Cost / Service UoM', currency_field='esg_boq_currency_id',
        compute='_compute_esg_selected_boq_controls',
    )
    esg_selected_boq_component_price = fields.Monetary(
        string='BOQ Price / Service UoM', currency_field='esg_boq_currency_id',
        compute='_compute_esg_selected_boq_controls',
    )
    esg_standalone_service_ids = fields.One2many(
        'esg.crm.standalone.service', 'lead_id', string='Standalone Services', copy=True,
    )
    esg_present_service_lines_as_bundle = fields.Boolean(
        string='Present Service Lines as One Bundle', default=False,
        help='When enabled, generated manpower and service-scope quotation lines are combined into one service bundle line. Standalone services remain separate.',
    )
    esg_bundle_product_id = fields.Many2one(
        'product.product', string='Bundle Product',
        domain="[('type', '=', 'service'), ('sale_ok', '=', True),"
               " ('product_tmpl_id.esg_product_kind', '=', 'bundle'),"
               " '|', ('product_tmpl_id.esg_service_type_ids', '=', False),"
               " ('product_tmpl_id.esg_service_type_ids', 'in', [esg_service_type_id])]",
        check_company=True,
        help='Only bundles offered for this enquiry\'s service type are listed '
             '(a bundle with no service type is offered everywhere).',
    )
    esg_bundle_description = fields.Char(
        string='Bundle Quotation Description',
        help='Text shown on the single customer-facing bundle line.',
    )
    esg_boq_currency_id = fields.Many2one('res.currency', compute='_compute_esg_boq_totals')
    esg_boq_total_cost = fields.Monetary(
        string='Total Cost', currency_field='esg_boq_currency_id', compute='_compute_esg_boq_totals',
    )
    esg_boq_total_price = fields.Monetary(
        string='Total Selling Price', currency_field='esg_boq_currency_id', compute='_compute_esg_boq_totals',
    )
    esg_total_margin = fields.Monetary(
        string='Total Margin', currency_field='esg_boq_currency_id', compute='_compute_esg_boq_totals',
    )
    esg_boq_total_margin_percent = fields.Float(
        string='Overall Margin %', compute='_compute_esg_boq_totals', digits=(16, 2),
    )
    esg_below_margin_min = fields.Boolean(
        string='Below Minimum Margin', compute='_compute_esg_below_margin_min', store=True,
        help='Set when any BOQ line is priced below its Service Type\'s minimum margin.',
    )
    esg_margin_policy_band = fields.Char(
        string='Margin Policy', compute='_compute_esg_margin_policy_band',
        help='The margin band this enquiry is held to, from its Service Type. '
             'The artifact states the totals against it - a margin means little '
             'without the band it is judged by.')

    # ------------------------------------------------------------------
    # The rate panel the flow carries on a service, stated for the deal.
    # Three readings of the same figures: what the cost is made of, how the
    # client rate was arrived at, and whether that rate may leave the
    # building. A total on its own says none of that.
    # ------------------------------------------------------------------
    esg_boq_own_cost_total = fields.Monetary(
        string='Own Resource Cost', currency_field='esg_boq_currency_id',
        compute='_compute_esg_boq_cost_buildup',
        help='Delivered by our own people and assets, at internal base prices.')
    esg_boq_vendor_cost_total = fields.Monetary(
        string='Third Party Cost', currency_field='esg_boq_currency_id',
        compute='_compute_esg_boq_cost_buildup',
        help='Bought in, at vendor rates.')
    esg_boq_own_cost_label = fields.Char(
        string='Own Resource Detail', compute='_compute_esg_boq_cost_buildup')
    esg_boq_vendor_cost_label = fields.Char(
        string='Third Party Detail', compute='_compute_esg_boq_cost_buildup')
    esg_overhead_percent = fields.Float(
        string='Overhead & Admin Uplift %', digits=(16, 2), default=0.0, copy=True,
        help='Applied to the direct cost above to reach the cost this deal is '
             'priced from. Left at zero the deal is priced on direct cost alone.')
    esg_boq_overhead_amount = fields.Monetary(
        string='Overhead & Admin', currency_field='esg_boq_currency_id',
        compute='_compute_esg_boq_cost_buildup')
    esg_boq_cost_with_overhead = fields.Monetary(
        string='Cost incl. Overhead', currency_field='esg_boq_currency_id',
        compute='_compute_esg_boq_cost_buildup',
        help='Direct cost plus overhead. This is the figure margin is measured against.')

    @api.depends('esg_boq_line_ids.cost_total', 'esg_boq_line_ids.esg_source_type',
                 'esg_boq_line_ids.esg_valid_until', 'esg_boq_line_ids.esg_rate_expired',
                 'esg_boq_component_line_ids.cost_subtotal',
                 'esg_boq_component_line_ids.source_type',
                 'esg_overhead_percent', 'esg_boq_total_cost')
    def _compute_esg_boq_cost_buildup(self):
        today = fields.Date.context_today(self)
        for lead in self:
            own = vendor = 0.0
            own_items = vendor_items = dynamic = expired = 0
            for line in lead.esg_boq_line_ids:
                # A bundle states its source per component; a standalone item
                # states it on the line, because it has no components.
                components = line.component_line_ids
                basis = sum(components.mapped('cost_subtotal'))
                if components and basis:
                    # Each component keeps its source, but its share is of the
                    # LINE's cost. Summing the bare components left out whatever
                    # the line carries on top of them -- a service's own overhead,
                    # a typed override -- so this panel showed a cheaper deal and
                    # a fatter margin than the lines it sits beside: 70,080 at
                    # 32% against 79,200 at 23.6% on the same catering deal.
                    rows = [(row.source_type, line.cost_total * row.cost_subtotal / basis,
                             row.valid_until) for row in components]
                else:
                    rows = [(line.esg_source_type, line.cost_total, line.esg_valid_until)]
                for source, amount, valid_until in rows:
                    if source == 'vendor':
                        vendor += amount
                        vendor_items += 1
                        if valid_until:
                            dynamic += 1
                            if valid_until < today:
                                expired += 1
                    else:
                        own += amount
                        own_items += 1
            lead.esg_boq_own_cost_total = own
            lead.esg_boq_vendor_cost_total = vendor
            lead.esg_boq_own_cost_label = _('%s items · internal base prices') % own_items
            lead.esg_boq_vendor_cost_label = _(
                '%(items)s items · %(dynamic)s dynamic · %(expired)s expired',
                items=vendor_items, dynamic=dynamic, expired=expired)
            direct = own + vendor
            lead.esg_boq_overhead_amount = direct * lead.esg_overhead_percent / 100.0
            lead.esg_boq_cost_with_overhead = direct + lead.esg_boq_overhead_amount

    # -- 2 - Pricing method ---------------------------------------------
    # Expected Revenue is what the pipeline, the forecast and every report on
    # top of them read. Left to be typed, it stayed at zero while the deal was
    # worth 25,000, so an opportunity with a priced BOQ still forecast nothing.
    # The client rate IS the expected revenue of an ES Global opportunity, so
    # it follows it. Stored and not readonly, so a figure typed over it stays
    # until the rate next moves.
    expected_revenue = fields.Monetary(
        compute='_compute_esg_expected_revenue', store=True, readonly=False)

    def _esg_stored_expected_revenue(self):
        """The revenue as the table holds it.

        Every record handed to a compute has to be assigned, including the ones
        with no BOQ behind them. Reading the field being computed would recurse,
        so the row is read straight from the table -- the same approach the BOQ
        line takes for its own rates.
        """
        saved_ids = [i for i in self.ids if isinstance(i, int)]
        if not saved_ids:
            return {}
        self.env.cr.execute(
            'SELECT id, expected_revenue FROM crm_lead WHERE id IN %s',
            (tuple(saved_ids),))
        return {row[0]: row[1] or 0.0 for row in self.env.cr.fetchall()}

    @api.depends('esg_boq_client_rate')
    def _compute_esg_expected_revenue(self):
        stored = self._esg_stored_expected_revenue()
        for lead in self:
            lead.expected_revenue = (
                lead.esg_boq_client_rate or stored.get(lead.id, 0.0))

    esg_uplift_allocation = fields.Selection(
        [('proportional', 'Across all lines, by value'), ('main', 'On the main line only')],
        string='Uplift Goes On', default='proportional', required=True, copy=True,
        help='Where the deal-level uplift and markup sit on an itemised quotation. '
             'Across all lines keeps every line at the same uplift. On the main '
             'line only puts all of it on the highest-value line, so the others '
             'show their BOQ price. The client rate is the same either way.')
    esg_pricing_method = fields.Selection(
        [('markup', 'Add a markup'), ('target', 'Target client rate')],
        string='Pricing Method', default='markup', required=True, copy=True,
        help='Add a percentage to the running total, or name the rate the '
             'tender caps and let the markup follow from it. The markup is '
             'applied to the running total above it, not to cost -- the old '
             'label said cost and meant something else.')
    # Opens at the markup the lines already carry, so the panel states the
    # deal as it stands rather than contradicting it from the first render.
    # Type a different one and apply it to reprice.
    esg_markup_percent = fields.Float(
        string='Markup %', digits=(16, 2), default=0.0, copy=True,
        help='Applied to the price after the build-up. Typed, not derived: it '
             'used to open at whatever markup the lines happened to carry over '
             'cost, which is a different measure and left the panel arguing with '
             'its own lines.')
    esg_policy_target_percent = fields.Float(
        string='Policy Target Margin %', related='esg_service_type_id.margin_target_percent',
        readonly=True)
    esg_target_client_rate = fields.Monetary(
        string='Target Client Rate', currency_field='esg_boq_currency_id', copy=True,
        help='A tender ceiling. The margin follows from it rather than the other way round.')
    esg_boq_client_rate = fields.Monetary(
        string='Client Rate', currency_field='esg_boq_currency_id',
        compute='_compute_esg_boq_pricing',
        help='What this deal is priced at under the chosen method.')
    esg_boq_margin_on_client_rate = fields.Float(
        string='Margin on Client Rate', compute='_compute_esg_boq_pricing', digits=(16, 2),
        help='Measured against the cost including overhead.')
    esg_buildup_amount = fields.Monetary(
        string='Uplift Amount', currency_field='esg_boq_currency_id',
        compute='_compute_esg_boq_pricing')
    esg_price_after_buildup = fields.Monetary(
        string='After Uplift', currency_field='esg_boq_currency_id',
        compute='_compute_esg_boq_pricing',
        help='What the service lines add up to, plus the build-up. The pricing '
             'method is applied to this.')

    @api.depends('esg_pricing_method', 'esg_markup_percent', 'esg_target_client_rate',
                 'esg_boq_cost_with_overhead', 'esg_boq_total_price',
                 'esg_overhead_percent')
    def _compute_esg_boq_pricing(self):
        """Price the deal from what its lines sell for.

        Each line already starts at its product's price and carries the margin
        typed on it. The build-up is a percentage of that total and the pricing
        method is applied to the result: two lines at 1,100 and 1,200 make
        2,300, a 10% build-up makes 2,530, and a 10% markup makes 2,783.

        The rate stays a deal-level figure and never writes back to the lines.
        That is what keeps it stable: a markup that raised the lines would raise
        the total it is calculated from, and the rate would climb every time
        anyone applied it.
        """
        for lead in self:
            cost = lead.esg_boq_cost_with_overhead
            base = lead.esg_boq_total_price
            lead.esg_buildup_amount = base * lead.esg_overhead_percent / 100.0
            after_buildup = base + lead.esg_buildup_amount
            lead.esg_price_after_buildup = after_buildup
            if lead.esg_pricing_method == 'target':
                rate = lead.esg_target_client_rate
            else:
                rate = after_buildup * (1.0 + lead.esg_markup_percent / 100.0)
            lead.esg_boq_client_rate = rate
            lead.esg_boq_margin_on_client_rate = (
                (rate - cost) / rate * 100.0 if rate else 0.0)

    # -- 3 - Policy, approval and validity -------------------------------
    esg_margin_policy_verdict = fields.Char(
        string='Margin Policy Verdict', compute='_compute_esg_boq_policy',
        help='Where the client rate sits against the band, in the words the '
             'approver will use.')
    esg_margin_policy_breached = fields.Boolean(compute='_compute_esg_boq_policy')
    esg_approval_requirement = fields.Char(
        string='Approval', compute='_compute_esg_boq_policy',
        help='Who has to sign this rate off before it can be quoted.')
    esg_rate_validity_label = fields.Char(
        string='Rate Validity', compute='_compute_esg_boq_policy',
        help='How long the vendor rates behind this cost hold.')
    esg_client_sees = fields.Char(
        string='Client Sees', compute='_compute_esg_boq_policy',
        help='What the quotation will show. BOQ items never print.')

    @api.depends('esg_boq_margin_on_client_rate', 'esg_boq_client_rate',
                 'esg_margin_policy_band',
                 'esg_service_type_id.margin_min_percent',
                 'esg_service_type_id.margin_max_percent',
                 'esg_present_service_lines_as_bundle', 'esg_bundle_product_id',
                 'esg_boq_line_ids.esg_valid_until', 'esg_boq_line_ids.product_id',
                 'esg_boq_component_line_ids.valid_until',
                 'esg_boq_component_line_ids.component_id',
                 'esg_boq_component_line_ids.source_type')
    def _compute_esg_boq_policy(self):
        today = fields.Date.context_today(self)
        for lead in self:
            service_type = lead.esg_service_type_id
            low = service_type.margin_min_percent if service_type else 0.0
            high = service_type.margin_max_percent if service_type else 0.0
            margin = lead.esg_boq_margin_on_client_rate
            breached = False
            # Short enough to read as a badge. The band is named inside the
            # verdict, so a separate Margin band row said the same thing twice.
            if low and margin < low:
                lead.esg_margin_policy_verdict = _('Below minimum %g%%') % low
                breached = True
            elif high and margin > high:
                lead.esg_margin_policy_verdict = _('Above maximum %g%%') % high
                breached = True
            elif low or high:
                lead.esg_margin_policy_verdict = _('Within %s') % lead.esg_margin_policy_band
            else:
                lead.esg_margin_policy_verdict = _('No band set')
            lead.esg_margin_policy_breached = breached
            lead.esg_approval_requirement = (
                _('Commercial team') if breached else _('Not required'))

            # Validity: a rate bought in from a vendor holds only as long as
            # the quote behind it. An internal base price has no expiry.
            dated = lead.esg_boq_component_line_ids.filtered(
                lambda row: row.source_type == 'vendor' and row.valid_until)
            dated_lines = lead.esg_boq_line_ids.filtered(
                lambda line: not line.component_line_ids
                and line.esg_source_type == 'vendor' and line.esg_valid_until)
            dates = dated.mapped('valid_until') + dated_lines.mapped('esg_valid_until')
            if not dates:
                lead.esg_rate_validity_label = _('Stable · no vendor quote behind it')
            else:
                soonest = min(dates)
                names = (dated.mapped('component_id.name')
                         + dated_lines.mapped('product_id.name'))
                expired = len([date for date in dates if date < today])
                label = _('Until %(date)s · %(count)s dynamic vendor rates (%(names)s)',
                          date=fields.Date.to_string(soonest), count=len(dates),
                          names=', '.join(dict.fromkeys(names)))
                if expired:
                    label += _(' · %s expired, refresh before fixing') % expired
                lead.esg_rate_validity_label = label

            currency = lead.esg_boq_currency_id or lead.company_id.currency_id
            rate = lead.esg_boq_client_rate
            amount = ('%s %s' % (currency.symbol or currency.name,
                                 '{:,.2f}'.format(rate)) if currency else '%.2f' % rate)
            if lead.esg_present_service_lines_as_bundle:
                lead.esg_client_sees = _('One line · %(amount)s · BOQ hidden', amount=amount)
            else:
                lead.esg_client_sees = _(
                    '%(count)s service lines · %(amount)s · BOQ hidden',
                    count=len(lead.esg_boq_line_ids), amount=amount)

    # -- Fixing the rate --------------------------------------------------
    # Until the rate is frozen the costing is a working draft. A quotation
    # built from a draft is a quotation nobody has stood behind, which is
    # the whole reason the flow gates it.
    esg_rate_fixed = fields.Boolean(
        string='Rate Frozen', copy=False, readonly=True,
        help='Set when the costing was signed off. Quotations are built from a frozen rate.')
    esg_rate_fixed_on = fields.Datetime(string='Rate Frozen On', copy=False, readonly=True)
    esg_rate_fixed_by = fields.Many2one(
        'res.users', string='Rate Frozen By', copy=False, readonly=True)
    esg_rate_approval_state = fields.Selection(
        [('none', 'Not required'), ('pending', 'Awaiting commercial team'),
         ('approved', 'Approved')],
        string='Rate Approval', default='none', copy=False, readonly=True)
    esg_rate_approval_reason = fields.Text(
        string='Approval Reason', copy=False, readonly=True,
        help='Why a rate outside the band was accepted.')
    esg_rate_draft_label = fields.Char(
        string='Rate Status', compute='_compute_esg_rate_draft_label')
    esg_fix_rate_label = fields.Char(
        string='Freeze Rate Label', compute='_compute_esg_rate_draft_label')

    @api.depends('esg_rate_fixed', 'esg_rate_approval_state', 'esg_boq_client_rate',
                 'esg_margin_policy_breached', 'esg_boq_currency_id')
    def _compute_esg_rate_draft_label(self):
        for lead in self:
            currency = lead.esg_boq_currency_id or lead.company_id.currency_id
            amount = '%s %s' % (currency.symbol or currency.name or '',
                                '{:,.2f}'.format(lead.esg_boq_client_rate))
            if not lead.esg_rate_fixed:
                lead.esg_rate_draft_label = _('Draft · not yet available on quotations')
            elif lead.esg_rate_approval_state == 'pending':
                lead.esg_rate_draft_label = _('Frozen · awaiting commercial team approval')
            else:
                lead.esg_rate_draft_label = _('Frozen · available on quotations')
            lead.esg_fix_rate_label = (
                _('Freeze rate %s & request approval') % amount
                if lead.esg_margin_policy_breached else _('Freeze rate %s') % amount)

    def action_esg_apply_target_rate_to_lines(self):
        """Scale every line so the deal lands on the tender ceiling.

        Each line keeps its share of the revenue; only the total moves. A
        deal with no price to scale cannot be reached this way, and saying
        so beats silently dividing by zero.
        """
        self.ensure_one()
        if self.esg_pricing_method != 'target':
            raise UserError(_('Switch to Target client rate first.'))
        if not self.esg_target_client_rate:
            raise UserError(_('Set the target client rate the tender caps this at.'))
        current = self.esg_boq_total_price
        if not current:
            raise UserError(_(
                'The service lines carry no price yet, so there is nothing to '
                'scale. Price them, or mark the cost up instead.'))
        factor = self.esg_target_client_rate / current
        for line in self.esg_boq_line_ids:
            line.unit_price = line.unit_price * factor
        return False

    def action_esg_fix_rate(self):
        """Freeze the costing, and ask for approval where the band says so."""
        self.ensure_one()
        if not self.esg_boq_line_ids:
            raise UserError(_('There is nothing to freeze: this deal has no service lines.'))
        if not self.esg_boq_client_rate:
            raise UserError(_('Price the deal before freezing its rate.'))
        expired = self.esg_boq_component_line_ids.filtered('is_expired')
        if expired:
            raise UserError(_(
                'Refresh the expired vendor rates first: %s. A frozen rate built '
                'on a lapsed quote is one the vendor will not honour.',
                ', '.join(dict.fromkeys(expired.mapped('component_id.display_name')))))
        self.write({
            'esg_rate_fixed': True,
            'esg_rate_fixed_on': fields.Datetime.now(),
            'esg_rate_fixed_by': self.env.user.id,
            'esg_rate_approval_state': 'pending' if self.esg_margin_policy_breached else 'none',
        })
        if self.esg_margin_policy_breached:
            self.activity_schedule(
                'mail.mail_activity_data_todo',
                summary=_('Approve the rate on %s') % self.display_name,
                note=_('Margin %(margin).2f%% · %(verdict)s. Record why this is acceptable.',
                       margin=self.esg_boq_margin_on_client_rate,
                       verdict=self.esg_margin_policy_verdict),
                user_id=self.user_id.id or self.env.uid)
        # The button's own label, not the amount: that read "Rate frozen at
        # Freeze rate AED 4,215.00".
        currency = self.esg_boq_currency_id or self.company_id.currency_id
        self.message_post(body=_(
            'Rate frozen at %(rate)s, margin %(margin).2f%% · %(verdict)s.',
            rate='%s %s' % (currency.symbol or currency.name or '',
                            '{:,.2f}'.format(self.esg_boq_client_rate)),
            margin=self.esg_boq_margin_on_client_rate,
            verdict=self.esg_margin_policy_verdict))
        return False

    def action_esg_open_rate_approval(self):
        """Open the wizard that records why an out-of-band rate is acceptable."""
        self.ensure_one()
        if self.esg_rate_approval_state != 'pending':
            raise UserError(_('This rate is not waiting for approval.'))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Approve the Deal Rate'),
            'res_model': 'esg.lead.margin.approval',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_lead_id': self.id},
        }

    def action_esg_reopen_rate(self):
        """Put the costing back into draft so it can be reworked."""
        self.ensure_one()
        self.write({
            'esg_rate_fixed': False, 'esg_rate_fixed_on': False,
            'esg_rate_fixed_by': False, 'esg_rate_approval_state': 'none',
            'esg_rate_approval_reason': False,
        })
        self.message_post(body=_('Rate unfrozen for revision.'))
        return False

    @api.depends('esg_service_type_id.margin_min_percent',
                 'esg_service_type_id.margin_max_percent')
    def _compute_esg_margin_policy_band(self):
        for lead in self:
            service_type = lead.esg_service_type_id
            low = service_type.margin_min_percent if service_type else 0.0
            high = service_type.margin_max_percent if service_type else 0.0
            if low and high:
                lead.esg_margin_policy_band = '%g%% – %g%%' % (low, high)
            elif low:
                lead.esg_margin_policy_band = _('minimum %g%%') % low
            elif high:
                lead.esg_margin_policy_band = _('maximum %g%%') % high
            else:
                lead.esg_margin_policy_band = _('not set on the Service Type')

    esg_vendor_rfq_ids = fields.One2many('esg.crm.vendor.rfq', 'lead_id', string='Vendor Quotes', copy=False)
    # Superseded, deliberately kept. Picking a product on a Service Required
    # line already builds its BOQ through _esg_sync_boq_line, so these are
    # unused - but the stored arch of the BOQ view still names them until it is
    # re-read, and view validation runs while other data files load. Deleting
    # them fails the upgrade before the new arch is ever reached. Safe to drop
    # one version after a build has run with no stored view referencing them.
    # Superseded, deliberately kept -- the same reason as the two below, and
    # this is what has been failing every upgrade since the pricing rework.
    # The rate no longer has to be "carried" to the lines: the lines are what
    # the rate is built from. But the view arch saved in the database still
    # names this field and still calls the button underneath it, and Odoo
    # validates stored views against the models while the module upgrades. A
    # name it cannot resolve fails the upgrade, which rolls back -- so the new
    # arch that would stop referencing them is never reached, and the module
    # stays on the version before. Safe to drop one version after a build has
    # run with no stored view naming them.
    esg_boq_rate_matches_lines = fields.Boolean(
        string='Lines Carry This Rate', compute='_compute_esg_boq_rate_matches_lines',
        help='No longer used. The client rate is built from what the lines sell '
             'for, so there is nothing to carry to them.')

    def _compute_esg_boq_rate_matches_lines(self):
        # True keeps the old arch's "lines are out of step" warning hidden on
        # the way through, rather than showing a warning about a step that no
        # longer exists.
        for lead in self:
            lead.esg_boq_rate_matches_lines = True

    def action_esg_apply_markup_to_lines(self):
        """No longer used; kept because the saved arch still has the button."""
        return False

    esg_boq_add_product_id = fields.Many2one(
        'product.product', string='Service to add', copy=False)
    esg_boq_add_quantity = fields.Float(string='Qty', default=1.0, copy=False)

    @api.constrains('esg_boq_selected_service_line_id')
    def _check_esg_boq_selected_service(self):
        for lead in self:
            line = lead.esg_boq_selected_service_line_id
            if line and (line.lead_id != lead or line.product_id not in lead.esg_boq_available_product_ids):
                raise ValidationError(_('Choose a BOQ service that is present on this opportunity\'s Service Required lines.'))

    @api.constrains('esg_present_service_lines_as_bundle', 'esg_bundle_product_id')
    def _check_esg_bundle_presentation(self):
        for lead in self:
            if not lead.esg_present_service_lines_as_bundle:
                continue
            product = lead.esg_bundle_product_id
            if not product:
                raise ValidationError(_('Choose the customer-facing bundle product when bundle presentation is enabled.'))
            if product.type != 'service' or not product.sale_ok or product.product_tmpl_id.esg_product_kind != 'bundle':
                raise ValidationError(_('The bundle product must be a saleable service with a configured BOQ.'))

    def action_esg_new_vendor_rfq(self):
        """"New request" on the Vendor Quotes tab itself - matches the artifact's own
        entry point there (pick ANY catalog component + qty, then "Request quote (email
        vendors)"), independent of whether that component is already on this
        opportunity's BOQ. The BOQ's own "Request Vendor Quote" button on a cost
        component line (esg.boq.component_line.action_request_vendor_quote) is the
        other entry point, scoped to a component already in the BOQ."""
        self.ensure_one()
        self.check_access('write')
        return {
            'type': 'ir.actions.act_window', 'name': _('Request Vendor Quote'),
            'res_model': 'esg.crm.vendor.rfq', 'view_mode': 'form',
            'views': [(self.env.ref('custom_crm_sales.esg_crm_vendor_rfq_form').id, 'form')],
            'target': 'new', 'context': {'default_lead_id': self.id},
        }

    @api.depends(lambda model: ['dyn_approval_state'] if 'dyn_approval_state' in model._fields else [])
    def _compute_esg_assignment_approved(self):
        for lead in self:
            lead.esg_assignment_approved = (
                'dyn_approval_state' in lead._fields and lead.dyn_approval_state == 'approved'
            )

    @api.depends(
        'company_id.currency_id', 'esg_boq_line_ids.cost_total', 'esg_boq_line_ids.price_total',
        'esg_boq_line_ids.esg_margin',
    )
    def _compute_esg_boq_totals(self):
        for lead in self:
            lead.esg_boq_currency_id = lead.company_id.currency_id or self.env.company.currency_id
            lead.esg_boq_total_cost = sum(lead.esg_boq_line_ids.mapped('cost_total'))
            # Scope lines, plus any BOQ line not behind one. The BOQ gives each
            # line its product rate; the margin typed on the line sits on top of
            # it, so summing the BOQ alone left every uplift out of the deal.
            loose = lead.esg_boq_line_ids.filtered(lambda line: not line.esg_requirement_id)
            lead.esg_boq_total_price = (
                sum(lead.esg_service_requirement_ids.mapped('esg_price_total'))
                + sum(loose.mapped('price_total')))
            lead.esg_total_margin = sum(lead.esg_boq_line_ids.mapped('esg_margin'))
            lead.esg_boq_total_margin_percent = (
                lead.esg_total_margin / lead.esg_boq_total_price * 100.0
                if lead.esg_boq_total_price else 0.0
            )

    @api.depends('esg_service_requirement_ids.product_id', 'manpower_requirement_ids.product_id')
    def _compute_esg_boq_available_product_ids(self):
        for lead in self:
            lead.esg_boq_available_product_ids = (
                lead.esg_service_requirement_ids.product_id | lead.manpower_requirement_ids.product_id
            )

    @api.onchange('esg_boq_component_line_ids')
    def _onchange_esg_boq_components(self):
        """Reflect unsaved inline component edits immediately in service pricing."""
        for lead in self:
            selected = lead.esg_boq_selected_service_line_id
            if selected:
                components = lead.esg_boq_component_line_ids.filtered(lambda row: row.boq_line_id == selected)
                selected.unit_cost = sum(components.mapped('cost_subtotal'))
                selected.unit_price = sum(components.mapped('price_subtotal'))

    @api.depends('esg_boq_line_ids.below_margin_min')
    def _compute_esg_below_margin_min(self):
        for lead in self:
            lead.esg_below_margin_min = any(lead.esg_boq_line_ids.mapped('below_margin_min'))

    @api.depends(
        'esg_boq_selected_service_line_id',
        'esg_boq_selected_service_line_id.unit_cost',
        'esg_boq_selected_service_line_id.unit_price',
        'esg_boq_selected_service_line_id.markup_percent',
        'esg_boq_selected_service_line_id.margin_percent',
        'esg_boq_selected_service_line_id.component_cost_total',
        'esg_boq_selected_service_line_id.component_price_total',
    )
    def _compute_esg_selected_boq_controls(self):
        for lead in self:
            line = lead.esg_boq_selected_service_line_id
            lead.esg_selected_boq_unit_cost = line.unit_cost if line else 0.0
            lead.esg_selected_boq_unit_price = line.unit_price if line else 0.0
            lead.esg_selected_boq_markup_percent = line.markup_percent if line else 0.0
            lead.esg_selected_boq_margin_percent = line.margin_percent if line else 0.0
            lead.esg_selected_boq_component_cost = line.component_cost_total if line else 0.0
            lead.esg_selected_boq_component_price = line.component_price_total if line else 0.0

    def _inverse_esg_selected_boq_unit_cost(self):
        for lead in self:
            if lead.esg_boq_selected_service_line_id:
                lead.esg_boq_selected_service_line_id.unit_cost = lead.esg_selected_boq_unit_cost

    def _inverse_esg_selected_boq_unit_price(self):
        for lead in self:
            if lead.esg_boq_selected_service_line_id:
                lead.esg_boq_selected_service_line_id.unit_price = lead.esg_selected_boq_unit_price

    def _inverse_esg_selected_boq_markup_percent(self):
        for lead in self:
            if lead.esg_boq_selected_service_line_id:
                line = lead.esg_boq_selected_service_line_id
                line.markup_percent = lead.esg_selected_boq_markup_percent
                line.component_line_ids.write({'markup_percent': lead.esg_selected_boq_markup_percent})

    def _inverse_esg_selected_boq_margin_percent(self):
        for lead in self:
            if lead.esg_boq_selected_service_line_id:
                lead.esg_boq_selected_service_line_id.margin_percent = lead.esg_selected_boq_margin_percent

    def _esg_get_selected_boq_line(self):
        self.ensure_one()
        self.check_access('write')
        line = self.esg_boq_selected_service_line_id
        if not line or line.lead_id != self:
            raise ValidationError(_('Choose a service row in the BOQ summary first.'))
        return line

    def action_esg_boq_add_service(self):
        """Superseded; kept for the same reason as the fields above."""
        self.ensure_one()
        raise UserError(_(
            'Add the service as a line under Service Required. Its BOQ is '
            'built from the product automatically.'))

    def action_esg_apply_selected_boq_markup(self):
        self._esg_get_selected_boq_line().action_apply_markup_to_components()
        return True

    def action_esg_apply_selected_boq_components_to_rate(self):
        self._esg_get_selected_boq_line().action_apply_components_to_rate()
        return True

    def action_esg_reset_selected_boq(self):
        self._esg_get_selected_boq_line().action_load_bom_from_product()
        return True

    def action_esg_clear_selected_boq(self):
        self._esg_get_selected_boq_line().action_clear_components()
        return True

    def action_esg_save_selected_boq_as_product_rate(self):
        self._esg_get_selected_boq_line().action_save_as_product_rate()
        return True

    def action_esg_apply_selected_boq_rate_to_requirement(self):
        self._esg_get_selected_boq_line().action_apply_rate_to_requirement()
        return True

    def _esg_boq_ensure_line_for_product(self, product, quantity=1.0, product_uom_id=False):
        """Auto-add `product` to this opportunity's BOQ, with its Service BOM pre-loaded,
        the first time it's picked on any requirement line (manpower or service). Never
        creates a second BOQ line for the same product, and never touches one that already
        exists, so edits made directly on the BOQ are never overwritten by this sync."""
        self.ensure_one()
        if not product:
            return self.env['esg.boq.line']
        Boq = self.env['esg.boq.line']
        existing = Boq.search([('lead_id', '=', self.id), ('product_id', '=', product.id)], limit=1)
        requirement_quantity = self._esg_boq_required_quantity(product)
        quantity = requirement_quantity or quantity or 1.0
        requirement_uom = product_uom_id or product.uom_id
        if existing:
            # esg_quantity_manual stops a background recalculation overwriting a
            # quantity someone set on the BOQ line itself. An edit to the scope
            # item's own quantity is not that: it is the user saying what the
            # quantity is, so it wins and hands control back to the requirement.
            asked = self.env.context.get('esg_requirement_quantity_edited')
            if requirement_quantity and (asked or not existing.esg_quantity_manual):
                existing.with_context(esg_boq_sync=True).write({
                    'quantity': requirement_quantity,
                    'product_uom_id': requirement_uom.id,
                    'esg_quantity_manual': False,
                })
            self._esg_link_boq_rate_to_requirements(existing)
            self._esg_select_boq_line_if_empty(existing)
            return existing
        company = self.company_id or self.env.company
        pricing = product.product_tmpl_id._esg_boq_pricing_defaults(company)
        values = {
            'lead_id': self.id,
            'product_id': product.id,
            'description': product.description_sale or product.display_name,
            'quantity': quantity or 1.0,
            'product_uom_id': requirement_uom.id,
            'unit_cost': pricing['unit_cost'],
            'unit_price': pricing['unit_price'],
        }
        # Carry the charge rule and both minimums across from the service master.
        # Without this a 25 CBM storage minimum had to be re-entered on every
        # deal, and was therefore usually missing from the quotation.
        values.update(product.product_tmpl_id._esg_charge_defaults())
        boq_line = Boq.with_context(esg_boq_sync=True).create(values)
        if product.product_tmpl_id.esg_bom_line_ids:
            boq_line.action_load_bom_from_product()
        self._esg_link_boq_rate_to_requirements(boq_line)
        self._esg_select_boq_line_if_empty(boq_line)
        return boq_line

    def _esg_link_boq_rate_to_requirements(self, line):
        self.ensure_one()
        values = {'esg_boq_line_id': line.id, 'esg_use_boq_rate': True}
        self.manpower_requirement_ids.filtered(lambda row: row.product_id == line.product_id).write(values)
        self.esg_service_requirement_ids.filtered(lambda row: row.product_id == line.product_id).write(values)

    def _esg_select_boq_line_if_empty(self, line):
        self.ensure_one()
        if line and not self.esg_boq_selected_service_line_id:
            self.esg_boq_selected_service_line_id = line

    def _esg_boq_required_quantity(self, product):
        """Return the quoteable quantity represented by this product's requirements.

        Manpower quantity is billed monthly: headcount × working days and, for
        hourly billing, minimum billable hours. Other service requirement
        quantities are already entered as total billable units.
        """
        self.ensure_one()
        manpower = self.manpower_requirement_ids.filtered(lambda row: row.product_id == product)
        services = self.esg_service_requirement_ids.filtered(lambda row: row.product_id == product)
        manpower_qty = sum(
            row.quantity
            * (self.working_days_per_month if row.billing_basis in ('hour', 'day') else 1.0)
            * (row.minimum_billable_hours if row.billing_basis == 'hour' else 1.0)
            for row in manpower
        )
        service_qty = sum(services.mapped('quantity'))
        return manpower_qty + service_qty

    def _esg_boq_remove_line_if_unused(self, product):
        """Remove the auto-synced BOQ line for `product` once nothing on this opportunity's
        Service or Manpower Requirement lines references it anymore."""
        self.ensure_one()
        if not product:
            return
        still_needed = self.esg_service_requirement_ids.filtered(lambda r: r.product_id == product) \
            or self.manpower_requirement_ids.filtered(lambda r: r.product_id == product)
        if not still_needed:
            self.esg_boq_line_ids.filtered(lambda line: line.product_id == product).unlink()
        else:
            quantity = self._esg_boq_required_quantity(product)
            self.esg_boq_line_ids.filtered(
                lambda line: line.product_id == product and not line.esg_quantity_manual
            ).with_context(esg_boq_sync=True).write({'quantity': quantity})

    expected_start_date = fields.Date(
        string="Expected Start Date",
        tracking=True,
        help="Expected date on which the requested services should start.",
    )
    duration = fields.Float(
        string="Duration",
        default=0.0,
        digits=(12, 2),
        tracking=True,
        help="Length of the requested service (with the matching unit).",
    )
    duration_unit = fields.Selection(
        [
            ('days', 'Days'),
            ('weeks', 'Weeks'),
            ('months', 'Months'),
            ('years', 'Years'),
        ],
        string="Duration Unit",
        default='months',
        tracking=True,
    )
    service_product_ids = fields.Many2many(
        comodel_name='product.template',
        relation='crm_lead_service_product_rel',
        column1='crm_lead_id',
        column2='product_tmpl_id',
        string="Service Required",
        domain=[('type', '=', 'service'), ('sale_ok', '=', True)],
        help="Services required for this lead (only sellable services).",
    )
    manpower_requirement_ids = fields.One2many(
        comodel_name='crm.manpower.requirement',
        inverse_name='lead_id',
        string="Manpower Requirements",
        copy=True,
    )
    site_location = fields.Char(
        string="Site / Location",
        tracking=True,
        help="Site or location where the services will be delivered.",
    )
    working_hours_shift = fields.Char(
        string="Working Hours / Shift",
        help="Expected working hours or shift pattern, e.g. 8hrs / Day Shift.",
    )
    accommodation_responsibility = fields.Selection(
        RESPONSIBILITY_SELECTION,
        string="Accommodation Responsibility",
        default='company',
        tracking=True,
    )

    transport_responsibility = fields.Selection(
        RESPONSIBILITY_SELECTION,
        string="Transport Responsibility",
        default='company',
        tracking=True,
    )

    food_responsibility = fields.Selection(
        RESPONSIBILITY_SELECTION,
        string="Food Responsibility",
        default='company',
        tracking=True,
    )
    pass_requirements = fields.Char(
        string="Pass Requirements",
        help="Passes required for the manpower, e.g. Site Access Pass, Airport "
             "Pass, Free Zone Pass, Security Pass, Client ID, or 'Not Required'.",
    )
    other_requirements = fields.Char(
        string="Other Requirements",
        help="Any other requirements related to this lead.",
    )

    # Company / Trade Licence information (shown just before Website on the CRM form)
    tax_id_trn = fields.Char(
        string="Tax ID (TRN)",
    )
    licensing_authority = fields.Selection(
        selection=[
            ('dubai_ded', 'Dubai DED'),
            ('abu_dhabi_ded', 'Abu Dhabi DED'),
            ('sharjah_sedd', 'Sharjah SEDD'),
            ('rak_ded', 'RAK DED'),
            ('rakez', 'RAKEZ'),
            ('jafza', 'JAFZA'),
            ('dmcc', 'DMCC'),
            ('ajman_ded', 'Ajman DED'),
            ('other_foreign', 'Other/Foreign'),
        ],
        string="Licensing Authority",
    )
    trade_licence_no = fields.Char(
        string="Trade Licence No.",
    )

    # Location / commercial information (two-column group after Sales Team / Tags)
    emirate = fields.Selection(
        selection=[
            ('abu_dhabi', 'Abu Dhabi'),
            ('dubai', 'Dubai'),
            ('sharjah', 'Sharjah'),
            ('ajman', 'Ajman'),
            ('umm_al_quwain', 'Umm Al Quwain'),
            ('ras_al_khaimah', 'Ras Al Khaimah'),
            ('fujairah', 'Fujairah'),
        ],
        string="Emirate",
    )
    capacity_available = fields.Boolean(
        string="Capacity Available",
    )
    decision_maker = fields.Char(
        string="Decision Maker",
    )

    # Boolean mirror of the optional dynamic_approval_workflow state: True while
    # the lead is approved. Kept as our own computed field so the views never
    # reference dyn_approval_state directly and this module stays loadable with
    # or without dynamic_approval_workflow (see tests/test_change_request_flow.py).
    esg_user_id_approval_locked = fields.Boolean(
        compute='_compute_esg_user_id_approval_locked',
    )

    @api.depends(lambda model: ['dyn_approval_state'] if 'dyn_approval_state' in model._fields else [])
    def _compute_esg_user_id_approval_locked(self):
        for lead in self:
            lead.esg_user_id_approval_locked = (
                'dyn_approval_state' in lead._fields and lead.dyn_approval_state == 'approved')

    @api.constrains('duration')
    def _check_duration_non_negative(self):
        for lead in self:
            if lead.duration < 0:
                raise ValidationError(
                    _("The Duration must be a non-negative number of units.")
                )


    service_type = fields.Selection(
        [('manpower', 'Manpower Services'), ('hr_outsourcing', 'HR Outsourcing'), ('payroll', 'Payroll Management'), ('recruitment', 'Recruitment'), ('interim', 'Interim Management'), ('other', 'Other Services')],
        string='Legacy Service Type', default='manpower',
    )
    contract_period = fields.Selection(
        [('short_term', 'Short-term'), ('long_term', 'Long-term'), ('other', 'Other')],
        string='Contract Period', tracking=True,
    )
    enquiry_reference = fields.Char(
        string='Enquiry Reference', tracking=True,
        help='Email alias, website form or external reference. Source and medium use standard Odoo tracking fields.',
    )
    duration_extendable = fields.Boolean(string='Extendable Contract', tracking=True)
    working_days_per_month = fields.Float(string='Working Days / Month', default=26, tracking=True)
    working_days_confirmed = fields.Boolean(string='Working Days Confirmed', tracking=True)
    ramadan_worked_hours = fields.Float(string='Ramadan Worked Hours / Day', tracking=True)
    ramadan_billed_hours = fields.Float(string='Ramadan Billed Hours / Day', tracking=True)
    documents_certifications = fields.Text(string='Documents / Certifications', tracking=True)
    total_personnel = fields.Integer(string='Total Personnel', compute='_compute_total_personnel')
    assigned_by_id = fields.Many2one('res.users', string='Assigned By', readonly=True, copy=False, tracking=True)
    assigned_on = fields.Datetime(string='Assigned On', readonly=True, copy=False)
    assignment_status = fields.Selection(
        [('unassigned', 'Unassigned'), ('assigned', 'Assigned')],
        string='Assignment Status', compute='_compute_assignment_status',
    )

    @api.depends('manpower_requirement_ids.quantity')
    def _compute_total_personnel(self):
        for lead in self:
            lead.total_personnel = sum(lead.manpower_requirement_ids.mapped('quantity'))

    @api.depends('user_id')
    def _compute_assignment_status(self):
        for lead in self:
            lead.assignment_status = 'assigned' if lead.user_id else 'unassigned'

    @api.constrains('working_days_per_month', 'ramadan_worked_hours', 'ramadan_billed_hours')
    def _check_service_schedule(self):
        for lead in self:
            if not 0 <= lead.working_days_per_month <= 31:
                raise ValidationError(_('Working days per month must be between 0 and 31.'))
            if not all(0 <= hours <= 24 for hours in (lead.ramadan_worked_hours, lead.ramadan_billed_hours)):
                raise ValidationError(_('Ramadan hours per day must be between 0 and 24.'))

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for lead in records.filtered('user_id'):
            super(CrmLead, lead).write({'assigned_by_id': self.env.uid, 'assigned_on': fields.Datetime.now()})
        records._esg_notify_assignment()
        return records

    def write(self, vals):
        changed = self.filtered(lambda lead: lead.user_id.id != vals.get('user_id')) if 'user_id' in vals else self.browse()
        result = super().write(vals)
        for lead in changed:
            super(CrmLead, lead).write({
                'assigned_by_id': self.env.uid if lead.user_id else False,
                'assigned_on': fields.Datetime.now() if lead.user_id else False,
            })
        changed._esg_notify_assignment()
        return result

    def _esg_notify_assignment(self):
        activity_type = self.env.ref('custom_crm_sales.activity_lead_assignment')
        for lead in self:
            # Assignment was authorized by create/write; the old owner may lose read access now.
            lead = lead.sudo()
            tasks = self.env['mail.activity'].sudo().search([
                ('res_model', '=', 'crm.lead'), ('res_id', '=', lead.id),
                ('activity_type_id', '=', activity_type.id)])
            # Only this dedicated assignment task is replaced; other activities stay intact.
            tasks.action_archive()
            user = lead.user_id
            if not user or not user.active or user.share:
                continue
            lead.with_context(mail_activity_quick_update=True).activity_schedule(
                'custom_crm_sales.activity_lead_assignment', user_id=user.id,
                date_deadline=fields.Date.context_today(lead.with_context(tz=user.tz or lead.env.context.get('tz'))),
                summary=_('Review assigned lead / opportunity'),
                note=_('Review this newly assigned CRM record and plan the next action.'))
            message = lead.with_context(mail_notify_author=True).message_post(
                body=_('CRM record assigned to %s. A review activity is due today.', user.name),
                subtype_xmlid='mail.mt_note', notify_skip_followers=True)
            lead.sudo()._notify_thread_by_inbox(message, [{
                'id': user.partner_id.id, 'uid': user.id, 'notif': 'inbox'}])

    def _esg_supplies_manpower(self):
        """Whether this deal supplies people, as opposed to a service delivered
        with ES Global's own crews. Manpower deals are scoped through
        manpower_requirement_ids; every other service line uses
        esg_service_requirement_ids and _check_requirement refuses manpower
        rows there, so the presence of those rows is the module's own split."""
        self.ensure_one()
        return bool(self.manpower_requirement_ids) or self.esg_service_line_code == 'manpower'

    def _prepare_opportunity_quotation_context(self):
        context = super()._prepare_opportunity_quotation_context()
        self.ensure_one()
        # The BOQ snapshot travels in this context with its own rates already
        # on it. Creating its components must not reprice the lines from the
        # product BOM: a line the estimator priced at 120 was arriving on the
        # quotation at the BOM's 270.
        context['esg_boq_skip_rate_sync'] = True
        fields_to_copy = (
            'service_type', 'contract_period', 'expected_start_date', 'duration', 'duration_unit',
            'duration_extendable', 'site_location',
            'documents_certifications', 'pass_requirements', 'other_requirements', 'enquiry_reference',
        )
        # Terms of a manpower-supply contract: how many days a month are billed,
        # the Ramadan split, and who houses, feeds and moves the people. They
        # carry over only on a deal that actually supplies people, which in this
        # module means one with manpower requirement rows -- every other service
        # line scopes itself through esg_service_requirement_ids instead. Copied
        # unconditionally they put "26 working days / month" and a food
        # responsibility on a cargo-handling quotation, where the figures mean
        # nothing and still print.
        if self._esg_supplies_manpower():
            fields_to_copy += (
                'working_hours_shift', 'working_days_per_month', 'working_days_confirmed',
                'ramadan_worked_hours', 'ramadan_billed_hours',
                'accommodation_responsibility', 'transport_responsibility',
                'food_responsibility',
            )
        for name in fields_to_copy:
            context['default_esg_' + name] = self[name]
        context.update({
            'default_esg_service_product_ids': [Command.set(self.service_product_ids.ids)],
            'default_esg_assignment_status': self.assignment_status,
            'default_esg_contact_name': self.contact_name,
            'default_esg_email_from': self.email_from,
            'default_esg_phone': self.phone,
            'default_esg_crm_notes': self.description,
            'default_esg_assigned_by_id': self.assigned_by_id.id,
            'default_esg_assigned_on': self.assigned_on,
            'default_esg_expected_revenue': self.expected_revenue,
            'default_esg_crm_currency_id': self.company_currency.id,
            'default_esg_manpower_requirement_ids': [Command.create({
                'sequence': req.sequence, 'manpower_category': req.manpower_category,
                'product_id': req.product_id.id, 'description': req.description,
                'product_category_name': req.product_category_id.display_name,
                'quantity': req.quantity, 'product_uom_id': req.product_uom_id.id,
                'hours_per_day': req.hours_per_day,
                'minimum_billable_hours': req.minimum_billable_hours,
                'billing_basis': req.billing_basis,
                'qualification': req.qualification, 'experience_years': req.experience_years,
                'certifications': req.certifications, 'remarks': req.remarks,
            }) for req in self.manpower_requirement_ids],
        })
        if self.manpower_requirement_ids:
            context['default_order_line'] = [
                Command.create(requirement._prepare_quotation_line_values())
                for requirement in self.manpower_requirement_ids
            ]
        context.update({
            'default_esg_present_service_lines_as_bundle': self.esg_present_service_lines_as_bundle,
            'default_esg_bundle_product_id': self.esg_bundle_product_id.id,
            'default_esg_bundle_description': self.esg_bundle_description,
        })
        if self.esg_boq_line_ids:
            context['default_esg_boq_line_ids'] = [
                Command.create({
                    'sequence': line.sequence, 'product_id': line.product_id.id,
                    'description': line.description, 'quantity': line.quantity,
                    'product_uom_id': line.product_uom_id.id, 'unit_cost': line.unit_cost,
                    'unit_price': line.unit_price, 'is_bundle': line.is_bundle,
                    'esg_charge_rule': line.esg_charge_rule,
                    'esg_minimum_charge': line.esg_minimum_charge,
                    'esg_minimum_quantity': line.esg_minimum_quantity,
                    'esg_source_currency_id': line.esg_source_currency_id.id,
                    'esg_source_unit_cost': line.esg_source_unit_cost,
                    'esg_source_rate_date': line.esg_source_rate_date,
                    'markup_percent': line.markup_percent,
                    'component_line_ids': [
                        Command.create({
                            'sequence': c.sequence, 'component_id': c.component_id.id,
                            'product_uom_id': c.product_uom_id.id,
                            'description': c.description, 'source_type': c.source_type,
                            'vendor_id': c.vendor_id.id, 'cost_basis': c.cost_basis,
                            'valid_until': c.valid_until, 'quantity': c.quantity,
                            'unit_cost': c.unit_cost, 'markup_percent': c.markup_percent,
                            'unit_price': c.unit_price, 'rfq_requested': c.rfq_requested,
                        })
                        for c in line.component_line_ids
                    ],
                })
                for line in self.esg_boq_line_ids
            ]
        return context






