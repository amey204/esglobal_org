# -*- coding: utf-8 -*-
"""Recompute Gate 1 Stage now that it follows the CONFIRMED decision.

esg_gate1_stage is stored. Its column already exists, so Odoo will not
recompute it on upgrade, and every lead whose reviewer had merely selected
Approve without confirming it would keep sitting in the Approved column -- the
exact wrong reading this version fixes.
"""


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        SELECT id FROM crm_lead
         WHERE esg_gate1_decided_on IS NULL
           AND esg_gate1_stage IN ('approved', 'rejected')
    """)
    ids = [row[0] for row in cr.fetchall()]
    if not ids:
        return
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})
    leads = env['crm.lead'].browse(ids).exists()
    if leads:
        env.add_to_compute(leads._fields['esg_gate1_stage'], leads)
        env.flush_all()
