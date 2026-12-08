"""Every existing dish of a delivery-planning company gets its production product and category."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    companies = env['res.company'].search([('ecs_delivery_enabled', '=', True)])
    dishes = env['esg.catering.dish'].with_context(active_test=False).search(
        ['|', ('company_id', 'in', companies.ids), ('company_id', '=', False)])
    dishes.with_company(companies[:1] or env.company)._ecs_ensure_product()
