# -*- coding: utf-8 -*-
"""Move opportunities out of lead stages onto their Opportunity entry stage."""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})
    opportunities = env['crm.lead'].search([('type', '=', 'opportunity'), ('stage_id', '!=', False)])
    before = {lead.id: lead.stage_id.id for lead in opportunities}
    opportunities._esg_leave_lead_phase()
    moved = sum(1 for lead in opportunities if lead.stage_id.id != before[lead.id])
    _logger.info('Opportunities moved out of lead stages: %s', moved)
