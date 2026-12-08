# -*- coding: utf-8 -*-
"""Tie the catering checks to their stages and run them in order.

Until now a check moved the deal by matching its title. The link is now a
setting on the plan line ("Moves Deal To"); this sets it on the catering plan
and on the checks already open, and makes the catering plan run in order:
site visit, then sampling, then costing.
"""
import logging

_logger = logging.getLogger(__name__)

EVENTS = [
    ('site visit and requirement sheet', 'requirements'),
    ('food sampling', 'sampling'),
    ('menu cycle', 'costing'),
]


def _event_for(name):
    title = (name or '').lower()
    for prefix, event in EVENTS:
        if title.startswith(prefix):
            return event
    return False


def migrate(cr, version):
    if not version:
        return
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})
    plan = env.ref('custom_crm_sales.prequote_plan_catering', raise_if_not_found=False)
    if not plan:
        return
    plan.esg_prequote_sequential = True
    for template in plan.template_ids:
        event = _event_for(template.summary)
        if event and not template.esg_prequote_stage_event:
            template.esg_prequote_stage_event = event
    checks = env['esg.crm.prequote.check'].with_context(active_test=False).search(
        [('stage_event', '=', False)])
    for check in checks:
        event = _event_for(check.name)
        if event:
            cr.execute('UPDATE esg_crm_prequote_check SET stage_event = %s WHERE id = %s',
                       (event, check.id))
    _logger.info('Catering checks linked to stages; plan runs in order.')
