"""Copy each Service Type's margin band onto its products.

The margin policy moved from the Service Type to the product. Products start
with the band they were held to before (the most conservative of their service
types, as the old computed minimum was), so nothing changes until someone
edits a product.
"""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    for product in env['product.template'].search([('esg_service_type_ids', '!=', False)]):
        types = product.esg_service_type_ids
        mins = [t.margin_min_percent for t in types if t.margin_min_percent]
        targets = [t.margin_target_percent for t in types if t.margin_target_percent]
        maxes = [t.margin_max_percent for t in types if t.margin_max_percent]
        product.write({
            'esg_margin_min_percent': min(mins) if mins else 0.0,
            'esg_margin_target_percent': min(targets) if targets else 0.0,
            'esg_margin_max_percent': max(maxes) if maxes else 0.0,
        })
