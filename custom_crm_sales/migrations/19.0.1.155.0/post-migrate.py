# -*- coding: utf-8 -*-
"""Point the catering service types at the catering pre-quote plan.

Same shape as 19.0.1.75.0 did for vessel work. The plan ships as data, but the
catering service types were configured in the database, so a data file cannot
reference them by XML id.

Both catering types carry workflow code 'other', so until now they launched the
two generic "Other Services" checks -- scope and pricing basis -- and nothing
about the site visit, the food sampling or the menu cycle. Food sampling is
mandatory before a catering quotation goes out, so a plan that never asks for
it lets a quotation leave without one.

Only catering types are linked. Any other service type keeps its service line
plan, and an administrator extends the list from the plan form.
"""
import logging

_logger = logging.getLogger(__name__)

# Matched case-insensitively against the service type name.
CATERING_WORK = ('catering',)


def migrate(cr, version):
    if not version:
        return
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})
    plan = env.ref('custom_crm_sales.prequote_plan_catering', raise_if_not_found=False)
    if not plan:
        _logger.info('Catering pre-quote plan not found; nothing linked.')
        return
    types = env['esg.crm.service.type'].with_context(active_test=False).search([])
    wanted = types.filtered(
        lambda item: any(word in (item.name or '').lower() for word in CATERING_WORK))
    if not wanted:
        _logger.info('No catering service type found; catering plan left unlinked.')
        return
    plan.esg_prequote_service_type_ids = [(6, 0, wanted.ids)]
    _logger.info('Catering pre-quote plan linked to: %s',
                 ', '.join(wanted.mapped('display_name')))
