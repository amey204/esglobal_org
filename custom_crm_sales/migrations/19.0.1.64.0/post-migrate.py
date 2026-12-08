# -*- coding: utf-8 -*-
"""Backfill the deal markup from what the service lines already carry.

esg_markup_percent arrived in 19.0.1.62.0 as a plain field and became a
stored computed one in .63.0. Odoo only computes a stored field for every
row when its column is new, so deals created in between kept a zero and the
panel contradicted its own lines.
"""


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        SELECT DISTINCT lead_id FROM esg_boq_line WHERE lead_id IS NOT NULL
    """)
    ids = [row[0] for row in cr.fetchall()]
    if not ids:
        return
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})
    leads = env['crm.lead'].browse(ids).exists()
    if leads:
        env.add_to_compute(leads._fields['esg_markup_percent'], leads)
        env.flush_all()
