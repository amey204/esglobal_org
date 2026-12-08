# -*- coding: utf-8 -*-
"""Turn the Gate 1 decision requirement off on companies that already exist.

The field shipped with default=True. A column default only applies to rows
created afterwards, so every company already in the database kept True when the
default was corrected to False - and the requirement went on refusing every
conversion that carried no decision, which is what failed the builds.

Gate 1 is opt-in: each company switches it on when its unit head is ready to
work that way. This only clears the value that the first release set by
accident; a company that has deliberately switched it on since keeps it,
because this runs once, on the upgrade to this version.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        SELECT 1 FROM information_schema.columns
         WHERE table_name = 'res_company'
           AND column_name = 'esg_gate1_decision_required'
    """)
    if not cr.fetchone():
        return
    cr.execute("""
        UPDATE res_company
           SET esg_gate1_decision_required = FALSE
         WHERE esg_gate1_decision_required IS TRUE
    """)
    _logger.info(
        "Gate 1 decision requirement switched off on %s existing compan%s; it is "
        "opt-in per company.", cr.rowcount, 'y' if cr.rowcount == 1 else 'ies')
