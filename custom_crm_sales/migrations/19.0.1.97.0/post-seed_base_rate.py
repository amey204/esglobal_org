"""Seed the no-BOQ base rate from the Sales Price standing on each product.

Without a BOQ the price build-up now starts from esg_base_rate and writes its
result into list_price. A base left at zero would fall back to reading
list_price -- the very field the result is written to -- and the price would
climb on every save. Seeding the base once fixes the starting point.

Products priced from a BOQ are untouched: their base is their components.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    products = env['product.template'].with_context(active_test=False).search([
        ('esg_base_rate', '=', 0.0),
        ('list_price', '!=', 0.0),
        ('esg_bom_line_ids', '=', False),
    ])
    for product in products:
        product.esg_base_rate = product.list_price
    _logger.info('Seeded the base rate on %s products priced without a BOQ.',
                 len(products))
