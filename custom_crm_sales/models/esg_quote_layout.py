# -*- coding: utf-8 -*-
"""What the client sees on the quotation, and the freeze that protects it.

The quotation layout is settled on the opportunity and applied to the lines
the New Quotation window opens with, so the salesperson sees the package or
the bundle before saving rather than an itemised list that changes on save.

A frozen rate is the one the quotation is built from and, where the band
asks for it, the one that was approved. The freeze used to be a label: the
uplift, the markup and every BOQ figure behind it stayed editable, so the
rate on the quotation could drift from the one that was frozen. The fields
that make the rate are now refused while it is frozen.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools.float_utils import float_compare



def _frozen_error():
    return UserError(_(
        'The rate on this deal is frozen. Click Unfreeze for revision on the '
        'BOQ & Margin tab to change the costing, then freeze it again.'))


def _changes(records, vals, names):
    """The records whose value for one of `names` would actually change."""
    touched = [name for name in names if name in vals and name in records._fields]
    if not touched:
        return records.browse()

    def differs(record):
        for name in touched:
            field = records._fields[name]
            current, new = record[name], vals[name]
            if field.type == 'many2one':
                if current.id != (new or False) and (current.id or new):
                    return True
            elif field.type in ('float', 'monetary'):
                if float_compare(current or 0.0, new or 0.0, precision_digits=4):
                    return True
            elif (current or False) != (new or False):
                return True
        return False
    return records.filtered(differs)


class CrmLeadQuoteLayout(models.Model):
    _inherit = 'crm.lead'

    _ESG_FROZEN_FIELDS = (
        'esg_overhead_percent', 'esg_markup_percent', 'esg_pricing_method',
        'esg_target_client_rate', 'esg_uplift_allocation',
        'esg_present_service_lines_as_bundle', 'esg_bundle_product_id',
        'esg_bundle_description', 'esg_evt_layout', 'esg_evt_pricing',
    )

    def write(self, vals):
        if not self.env.context.get('esg_freeze_bypass') and vals.get('esg_rate_fixed') is not False:
            if _changes(self.filtered('esg_rate_fixed'), vals, self._ESG_FROZEN_FIELDS):
                raise _frozen_error()
        return super().write(vals)

    # -- Quotation layout ------------------------------------------------
    def _esg_quote_currency(self):
        pricelist = self.partner_id.property_product_pricelist
        return pricelist.currency_id if pricelist else self.company_id.currency_id

    def _esg_fold_quote_commands(self, commands):
        """Turn the scope lines into the package or bundle line, if asked for."""
        self.ensure_one()

        def is_scope(command):
            return (isinstance(command, (list, tuple)) and len(command) > 2
                    and command[0] == 0 and isinstance(command[2], dict)
                    and command[2].get('esg_service_requirement_id'))

        scope = [c for c in commands if is_scope(c)]
        priced = [c[2] for c in scope if not c[2].get('display_type')]
        if not priced:
            return commands, False
        event = self.esg_cat_mode == 'event'
        package = event and (self.esg_evt_layout == 'package'
                             or self.esg_present_service_lines_as_bundle)
        bundle = (not event and self.esg_present_service_lines_as_bundle
                  and self.esg_bundle_product_id)
        if not (package or bundle):
            return commands, False
        product = self.esg_bundle_product_id
        if package:
            product = self.env.ref('custom_crm_sales.product_esg_event_package',
                                   raise_if_not_found=False)
            if not product:
                return commands, False
        currency = self._esg_quote_currency()
        total = sum((v.get('price_unit') or 0.0) * (v.get('product_uom_qty') or 1.0)
                    for v in priced)
        if self.esg_boq_client_rate:
            total = self.company_id.currency_id._convert(
                self.esg_boq_client_rate, currency, self.company_id,
                fields.Date.context_today(self))
        guests = self.esg_evt_guests if (package and self.esg_evt_pricing == 'per_head') else 0
        qty = guests or 1
        price = currency.round(total / qty)
        Product = self.env['product.product']
        sources = Product.browse([v['product_id'] for v in priced if v.get('product_id')])
        taxes = sources[:1].taxes_id.filtered(
            lambda tax: tax.company_id in self.company_id.parent_ids)
        included = list(dict.fromkeys(
            (v.get('name') or '').split('\n')[0].strip() for v in priced if v.get('name')))
        if package:
            name = self.esg_bundle_description or _('All-inclusive event catering package')
            if guests:
                name = _('%(name)s for %(guests)s guests', name=name, guests=guests)
        else:
            name = self.esg_bundle_description or product.display_name
        if included:
            name += '\n' + _('Includes: %s', '; '.join(included))
        line = {
            'sequence': min(v.get('sequence') or 10 for v in priced),
            'product_id': product.id,
            'name': name,
            'product_uom_qty': qty,
            'price_unit': price,
            'technical_price_unit': price,
        }
        tax_field = 'tax_ids' if 'tax_ids' in self.env['sale.order.line']._fields else 'tax_id'
        if taxes:
            line[tax_field] = [fields.Command.set(taxes.ids)]
        rest = [c for c in commands if not is_scope(c)]
        return [fields.Command.create(line)] + rest, True

    def _prepare_opportunity_quotation_context(self):
        context = super()._prepare_opportunity_quotation_context()
        commands = context.get('default_order_line')
        if commands:
            folded, done = self._esg_fold_quote_commands(list(commands))
            if done:
                context['default_order_line'] = folded
                # Already one line: the create-time bundle step has nothing to fold.
                context['default_esg_present_service_lines_as_bundle'] = False
        return context


class ServiceRequirementFreeze(models.Model):
    _inherit = 'esg.crm.service.requirement'

    _ESG_FROZEN_FIELDS = ('product_id', 'quantity', 'product_uom_id',
                          'esg_margin_percent', 'esg_use_boq_rate')

    def _esg_frozen(self):
        return not self.env.context.get('esg_freeze_bypass') and any(
            self.mapped('lead_id.esg_rate_fixed'))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.context.get('esg_freeze_bypass'):
            lead_ids = [v.get('lead_id') for v in vals_list if v.get('lead_id')]
            if any(self.env['crm.lead'].browse(lead_ids).mapped('esg_rate_fixed')):
                raise _frozen_error()
        return super().create(vals_list)

    def write(self, vals):
        if self._esg_frozen() and _changes(
                self.filtered('lead_id.esg_rate_fixed'), vals, self._ESG_FROZEN_FIELDS):
            raise _frozen_error()
        return super().write(vals)

    def unlink(self):
        if self._esg_frozen():
            raise _frozen_error()
        return super().unlink()


class BoqLineFreeze(models.Model):
    _inherit = 'esg.boq.line'

    _ESG_FROZEN_FIELDS = ('product_id', 'quantity', 'unit_cost', 'unit_price',
                          'markup_percent', 'margin_percent', 'esg_source_type',
                          'esg_vendor_id', 'esg_minimum_charge', 'esg_minimum_quantity')

    def write(self, vals):
        if not self.env.context.get('esg_freeze_bypass') and _changes(
                self.filtered('lead_id.esg_rate_fixed'), vals, self._ESG_FROZEN_FIELDS):
            raise _frozen_error()
        return super().write(vals)


class BoqComponentFreeze(models.Model):
    _inherit = 'esg.boq.component.line'

    _ESG_FROZEN_FIELDS = ('component_id', 'quantity', 'unit_cost', 'unit_price',
                          'markup_percent', 'esg_margin_percent', 'source_type', 'vendor_id')

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.context.get('esg_freeze_bypass'):
            lead_ids = [v.get('lead_id') for v in vals_list if v.get('lead_id')]
            if any(self.env['crm.lead'].browse(lead_ids).mapped('esg_rate_fixed')):
                raise _frozen_error()
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.context.get('esg_freeze_bypass') and _changes(
                self.filtered('lead_id.esg_rate_fixed'), vals, self._ESG_FROZEN_FIELDS):
            raise _frozen_error()
        return super().write(vals)

    def unlink(self):
        if not self.env.context.get('esg_freeze_bypass') and any(
                self.mapped('lead_id.esg_rate_fixed')):
            raise _frozen_error()
        return super().unlink()
