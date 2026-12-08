"""Pricing the whole deal from what the whole deal costs.

Per-line margins answer "what is this piece worth". They do not answer "does
this deal clear its cost", which is the question asked in the room when a
number has to be given to a client. This adds the deal-level view: total cost
including every line's build-up cost, the price that cost plus a markup would
command, and one action that moves the lines there.
"""

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class CrmLeadBuildup(models.Model):
    _inherit = 'crm.lead'

    esg_buildup_markup_percent = fields.Float(
        string='Markup on Total Cost %', digits=(16, 2), tracking=True,
        help='The markup the whole deal should carry over its total cost, '
             'build-up costs included. Applying it prices every costed scope '
             'line to the same margin.')
    esg_buildup_cost_total = fields.Monetary(
        string='Total Cost', currency_field='company_currency',
        compute='_compute_esg_buildup')
    esg_buildup_price_total = fields.Monetary(
        string='Total Price Now', currency_field='company_currency',
        compute='_compute_esg_buildup')
    esg_buildup_target_price = fields.Monetary(
        string='Price at This Markup', currency_field='company_currency',
        compute='_compute_esg_buildup',
        help='What the deal would sell for at the markup above. Applying it '
             'moves the lines to this total.')
    esg_buildup_margin_percent = fields.Float(
        string='Margin on Total Price %', digits=(16, 2),
        compute='_compute_esg_buildup',
        help='The margin the deal is earning as it stands. Markup is measured '
             'on cost and margin on price, so 25% markup is 20% margin.')

    @api.depends('esg_service_requirement_ids.esg_cost_total',
                 'esg_service_requirement_ids.esg_price_total',
                 'esg_buildup_markup_percent')
    def _compute_esg_buildup(self):
        for lead in self:
            requirements = lead.esg_service_requirement_ids
            cost = sum(requirements.mapped('esg_cost_total'))
            price = sum(requirements.mapped('esg_price_total'))
            lead.esg_buildup_cost_total = cost
            lead.esg_buildup_price_total = price
            lead.esg_buildup_target_price = cost * (
                1.0 + lead.esg_buildup_markup_percent / 100.0)
            lead.esg_buildup_margin_percent = (
                (price - cost) / price * 100.0 if price else 0.0)

    def action_esg_apply_buildup_markup(self):
        """Price every costed scope line at the deal's markup.

        A markup on cost and a margin on price are the same statement said two
        ways -- a markup of k prices at cost x (1 + k), which is a margin of
        k / (1 + k) -- so this sets each line to that margin and lets the line
        logic do the arithmetic. One rule, applied in one place, instead of a
        second pricing path that can drift away from the first.
        """
        for lead in self:
            markup = lead.esg_buildup_markup_percent
            if markup < 0:
                raise UserError(_(
                    'A negative markup would price the work below what it costs. '
                    'Enter nothing to leave the lines alone.'))
            costed = lead.esg_service_requirement_ids.filtered('esg_cost_total')
            if not costed:
                raise UserError(_(
                    'No scope line has a cost yet, so there is nothing to mark up. '
                    'Cost the lines, or add a build-up cost to them, first.'))
            ratio = markup / 100.0
            margin_percent = 100.0 * ratio / (1.0 + ratio)
            for requirement in costed:
                requirement.esg_margin_percent = margin_percent
        return True
