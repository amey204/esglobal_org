# -*- coding: utf-8 -*-
"""Link existing cuisine text to the cuisine master, creating what is missing."""
import logging
import re

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})
    Cuisine = env['esg.catering.cuisine'].with_context(active_test=False)
    known = {c.name.strip().lower(): c for c in Cuisine.search([])}

    def cuisine(name):
        name = (name or '').strip()
        if not name:
            return Cuisine
        key = name.lower()
        if key not in known:
            known[key] = Cuisine.create({'name': name[:1].upper() + name[1:]})
        return known[key]

    for model in ('esg.catering.dish', 'esg.catering.menu.line', 'esg.catering.mix'):
        for record in env[model].with_context(active_test=False).search([('cuisine', '!=', False), ('cuisine_id', '=', False)]):
            found = cuisine(record.cuisine)
            if found:
                record.cuisine_id = found
    for model in ('crm.lead', 'sale.order'):
        for record in env[model].with_context(active_test=False).search([('esg_cat_cuisines', '!=', False)]):
            if record.esg_cat_cuisine_ids:
                continue
            found = Cuisine
            for part in re.split(r'[,/;]| and ', record.esg_cat_cuisines):
                found |= cuisine(part)
            if found:
                record.esg_cat_cuisine_ids = found
    _logger.info('Cuisine master holds %s cuisines.', len(known))
