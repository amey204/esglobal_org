# -*- coding: utf-8 -*-
"""Re-align the stored proposal reference after it moved onto a real series.

The previous version derived esg_ref_no from digits in the quotation number.
It now comes from esg_ref_base, drawn once from the company-and-division
series. Changing a compute does not recompute rows that already exist, so the
stored values from the old rule would otherwise survive and look like series
numbers they never were.

Existing orders are deliberately NOT given a series number. Drawing one for
every historical quotation would burn the numbering a division has not started
using yet and would renumber documents already sent to customers. They keep
their quotation number as the reference; only proposals raised from here on
carry a series number.
"""


def migrate(cr, version):
    if not version:
        return
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})
    cr.execute("SELECT id FROM sale_order WHERE esg_ref_base IS NULL")
    ids = [row[0] for row in cr.fetchall()]
    if not ids:
        return
    orders = env['sale.order'].browse(ids).exists()
    if orders:
        env.add_to_compute(orders._fields['esg_ref_no'], orders)
        env.flush_all()
