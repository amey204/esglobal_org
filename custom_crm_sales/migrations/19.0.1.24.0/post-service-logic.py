# -*- coding: utf-8 -*-
"""Carry the existing services into the new BOQ rules without breaking them.

Two defaults in this version would otherwise rewrite live data by omission,
which is the same trap as the KYC gate: a Python ``default=`` never touches a
row that already exists, so the existing rows keep a value that now means
something different.

1. ``esg_boq_state`` defaults to 'draft', and a draft service cannot be added
   to an opportunity. Every service already costed and in use would stop being
   sellable the moment this module upgraded - the sales team would arrive to a
   catalogue that refuses itself. Services that already have a BOQ were in use,
   so they are fixed, not drafted.

2. ``esg_source_type`` defaults to 'internal', while the old behaviour inferred
   third-party from whether the component product happened to have any vendor
   pricelist entry. Leaving the default would move every bought-in component
   into Own resource and silently flip the cost split on every existing
   service, so the old inference is run once to seed the new field.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return

    # 1. Seed the source from the pricelist inference the computed field used,
    #    then attach the vendor that inference was reading.
    cr.execute("""
        UPDATE esg_service_bom_line line
           SET esg_source_type = 'vendor'
         WHERE line.esg_source_type IS DISTINCT FROM 'vendor'
           AND EXISTS (
               SELECT 1
                 FROM product_supplierinfo si
                 JOIN product_product p ON p.id = line.component_id
                WHERE si.product_tmpl_id = p.product_tmpl_id
                   OR si.product_id = p.id)
    """)
    sourced = cr.rowcount

    # The vendor is required for a third-party line, so fill it from the same
    # pricelist entry - lowest sequence, which is what Odoo itself treats as
    # the preferred vendor. Its end date comes across too: rate validity used
    # to be read from the supplierinfo and is now read from the line's own
    # esg_valid_until, so leaving that null would report every grandfathered
    # service as "Rates Confirmed", expired vendor prices included.
    cr.execute("""
        UPDATE esg_service_bom_line line
           SET esg_vendor_id = sub.partner_id,
               esg_valid_until = sub.date_end
          FROM (
            SELECT DISTINCT ON (l.id) l.id AS line_id, si.partner_id, si.date_end
              FROM esg_service_bom_line l
              JOIN product_product p ON p.id = l.component_id
              JOIN product_supplierinfo si
                ON si.product_id = p.id OR si.product_tmpl_id = p.product_tmpl_id
             WHERE l.esg_source_type = 'vendor'
             ORDER BY l.id, si.sequence NULLS LAST, si.id
          ) AS sub
         WHERE line.id = sub.line_id
           AND line.esg_vendor_id IS NULL
    """)
    vendored = cr.rowcount

    # Anything still marked third party with no vendor to point at would fail
    # its own constraint, so it goes back to internal rather than blocking the
    # user's next save on a record they never touched.
    cr.execute("""
        UPDATE esg_service_bom_line
           SET esg_source_type = 'internal'
         WHERE esg_source_type = 'vendor' AND esg_vendor_id IS NULL
    """)
    orphaned = cr.rowcount

    cr.execute("""
        UPDATE esg_service_bom_line
           SET is_vendor_sourced = (esg_source_type = 'vendor')
    """)

    # 2. A service that already carries a BOQ was already being sold from it.
    cr.execute("""
        UPDATE product_template t
           SET esg_boq_state = 'fixed',
               esg_boq_fixed_on = now() AT TIME ZONE 'UTC'
         WHERE (t.esg_boq_state IS NULL OR t.esg_boq_state = 'draft')
           AND EXISTS (SELECT 1 FROM esg_service_bom_line l
                        WHERE l.product_tmpl_id = t.id)
    """)
    fixed = cr.rowcount

    # A service with no BOQ at all is priced by its own Sales Price and the
    # sellable check ignores it, so it can stay draft.
    cr.execute("UPDATE product_template SET esg_boq_state = 'draft' WHERE esg_boq_state IS NULL")

    _logger.info(
        'ESG service logic: %s components marked third party (%s matched to a vendor, '
        '%s reverted for want of one), %s existing BOQs grandfathered as fixed.',
        sourced, vendored, orphaned, fixed)
