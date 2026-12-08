# -*- coding: utf-8 -*-
"""What kind of cost this is, and therefore how much ceremony it deserves.

Every third-party line used to be treated alike, which forces a bad choice:
either nag people about a visa fee that has exactly one supplier and no
negotiation, or stay quiet about spot freight that genuinely moves between
quoting and invoicing.

ES Global's costs fall into four kinds that behave differently:

* a REGULATED fee (visa, labour card, Emirates ID, medical) has one source and
  no comparison - what matters is how old the published tariff is, because a
  fee change silently re-prices every open quotation;
* a CONTRACTED rate was compared at tender, not per deal, so it fills from the
  rate card and the contract beats a cheaper spot price;
* a MARKET rate must be compared or re-quoted, and a stale one is worse than
  none because it reads as settled;
* an INTERCOMPANY cost is neither ours nor a third party's, and its margin
  must not survive consolidation - which matters in a five-company group.

The nature sits on the component, because it is a property of the thing being
bought rather than of any one deal.
"""
from odoo import _, api, fields, models

ESG_COST_NATURE = [
    ('internal', 'Own resource'),
    ('contracted', 'Contracted'),
    ('regulated', 'Regulated fee'),
    ('market', 'Market / spot'),
    ('intercompany', 'Intercompany'),
]

# A published tariff older than this is worth re-checking before it is quoted.
ESG_TARIFF_STALE_DAYS = 90


class ProductSupplierinfoContract(models.Model):
    _inherit = 'product.supplierinfo'

    esg_is_contracted = fields.Boolean(
        string='Under Contract',
        help='This rate is held under an agreement with this vendor, so it was '
             'compared at tender rather than per deal. A contracted rate is '
             'preferred in the comparison even where a spot price is lower - '
             'breaking an agreement to save a little on one job is not a '
             'decision to take silently.')
    esg_contract_ref = fields.Char(
        string='Agreement Reference',
        help='The rate card or agreement this price belongs to, shown on the '
             'BOQ line so the price can be traced back to it.')


class ProductTemplateKind(models.Model):
    """Single product, or a bundle priced from its own BOQ.

    "BOQ" is our word, not the salesperson's. What they need to know at a
    glance is whether this item is one thing with a price, or a package whose
    price is built from parts - because the second kind has a rate that can be
    out of date, a margin to defend, and a status that decides whether it may
    be sold at all. Saying that in the product's own vocabulary, in the list
    and the kanban where products are actually chosen, beats a badge that only
    makes sense to whoever configured it.
    """
    _inherit = 'product.template'

    esg_product_kind = fields.Selection(
        [('single', 'Single product'),
         ('bundle', 'Bundle')],
        string='Product Kind', compute='_compute_esg_product_kind', store=True,
        help='Bundle: priced from its own Bill of Quantities, on the BOQ & '
             'Margin tab. Single product: priced directly.')

    @api.depends('esg_bom_line_ids')
    def _compute_esg_product_kind(self):
        for product in self:
            product.esg_product_kind = 'bundle' if product.esg_bom_line_ids else 'single'


class ProductTemplateCostNature(models.Model):
    _inherit = 'product.template'

    esg_cost_nature = fields.Selection(
        ESG_COST_NATURE, string='Cost Nature', default='internal', required=True,
        help='How this cost behaves, which decides whether a vendor price is '
             'filled automatically, whether comparison is offered at all, and '
             'what is watched afterwards.')
    esg_tariff_checked_on = fields.Date(
        string='Tariff Checked On',
        help='When the published fee was last verified against the authority. '
             'Only meaningful for a regulated fee.')
    esg_tariff_age_days = fields.Integer(
        string='Tariff Age (days)', compute='_compute_esg_tariff_age')
    esg_tariff_stale = fields.Boolean(
        string='Tariff Stale', compute='_compute_esg_tariff_age',
        help='The published fee has not been checked in %s days.' % ESG_TARIFF_STALE_DAYS)
    esg_recheck_before_order = fields.Boolean(
        string='Re-check Cost Before Order', default=True,
        help='Flag this cost at order confirmation if the rate moved since the '
             'quotation was issued. Prices valid when you quote are often stale '
             'six weeks later, and the margin goes quietly.')

    @api.depends('esg_tariff_checked_on', 'esg_cost_nature')
    def _compute_esg_tariff_age(self):
        today = fields.Date.context_today(self)
        for product in self:
            if product.esg_cost_nature != 'regulated' or not product.esg_tariff_checked_on:
                product.esg_tariff_age_days = 0
                product.esg_tariff_stale = False
                continue
            age = (today - product.esg_tariff_checked_on).days
            product.esg_tariff_age_days = age
            product.esg_tariff_stale = age > ESG_TARIFF_STALE_DAYS

    @api.onchange('esg_cost_nature')
    def _onchange_esg_cost_nature(self):
        for product in self:
            if product.esg_cost_nature != 'regulated':
                product.esg_tariff_checked_on = False

    def _esg_offers_comparison(self):
        """Whether comparing vendors means anything for this cost.

        A regulated fee has one source; an intercompany transfer is priced by
        the group. Offering a comparison there is a click that can only ever
        confirm what was never in doubt.
        """
        self.ensure_one()
        return self.esg_cost_nature in ('contracted', 'market')

    def _esg_autofills_price(self):
        """Whether a price may be filled in without the user asking.

        A market rate is deliberately excluded: filling a spot price silently
        makes a stale number look settled, which is the failure this is meant
        to prevent.
        """
        self.ensure_one()
        return self.esg_cost_nature in ('contracted', 'regulated', 'intercompany')
