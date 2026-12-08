# -*- coding: utf-8 -*-
"""Workforce mix: heads are now entered and the share follows.

Keep every existing line's head count, taken from its share of the deal's
headcount before the share becomes computed from heads.
"""


def migrate(cr, version):
    if not version:
        return
    cr.execute("ALTER TABLE esg_catering_mix ADD COLUMN IF NOT EXISTS heads integer")
    cr.execute("""
        UPDATE esg_catering_mix m
           SET heads = ROUND(COALESCE(l.esg_cat_headcount, 0) * COALESCE(m.share, 0) / 100.0)
          FROM crm_lead l
         WHERE m.lead_id = l.id AND m.heads IS NULL
    """)
    cr.execute("""
        UPDATE esg_catering_mix m
           SET heads = ROUND(COALESCE(o.esg_cat_headcount, 0) * COALESCE(m.share, 0) / 100.0)
          FROM sale_order o
         WHERE m.order_id = o.id AND m.heads IS NULL
    """)
