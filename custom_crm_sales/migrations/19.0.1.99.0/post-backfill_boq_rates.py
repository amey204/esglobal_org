"""Give BOQ lines that were never priced the rate their product now carries.

unit_cost and unit_price are stored computes. 19.0.1.98.0 made them fall back to
the product instead of to zero, but a changed compute does not rewrite rows that
already exist: Odoo only recomputes when a dependency changes, and the products
had already been priced by the time the new dependency existed. So every line
raised before that upgrade kept its stored zero and went on rolling a zero up
into the opportunity.

Only lines still sitting at zero are touched. A rate typed on a line is an
override and is left exactly as it is, and a bundle costed from its components
is left to its own roll-up.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    lines = env['esg.boq.line'].with_context(active_test=False).search(
        ['|', ('unit_price', '=', 0.0), ('unit_cost', '=', 0.0)])
    if not lines:
        return
    priced = lines - lines._esg_rolls_up_from_components()

    repaired = 0
    for line in priced:
        product = line.product_id.product_tmpl_id
        if not product:
            continue
        vals = {}
        if not line.unit_price:
            rate = product.esg_client_rate or product.list_price
            if rate:
                vals['unit_price'] = rate
        if not line.unit_cost:
            cost = product.esg_total_cost_with_overhead or product.standard_price
            if cost:
                vals['unit_cost'] = cost
        if vals:
            line.write(vals)
            repaired += 1

    _logger.info('Backfilled %s of %s unpriced BOQ lines from their products.',
                 repaired, len(priced))
