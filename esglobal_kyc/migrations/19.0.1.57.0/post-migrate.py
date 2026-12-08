# -*- coding: utf-8 -*-
"""Put the KYC requests already waiting for a decision into the Approvals app."""


def migrate(cr, version):
    if not version:
        return
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})
    for request in env['esglobal.kyc.request'].search([('state', 'in', ('submitted', 'pending_second'))]):
        try:
            with cr.savepoint():
                request.with_user(request.requester_id or env.user)._esg_bridge_sync()
        except Exception:  # an unconfigured approver must not block the upgrade
            continue
