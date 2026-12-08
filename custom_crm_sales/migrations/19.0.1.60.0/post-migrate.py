# -*- coding: utf-8 -*-
"""Carry the reconciled bundle rates through to the stored totals.

19.0.1.59.0 recomputed unit_cost and unit_price on bundle lines but flushed
only those two fields, so cost_total, price_total and the opportunity
totals that hang off them kept the figures from before. flush_all processes
the cascade as well.
"""


def migrate(cr, version):
    if not version:
        return
    cr.execute('SELECT id FROM esg_boq_line')
    ids = [row[0] for row in cr.fetchall()]
    if not ids:
        return
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})
    lines = env['esg.boq.line'].browse(ids).exists()
    for name in ('unit_cost', 'unit_price'):
        env.add_to_compute(lines._fields[name], lines)
    env.flush_all()
    lines.modified(['unit_cost', 'unit_price'])
    env.flush_all()
