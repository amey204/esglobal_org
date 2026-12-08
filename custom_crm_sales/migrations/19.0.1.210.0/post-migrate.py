# -*- coding: utf-8 -*-
"""Raise the KYC and credit-check activities for quotations already signed.

Acceptances before this version moved the deal to Won without them.
"""


def migrate(cr, version):
    if not version:
        return
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})
    orders = env['sale.order'].search([
        ('signed_on', '!=', False), ('state', 'in', ('draft', 'sent')),
        ('opportunity_id.active', '=', True)])
    orders._esg_kyc_followups()
