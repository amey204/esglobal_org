# -*- coding: utf-8 -*-
"""Whether a service's BOQ may be sold, and who said so.

Two things in the flow had no implementation at all.

First, a service's BOQ had no state. Someone half-way through building one -
two components entered, no vendor rate yet, overhead still at zero - had a
service with a list price that any salesperson could put on a quotation. The
flow is explicit that a BOQ is built, then fixed, and that a draft service
cannot be added to an opportunity.

Second, the below-margin case stopped at a red banner. The flow says such a
price is approved by the commercial team with a reason recorded, which is the
difference between a policy and a suggestion: the banner told you that you were
under the band and then let you sell anyway, leaving nothing behind to say who
decided that or why.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError



class ProductTemplateBoqGovernance(models.Model):
    _inherit = 'product.template'

    esg_boq_state = fields.Selection(
        [('draft', 'Draft'), ('fixed', 'Fixed'), ('revise', 'Revise')],
        string='BOQ Status', default='draft', required=True, tracking=True, copy=False,
        help='Draft: still being built, and not sellable. Fixed: costed, within '
             'policy or approved, and usable on an opportunity. Revise: sent '
             'back because a cost or rate no longer holds.')
    esg_boq_fixed_on = fields.Datetime(string='Fixed On', readonly=True, copy=False)
    esg_boq_fixed_rate = fields.Monetary(
        string='Rate When Fixed', currency_field='currency_id', readonly=True, copy=False,
        help='The client rate at the moment the BOQ was fixed. A later edit is '
             'only a re-costing if it moves the rate away from this.')
    esg_boq_fixed_by = fields.Many2one('res.users', string='Fixed By', readonly=True, copy=False)
    esg_boq_revise_reason = fields.Text(string='Revision Reason', readonly=True, copy=False)

    # -- Below-margin approval ---------------------------------------------
    esg_margin_approved = fields.Boolean(
        string='Below-Margin Price Approved', readonly=True, copy=False, tracking=True)
    esg_margin_approved_by = fields.Many2one(
        'res.users', string='Approved By', readonly=True, copy=False)
    esg_margin_approved_on = fields.Datetime(
        string='Approved On', readonly=True, copy=False)
    esg_margin_approval_reason = fields.Text(
        string='Approval Reason', readonly=True, copy=False,
        help='Why the commercial team accepted a price below the margin band. '
             'Recorded because an exception without a reason is just a policy '
             'nobody enforces.')
    esg_margin_approval_margin = fields.Float(
        string='Margin % at Approval', readonly=True, copy=False, digits=(16, 2),
        help='The margin that was actually approved. If the BOQ is re-costed '
             'below this, the approval no longer covers it.')
    esg_margin_needs_approval = fields.Boolean(
        string='Needs Margin Approval', compute='_compute_esg_margin_needs_approval')

    @api.depends('esg_margin_policy_ok', 'esg_margin_approved',
                 'esg_client_margin_percent', 'esg_margin_approval_margin')
    def _compute_esg_margin_needs_approval(self):
        for product in self:
            if product.esg_margin_policy_ok:
                product.esg_margin_needs_approval = False
            elif not product.esg_margin_approved:
                product.esg_margin_needs_approval = True
            else:
                # An approval covers the margin it was given for. Re-costing the
                # BOQ lower is a new decision, not one already taken.
                product.esg_margin_needs_approval = (
                    product.esg_client_margin_percent
                    < product.esg_margin_approval_margin - 0.01)

    # -- Buttons ------------------------------------------------------------
    def action_esg_fix_boq(self):
        for product in self:
            product.check_access('write')
            if not product.esg_bom_line_ids:
                raise UserError(_(
                    '"%s" has no BOQ lines, so there is nothing to fix. Add the '
                    'cost components first.', product.display_name))
            missing = product.esg_bom_line_ids.filtered(lambda l: not l.unit_cost)
            if missing:
                raise UserError(_(
                    'These components still have no cost, so the rate is not '
                    'real yet: %s', ', '.join(missing.mapped('component_id.display_name'))))
            if product.esg_margin_needs_approval:
                raise UserError(_(
                    '"%(name)s" prices at %(got).2f%% against a minimum of '
                    '%(min).2f%%. The commercial team has to approve the price '
                    'and record why before it can be fixed.',
                    name=product.display_name,
                    got=product.esg_client_margin_percent,
                    min=product.esg_margin_policy_min))
            expired = product.esg_bom_line_ids.filtered('esg_rate_expired')
            if expired:
                # A warning, not a block: a dynamic rate is expected to move,
                # and the buyer may well be fixing the BOQ in order to go and
                # refresh it. But it is logged, so nobody can say later that
                # the quotation was built on a live rate.
                product.message_post(body=_(
                    'BOQ fixed while these rates were unconfirmed: %s',
                    ', '.join(expired.mapped('component_id.display_name'))))
            product.write({
                'esg_boq_state': 'fixed',
                'esg_boq_fixed_on': fields.Datetime.now(),
                'esg_boq_fixed_by': self.env.user.id,
                'esg_boq_fixed_rate': product.esg_client_rate,
                'esg_boq_revise_reason': False,
            })

    def action_esg_revise_boq(self):
        """Send a fixed BOQ back for revision."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Revise BOQ'),
            'res_model': 'esg.boq.revise',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_product_tmpl_id': self.id},
        }

    def action_esg_request_margin_approval(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Approve Below-Margin Price'),
            'res_model': 'esg.boq.margin.approval',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_product_tmpl_id': self.id},
        }

    def _esg_mark_recosted(self, reason=None):
        """A fixed BOQ that gets re-costed goes back to Revise.

        Otherwise "Fixed" says nothing: a service could be approved on Monday,
        re-costed on Tuesday and still carry Monday's approval into Wednesday's
        quotation. This lives in its own method because re-costing happens from
        two directions - the product's own pricing fields, and its BOQ lines -
        and the line path does not pass through this model's write() at all.
        """
        if self.env.context.get('esg_skip_boq_state'):
            return
        stale = self.filtered(lambda p: p.esg_boq_state == 'fixed')
        if not stale:
            return
        # Only a change that MOVES THE RATE is a re-costing. Treating every
        # touch as one made the state useless in practice: fixing a BOQ and
        # then correcting a vendor, a markup that nets out, or re-picking the
        # same price knocked it straight back to Revise, so nobody could get a
        # service to stay fixed while they were still working on it.
        moved = stale.browse()
        for product in stale:
            rounding = (product.currency_id or self.env.company.currency_id)
            if rounding.compare_amounts(
                    product.esg_client_rate, product.esg_boq_fixed_rate) != 0:
                moved |= product
        stale = moved
        if not stale:
            return
        if not reason:
            reason = _('The BOQ was re-costed after it was fixed.')
        for product in stale:
            product.message_post(body=_(
                'Client rate moved from %(was)s to %(now)s since this BOQ was fixed.',
                was=product.esg_boq_fixed_rate, now=product.esg_client_rate))
        stale.with_context(esg_skip_boq_state=True).write({
            'esg_boq_state': 'revise',
            'esg_boq_revise_reason': reason,
        })
        for product in stale:
            product.message_post(body=_('BOQ moved back to Revise: %s', reason))

    def write(self, vals):
        recosting = {'esg_bom_line_ids', 'esg_overhead_percent', 'esg_pricing_method',
                     'esg_markup_percent', 'esg_target_rate'}
        res = super().write(vals)
        if recosting & set(vals):
            self._esg_mark_recosted()
        return res

    def _esg_assert_sellable(self):
        """Refuse a service whose BOQ is not fixed.

        Called wherever a service enters a deal, rather than trusted to the UI:
        the flow's rule is that a draft service cannot be added to an
        opportunity, and a domain on one view does not make that true.
        """
        not_ready = self.filtered(
            lambda p: p.type == 'service' and p.esg_bom_line_ids and p.esg_boq_state != 'fixed')
        if not_ready:
            raise ValidationError(_(
                'These services do not have a fixed BOQ yet, so they cannot be '
                'added to an opportunity: %s\n\nOpen the service, finish its BOQ '
                'on the BOQ & Margin tab, and press Fix BOQ.',
                '\n'.join('- %s (%s)' % (p.display_name, dict(
                    self._fields['esg_boq_state'].selection).get(p.esg_boq_state))
                    for p in not_ready)))
