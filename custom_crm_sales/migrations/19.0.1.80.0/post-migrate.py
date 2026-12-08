# -*- coding: utf-8 -*-
"""Backfill the BOQ -> service requirement link.

The service requirement path wrote only the forward link, so esg_boq_line_ids
was empty on every non-manpower scope item and its Cost, Price and Margin
columns read zero no matter how the BOQ was priced. The forward link records
which line belongs to which row, so the reverse can be rebuilt from it.

Only unclaimed lines are filled: the BOQ holds one line per product, so where
two scope items share a product the first claimant keeps the attribution,
which is what the fixed code does too.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        UPDATE esg_boq_line AS line
           SET esg_requirement_id = claim.requirement_id
          FROM (
                SELECT esg_boq_line_id AS line_id, MIN(id) AS requirement_id
                  FROM esg_crm_service_requirement
                 WHERE esg_boq_line_id IS NOT NULL
                 GROUP BY esg_boq_line_id
               ) AS claim
         WHERE line.id = claim.line_id
           AND line.esg_requirement_id IS NULL
     RETURNING line.id
    """)
    linked = cr.fetchall()
    if not linked:
        return
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})
    requirements = env['esg.crm.service.requirement'].browse(
        [row[0] for row in cr.execute(
            "SELECT DISTINCT esg_requirement_id FROM esg_boq_line WHERE esg_requirement_id IS NOT NULL"
        ) or []]) if False else env['esg.crm.service.requirement'].search([])
    if requirements:
        for name in ('esg_cost_total', 'esg_price_total', 'esg_margin_total', 'esg_margin_percent'):
            env.add_to_compute(requirements._fields[name], requirements)
        env.flush_all()
    _logger.info('Linked %s BOQ lines back to their service requirement.', len(linked))
