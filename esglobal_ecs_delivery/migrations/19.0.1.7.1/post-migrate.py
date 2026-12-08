from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Kitchen = env['ecs.kitchen']
    for company in env['res.company'].search([('ecs_delivery_enabled', '=', True)]):
        kitchen = company.ecs_default_kitchen_id or Kitchen.search([('company_id', '=', company.id)], limit=1)
        if not kitchen:
            warehouse = env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
            kitchen = Kitchen.create({
                'name': 'ECS Central Kitchen', 'code': 'CK1', 'kitchen_type': 'central',
                'company_id': company.id, 'warehouse_id': warehouse.id or False,
                'capacity_meals': 5000,
            })
        company.ecs_default_kitchen_id = kitchen
        for model in ('ecs.delivery.baseline', 'ecs.mandate', 'ecs.production.plan'):
            env[model].search([('company_id', '=', company.id), ('kitchen_id', '=', False)]).write(
                {'kitchen_id': kitchen.id})
