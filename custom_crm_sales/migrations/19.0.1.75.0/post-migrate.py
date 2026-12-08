# -*- coding: utf-8 -*-
"""Point the vessel service types at the cargo-handling pre-quote plan.

The plan itself ships as data, but the service types it serves do not: the
Logistics and Shipping service types were configured in the database, so a
data file cannot reference them. This links the two that are vessel/port-call
work -- turnkey cargo handling and stevedoring -- which is what made the
mismatch visible: turnkey's workflow code is 'other', so it was launching the
two generic "Other Services" checks and nothing about the vessel, the berth,
the cargo or the gangs.

Only these two are linked. Any other service type keeps its service line plan,
and an administrator extends the list from the plan form.
"""
import logging

_logger = logging.getLogger(__name__)

# Matched case-insensitively against the service type name.
VESSEL_WORK = ('turnkey', 'stevedoring')


def migrate(cr, version):
    if not version:
        return
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})
    plan = env.ref('custom_crm_sales.prequote_plan_cargo_handling', raise_if_not_found=False)
    if not plan:
        return
    types = env['esg.crm.service.type'].with_context(active_test=False).search([])
    wanted = types.filtered(
        lambda item: any(word in (item.name or '').lower() for word in VESSEL_WORK))
    if not wanted:
        _logger.info('No vessel service type found; cargo-handling plan left unlinked.')
        return
    plan.esg_prequote_service_type_ids = [(6, 0, wanted.ids)]
    _logger.info('Cargo-handling pre-quote plan linked to: %s',
                 ', '.join(wanted.mapped('display_name')))
