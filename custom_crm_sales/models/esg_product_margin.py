# -*- coding: utf-8 -*-
"""Margin policy belongs to the product.

The Service Type used to carry one minimum / target / maximum margin for every
product under it, and the product showed that band read-only. In shipping that
cannot work: a PDA mixes an agency fee that is nearly all margin with port
dues, pilotage and towage that are passed through at cost. One band for both
either flags every PDA or lets a cheap fee through.

So each product now owns its band, and a product whose Charge Rule is
"Pass-through at actual" is never held to one. The Service Type keeps the
workflow (checks, advance, renewal, end document); the product keeps
everything commercial. BOQ lines on the opportunity and the quotation are
judged against their own product, and the opportunity is in breach only when
one of its lines is.
"""
from odoo import _, api, fields, models


def _band(template, service_types=None):
    """(min, target, max) for a product template; pass-through has none.

    The product's own band governs. A product with no band of its own falls
    back to the default its Service Type gives new products (the most
    conservative one when it sits under several).
    """
    if not template or template.esg_charge_rule == 'pass_through':
        return 0.0, 0.0, 0.0
    own = (template.esg_margin_min_percent, template.esg_margin_target_percent, template.esg_margin_max_percent)
    if any(own):
        return own
    types = service_types if service_types is not None else template.esg_service_type_ids
    mins = [t.margin_min_percent for t in types if t.margin_min_percent]
    targets = [t.margin_target_percent for t in types if t.margin_target_percent]
    maxes = [t.margin_max_percent for t in types if t.margin_max_percent]
    return (min(mins) if mins else 0.0, min(targets) if targets else 0.0, max(maxes) if maxes else 0.0)


def _band_type(service_type):
    return (service_type.margin_min_percent, service_type.margin_target_percent,
            service_type.margin_max_percent) if service_type else (0.0, 0.0, 0.0)


class ProductTemplateMargin(models.Model):
    _inherit = 'product.template'

    esg_margin_min_percent = fields.Float(
        'Minimum Margin %', digits=(16, 2), tracking=True,
        help='Below this the line needs commercial team approval. 0 means no minimum. '
             'Ignored when the Charge Rule is Pass-through.')
    esg_margin_target_percent = fields.Float('Target Margin %', digits=(16, 2), tracking=True)
    esg_margin_max_percent = fields.Float(
        'Maximum Margin %', digits=(16, 2), tracking=True,
        help='Above this the line is flagged as over-priced. 0 means no maximum.')

    @api.depends('esg_client_margin_percent', 'esg_bom_line_ids.esg_rate_expired',
                 'esg_margin_min_percent', 'esg_margin_target_percent', 'esg_margin_max_percent',
                 'esg_charge_rule', 'esg_service_type_ids.margin_min_percent')
    def _compute_esg_policy(self):
        for product in self:
            low = _band(product)[0]
            product.esg_margin_policy_min = low
            product.esg_margin_policy_ok = not low or product.esg_client_margin_percent >= low
            product.esg_rate_validity_ok = not any(product.esg_bom_line_ids.mapped('esg_rate_expired'))


class EsgBoqLineMargin(models.Model):
    _inherit = 'esg.boq.line'

    margin_min_percent = fields.Float(related=False, compute='_compute_esg_line_band', readonly=True)
    margin_target_percent = fields.Float(related=False, compute='_compute_esg_line_band', readonly=True)
    margin_max_percent = fields.Float(related=False, compute='_compute_esg_line_band', readonly=True)

    @api.depends('product_id', 'esg_charge_rule',
                 'product_id.product_tmpl_id.esg_margin_min_percent',
                 'product_id.product_tmpl_id.esg_margin_target_percent',
                 'product_id.product_tmpl_id.esg_margin_max_percent',
                 'product_id.product_tmpl_id.esg_charge_rule',
                 'service_type_id.margin_min_percent', 'service_type_id.margin_target_percent',
                 'service_type_id.margin_max_percent')
    def _compute_esg_line_band(self):
        for line in self:
            template = line.product_id.product_tmpl_id
            low, target, high = _band(template, line.service_type_id or None) if template \
                else _band_type(line.service_type_id)
            if line.esg_charge_rule == 'pass_through':
                low = target = high = 0.0
            line.margin_min_percent, line.margin_target_percent, line.margin_max_percent = low, target, high


