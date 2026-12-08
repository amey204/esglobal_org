# -*- coding: utf-8 -*-
"""Infer a cost nature for components that already exist.

``esg_cost_nature`` defaults to 'internal', and a Python default never touches
a row that already exists - so without this every bought-in component would
claim to be own resource, which is the one value that suppresses vendor
sourcing entirely. The existing data already says which is which:

* a component with vendor pricing is bought in, so it is at least 'market';
* one supplied by a company in this database's own group is 'intercompany',
  because its margin must not survive consolidation.

Contracted rates are not guessed either: purchase_requisition is not
installed here, and no field in a price list can tell you whether a rate was
tendered. Somebody knows; they can mark it.

Regulated fees are deliberately NOT guessed. Nothing in the data distinguishes
a government tariff from an ordinary vendor price, and marking something
regulated suppresses comparison - a wrong guess there quietly removes a check
rather than adding noise, which is the worse direction to be wrong in.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return

    # Anything with vendor pricing is bought in.
    cr.execute("""
        UPDATE product_template t
           SET esg_cost_nature = 'market'
         WHERE (t.esg_cost_nature IS NULL OR t.esg_cost_nature = 'internal')
           AND EXISTS (SELECT 1 FROM product_supplierinfo si
                        WHERE si.product_tmpl_id = t.id)
    """)
    market = cr.rowcount

    # Supplied by one of our own companies.
    cr.execute("""
        UPDATE product_template t
           SET esg_cost_nature = 'intercompany'
         WHERE t.esg_cost_nature = 'market'
           AND EXISTS (SELECT 1 FROM product_supplierinfo si
                        JOIN res_company c ON c.partner_id = si.partner_id
                       WHERE si.product_tmpl_id = t.id)
    """)
    intercompany = cr.rowcount

    cr.execute("""
        UPDATE product_template SET esg_cost_nature = 'internal'
         WHERE esg_cost_nature IS NULL
    """)

    # Re-checking a cost before the order only means anything for a bought-in
    # one, so leave it off where there is no vendor to re-check with.
    cr.execute("""
        UPDATE product_template SET esg_recheck_before_order = FALSE
         WHERE esg_cost_nature = 'internal'
    """)

    _logger.info(
        'ESG cost nature: %s market, %s intercompany; the rest left as own '
        'resource. Contracted and regulated are NOT guessed - mark them by hand.',
        market, intercompany)
