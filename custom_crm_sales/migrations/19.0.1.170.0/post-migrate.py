# -*- coding: utf-8 -*-
"""Re-pin catering checklists to the catering fingerprint.

Catering now fingerprints the requirement sheet instead of the Service
Required lines. A checklist that matched its scope under the old fingerprint
is pinned to the new one, so no open deal shows "requirements changed" just
because the rule changed. One that was already out of date stays that way.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    from odoo import api, SUPERUSER_ID
    from odoo.addons.custom_crm_sales.models.enquiry_prequote import _FLOW
    env = api.Environment(cr, SUPERUSER_ID, {})
    leads = env['crm.lead'].with_context(active_test=False).search([
        ('type', '=', 'opportunity'), ('esg_prequote_fingerprint', '!=', False),
        ('company_id.esg_portal_offer_template', '=', 'catering')])
    repinned = 0
    for lead in leads:
        if lead.esg_prequote_fingerprint == lead._esg_prequote_digest_generic():
            lead.with_context(esg_prequote_flow=_FLOW).write(
                {'esg_prequote_fingerprint': lead._esg_prequote_digest()})
            repinned += 1
    _logger.info('Catering checklists re-pinned: %s of %s.', repinned, len(leads))
