# -*- coding: utf-8 -*-
"""Tag the existing pipeline stages with the event that moves a deal into them.

The stages were configured in the database, so they are matched by the names
the agreed pipeline uses. A stage already tagged is left alone, and a pipeline
whose stages are named differently is tagged by hand under CRM / Configuration
/ Stages ("Moves Here When"); until then its deals simply keep moving by hand.
"""
import logging

_logger = logging.getLogger(__name__)

# Event -> how the agreed 15-stage pipeline names that stage (prefix, any case).
STAGE_NAMES = [
    ('enquiry', 'Enquiry'),
    ('quotation', 'Quotation'),
    ('negotiation', 'Negotiation'),
    ('won', 'Won'),
    ('kyc', 'KYC'),
    ('advance', 'Advance'),
    ('order', 'Sales / Service Order'),
]


def migrate(cr, version):
    if not version:
        return
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})
    Stage = env['crm.stage'].with_context(active_test=False)
    for event, prefix in STAGE_NAMES:
        stages = Stage.search([('name', '=ilike', prefix + '%'), ('esg_stage_event', '=', False)])
        if stages:
            stages.write({'esg_stage_event': event})
            _logger.info('Stage event %s tagged on: %s', event, ', '.join(stages.mapped('name')))
