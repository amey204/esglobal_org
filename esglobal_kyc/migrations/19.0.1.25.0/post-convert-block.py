# -*- coding: utf-8 -*-
"""Switch 'Block Convert to Opportunity' off on companies that already exist.

The field shipped default=True, and a column default only reaches rows created
afterwards. Leaving it True would hold every conversion until KYC is approved -
the opposite of the agreed behaviour, where a lead converts once its customer
is identified and carries the Unverified flag instead.

The setting itself is kept, because it is the switch between the two: a company
turns it on when it wants conversion held until KYC clears.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        SELECT 1 FROM information_schema.columns
         WHERE table_name = 'res_company'
           AND column_name = 'esg_kyc_block_conversion'
    """)
    if not cr.fetchone():
        return
    cr.execute("""
        UPDATE res_company
           SET esg_kyc_block_conversion = FALSE
         WHERE esg_kyc_block_conversion IS TRUE
    """)
    _logger.info(
        "Convert-to-opportunity block switched off on %s compan%s; leads now "
        "convert once the customer is identified and carry the Unverified flag.",
        cr.rowcount, 'y' if cr.rowcount == 1 else 'ies')
