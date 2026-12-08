# -*- coding: utf-8 -*-
"""Reconcile bundle BOQ lines with their components.

Until now the roll-up only ran when a component row was written, so any
bundle line created by the requirement sync kept whatever rate the product
carried while its own components said something else. Turning the rate into
a stored computed field fixes it from here on; the rows already on record
have to be recomputed once.
"""


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        SELECT DISTINCT line.id
          FROM esg_boq_line line
          JOIN esg_boq_component_line component ON component.boq_line_id = line.id
    """)
    ids = [row[0] for row in cr.fetchall()]
    if not ids:
        return
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})
    lines = env['esg.boq.line'].browse(ids).exists()
    bundles = lines.filtered(
        lambda line: line.product_id.product_tmpl_id.esg_product_kind == 'bundle')
    if bundles:
        env.add_to_compute(bundles._fields['unit_cost'], bundles)
        env.add_to_compute(bundles._fields['unit_price'], bundles)
        bundles.flush_recordset(['unit_cost', 'unit_price'])
