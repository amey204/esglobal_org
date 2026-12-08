# -*- coding: utf-8 -*-
"""How a service item is charged, and the floors that apply to it.

ES Global's charge master prices 58 lines on fourteen different bases - per BL,
per container, per CBM, per CBM/day, per case, per pallet, per piece, per
shipment, per order, per product, per barcode, per hour, per trip, per truck -
and the manpower, camp and FM masters add their own (per head, per visa, per
bed-night, per asset/year).

Those drivers belong in Odoo's own Unit of Measure master, not in a Selection
hard-coded here: the client adds "per teu" or "per reefer point" themselves
without waiting for a developer, and the unit then flows into the quotation and
the invoice the way every other Odoo unit does. Odoo 19 helps here - the UoM
rework replaced rigid categories with a tree, so a driver like "per BL" can be
a root unit that converts into nothing, instead of needing an invented ratio to
some reference unit. ``data/esg_charge_uom.xml`` seeds the master from the
client's charge master; ``uom_id`` on the product carries it.

What has no home in Odoo is the two kinds of floor the master applies - a value
floor (handling in/out, AED 250 minimum) and a quantity floor (cool storage,
25 CBM minimum; overtime, 2 hour minimum). Both live here.
"""
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class ProductTemplateChargeBasis(models.Model):
    _inherit = 'product.template'

    esg_charge_rule = fields.Selection(
        [('standard', 'Rate x quantity'),
         ('minimum_charge', 'Rate x quantity, with a minimum'),
         ('pass_through', 'Pass-through at actual (no markup)')],
        string='Charge Rule', default='standard', required=True,
        help='The default rule for this item. A deal can still override it on '
             'its own BOQ line.')
    esg_minimum_charge = fields.Monetary(
        string='Minimum Charge', currency_field='currency_id',
        help='Value floor: the customer is billed at least this much however '
             'small the quantity (handling in/out, AED 250 minimum).')
    esg_minimum_quantity = fields.Float(
        string='Minimum Quantity', digits='Product Unit of Measure',
        help='Quantity floor: the customer is billed for at least this many '
             'units however few are used (cool storage, 25 CBM minimum; '
             'overtime, 2 hour minimum). Unlike a minimum charge, this one '
             'scales with the rate.')
    esg_charge_basis_hint = fields.Char(
        string='Charge Basis', compute='_compute_esg_charge_basis_hint',
        help='The charge basis in words, as it reads on a quotation.')

    @api.depends('uom_id', 'esg_charge_rule', 'esg_minimum_charge',
                 'esg_minimum_quantity', 'currency_id')
    def _compute_esg_charge_basis_hint(self):
        for product in self:
            unit = product.uom_id.name or _('unit')
            text = _('per %s', unit)
            if product.esg_charge_rule == 'pass_through':
                text = _('at actual, per %s', unit)
            floors = []
            if product.esg_minimum_quantity:
                floors.append(_('min %(qty)s %(unit)s',
                                qty=product.esg_minimum_quantity, unit=unit))
            if product.esg_minimum_charge:
                floors.append(_('min %(cur)s %(amount)s',
                                cur=product.currency_id.name or '',
                                amount=product.esg_minimum_charge))
            product.esg_charge_basis_hint = (
                '%s (%s)' % (text, ', '.join(floors)) if floors else text)

    @api.constrains('esg_minimum_charge', 'esg_minimum_quantity')
    def _check_esg_minimums(self):
        for product in self:
            if product.esg_minimum_charge < 0 or product.esg_minimum_quantity < 0:
                raise ValidationError(
                    _('A minimum charge or quantity cannot be negative.'))

    @api.onchange('esg_charge_rule')
    def _onchange_esg_charge_rule(self):
        """Only the minimum-charge rule reads the floors, so only it may hold them.

        Leaving a floor behind under another rule is worse than not having
        one: the view hides it, the BOQ still copies it onto every new line,
        and a 25 CBM minimum that nobody can see is a 25 CBM minimum nobody
        will notice has stopped billing.
        """
        for product in self:
            if product.esg_charge_rule != 'minimum_charge':
                product.esg_minimum_charge = 0.0
                product.esg_minimum_quantity = 0.0

    @api.constrains('esg_charge_rule', 'esg_minimum_charge', 'esg_minimum_quantity')
    def _check_esg_floor_belongs_to_rule(self):
        """Enforced as well as offered, because imports and the API skip onchanges."""
        for product in self:
            if product.esg_charge_rule != 'minimum_charge' and (
                    product.esg_minimum_charge or product.esg_minimum_quantity):
                raise ValidationError(_(
                    'A minimum charge or minimum quantity only applies under the '
                    '"Rate x quantity, with a minimum" rule. Either set that rule '
                    'on "%s", or clear the minimums.', product.display_name))

    def _esg_charge_defaults(self):
        """What a BOQ line should start from when this service is added.

        One place, so the opportunity BOQ, the quotation BOQ and anything added
        later all seed a line the same way. Before this, the charge rule lived
        only on the line and had to be re-entered for every deal - which is how
        a 25 CBM storage minimum silently became no minimum at all.
        """
        self.ensure_one()
        return {
            'esg_charge_rule': self.esg_charge_rule or 'standard',
            'esg_minimum_charge': self.esg_minimum_charge,
            'esg_minimum_quantity': self.esg_minimum_quantity,
        }