class EsgQuotationBoqLineMargin(models.Model):
    _inherit = 'esg.quotation.boq.line'

    margin_min_percent = fields.Float(related=False, compute='_compute_esg_line_band', readonly=True)

    @api.depends('product_id', 'esg_charge_rule',
                 'product_id.product_tmpl_id.esg_margin_min_percent',
                 'product_id.product_tmpl_id.esg_charge_rule', 'service_type_id.margin_min_percent')
    def _compute_esg_line_band(self):
        for line in self:
            template = line.product_id.product_tmpl_id
            low = (_band(template, line.service_type_id or None) if template else _band_type(line.service_type_id))[0]
            line.margin_min_percent = 0.0 if line.esg_charge_rule == 'pass_through' else low


class CrmLeadProductMargin(models.Model):
    _inherit = 'crm.lead'

    esg_policy_target_percent = fields.Float(
        string='Policy Target Margin %', related=False, compute='_compute_esg_policy_target', readonly=True)

    @api.depends('esg_boq_line_ids.margin_target_percent')
    def _compute_esg_policy_target(self):
        for lead in self:
            targets = [t for t in lead.esg_boq_line_ids.mapped('margin_target_percent') if t]
            lead.esg_policy_target_percent = max(targets) if targets else 0.0

    @api.depends('esg_boq_line_ids.margin_min_percent', 'esg_boq_line_ids.margin_max_percent',
                 'esg_boq_line_ids.esg_charge_rule')
    def _compute_esg_margin_policy_band(self):
        for lead in self:
            lines = lead.esg_boq_line_ids
            if not lines:
                lead.esg_margin_policy_band = _('set per product')
                continue
            passed = len(lines.filtered(lambda l: l.esg_charge_rule == 'pass_through'
                                        or l.product_id.product_tmpl_id.esg_charge_rule == 'pass_through'))
            lows = sorted({l for l in lines.mapped('margin_min_percent') if l})
            text = (_('per product, minimum %s') % ' / '.join('%g%%' % l for l in lows)) if lows \
                else _('no minimum on these products')
            if passed:
                text += _(' · %s pass-through at cost') % passed
            lead.esg_margin_policy_band = text

    @api.depends('esg_boq_margin_on_client_rate', 'esg_boq_client_rate', 'esg_margin_policy_band',
                 'esg_present_service_lines_as_bundle', 'esg_bundle_product_id',
                 'esg_boq_line_ids.esg_valid_until', 'esg_boq_line_ids.product_id',
                 'esg_boq_line_ids.below_margin_min', 'esg_boq_line_ids.margin_policy_state',
                 'esg_boq_component_line_ids.valid_until',
                 'esg_boq_component_line_ids.component_id',
                 'esg_boq_component_line_ids.source_type')
    def _compute_esg_boq_policy(self):
        super()._compute_esg_boq_policy()
        for lead in self:
            lines = lead.esg_boq_line_ids
            below = lines.filtered('below_margin_min')
            above = lines.filtered(lambda l: l.margin_policy_state == 'above')
            if below:
                lead.esg_margin_policy_verdict = _('Below product minimum: %s') % ', '.join(
                    below.mapped('product_id.name')[:3])
                breached = True
            elif above:
                lead.esg_margin_policy_verdict = _('Above product maximum: %s') % ', '.join(
                    above.mapped('product_id.name')[:3])
                breached = True
            elif lines.filtered(lambda l: l.margin_min_percent or l.margin_max_percent):
                lead.esg_margin_policy_verdict = _('Within product margins')
                breached = False
            else:
                lead.esg_margin_policy_verdict = _('No product minimum')
                breached = False
            lead.esg_margin_policy_breached = breached
            lead.esg_approval_requirement = _('Commercial team') if breached else _('Not required')
