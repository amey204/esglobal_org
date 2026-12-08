# -*- coding: utf-8 -*-
"""Grandfather the customers that already existed when the KYC gate went live.

The gate is enabled on four of the five companies while almost no customer has
a KYC request, so without this every quotation confirmation would be refused on
day one. Rather than invent approved KYC requests - which would put 2,000
approvals with no evidence behind them into the audit trail - each existing
customer is marked exempt. The exemption is visible on the customer, filterable,
and removed per customer as real KYC is collected.

Runs once. Customers created after this upgrade are never grandfathered, so the
gate applies in full to everyone new.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        SELECT 1 FROM information_schema.columns
         WHERE table_name = 'res_partner'
           AND column_name = 'esg_kyc_grandfathered'
    """)
    if not cr.fetchone():
        return
    # Only commercial customers, and only those with no KYC request of their
    # own: anything already in the KYC process is judged on that, not on this.
    cr.execute("""
        UPDATE res_partner p
           SET esg_kyc_grandfathered = TRUE,
               esg_kyc_grandfathered_on = CURRENT_DATE
         WHERE COALESCE(p.esg_kyc_grandfathered, FALSE) = FALSE
           AND p.parent_id IS NULL
           AND NOT EXISTS (
               SELECT 1 FROM esglobal_kyc_request r
                WHERE r.partner_id = p.id
           )
    """)
    _logger.info(
        "KYC go-live: %s existing customer(s) marked grandfathered. This is an "
        "exemption, not an approval; clear it per customer as KYC is collected.",
        cr.rowcount)
