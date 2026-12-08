# -*- coding: utf-8 -*-
"""Link existing requirement rows to the BOQ line that costs them.

The costing columns now live on the requirement row and read through
esg_boq_line_id. That link is only set by _esg_sync_boq_line, which runs when a
product is chosen, so rows created before it landed carry nothing - on Parle G,
Helper and Grinder both do. Left alone those rows would show blank cost and
margin on the merged tab and read as a broken screen rather than missing data.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    linked = 0
    for model in ('esg.crm.service.requirement', 'crm.manpower.requirement'):
        rows = env[model].search([
            ('esg_boq_line_id', '=', False),
            ('product_id', '!=', False),
            ('lead_id', '!=', False),
        ])
        for row in rows:
            line = env['esg.boq.line'].search([
                ('lead_id', '=', row.lead_id.id),
                ('product_id', '=', row.product_id.id),
            ], limit=1)
            if line:
                row.esg_boq_line_id = line
                linked += 1
    _logger.info('ESG: linked %s requirement rows to their BOQ line', linked)
