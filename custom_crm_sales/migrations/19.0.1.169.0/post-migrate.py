# -*- coding: utf-8 -*-
"""Align Industrial and Event Catering with the ECS process document.

* Industrial Catering keeps the two pre-checks the document lists -- site
  visit and requirement sheet, then food sampling. Menu costing is covered by
  the BOQ and the Gate 2 pricing approval, capacity by qualification, the
  rate basis by the quotation itself, so those three plan lines go. Checks
  already raised on open deals are left as they are.
* Event Catering gets its own plan (event brief, venue check and menu
  proposal, tasting), chosen by service type.
* Both catering service types are marked with their kind and require the
  confirmation document before the order (Gate 3).
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})

    for xmlid in ('prequote_step_catering_2', 'prequote_step_catering_3',
                  'prequote_step_catering_4'):
        record = env.ref('custom_crm_sales.' + xmlid, raise_if_not_found=False)
        if record:
            record.unlink()

    Type = env['esg.crm.service.type'].with_context(active_test=False)
    event_types = Type.search([('name', '=ilike', 'event catering')])
    industrial_types = Type.search([('name', '=ilike', 'industrial catering')])
    event_types.write({'esg_catering_mode': 'event', 'esg_confirmation_doc_required': True})
    industrial_types.write({'esg_catering_mode': 'industrial', 'esg_confirmation_doc_required': True})

    catering = env.ref('custom_crm_sales.prequote_plan_catering', raise_if_not_found=False)
    event = env.ref('custom_crm_sales.prequote_plan_event_catering', raise_if_not_found=False)
    if catering and event_types:
        catering.esg_prequote_service_type_ids = [(3, type_id) for type_id in event_types.ids]
    if event and event_types:
        event.esg_prequote_service_type_ids = [(4, type_id) for type_id in event_types.ids]
    _logger.info('Catering aligned: %s event and %s industrial service types.',
                 len(event_types), len(industrial_types))
