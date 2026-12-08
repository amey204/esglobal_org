# -*- coding: utf-8 -*-
"""Recompute the client rate after the formula behind it changed.

``esg_client_rate`` and ``esg_client_margin_percent`` are STORED computed
fields. The previous version changed what they compute from - the sell side
now starts at what the BOQ lines sell for, so that per-line markup actually
reaches the rate, instead of applying the service markup to total cost.

Odoo has no way to know a stored field is stale because its *formula* changed;
it only recomputes when a declared dependency moves. So without this, every
existing service kept the number the old formula produced. On staging that
showed as a service whose lines sell for 150 displaying a Client Rate of 0 -
the page's headline figure, wrong, with no way for the user to tell.

The rate is also carried onto the Sales Price wherever the service is set to
follow its BOQ, because that is the contract those services were configured
under, and a Sales Price that disagrees with the BOQ is the one that wins on
a quotation.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    products = env['product.template'].search([('esg_bom_line_ids', '!=', False)])
    if not products:
        return

    before = {p.id: (p.esg_client_rate, p.list_price) for p in products}
    products.invalidate_recordset(['esg_client_rate', 'esg_client_margin_percent'])
    products._compute_esg_client_rate()
    products.flush_recordset(['esg_client_rate', 'esg_client_margin_percent'])

    # esg_skip_boq_state: this is the upgrade re-deriving a number, not a user
    # re-costing the BOQ, so it must not drag every service into Revise on its
    # own. Where the rate really did move, that is said below instead.
    products.with_context(esg_skip_boq_state=True)._esg_sync_sales_price()

    moved = env['product.template']
    for product in products:
        old_rate, old_price = before[product.id]
        if product.esg_client_rate != old_rate or product.list_price != old_price:
            moved |= product
            product.message_post(body=(
                'The client rate was recalculated in this upgrade, because per-line '
                'markup now feeds the rate instead of a markup on total cost. '
                'Rate %s -> %s, Sales Price %s -> %s. Worth a look before the next '
                'quotation goes out on it.' % (
                    old_rate, product.esg_client_rate, old_price, product.list_price)))

    _logger.info(
        'ESG BOQ: recomputed the client rate on %s services; %s changed value.',
        len(products), len(moved))
