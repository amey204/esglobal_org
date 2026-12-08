from odoo import fields, models
from odoo.addons.base.models.res_partner import _tz_get


class ResCompany(models.Model):
    _inherit = 'res.company'

    ecs_delivery_enabled = fields.Boolean(
        string='Delivery Planning & Proof of Delivery',
        help='Company-specific: switches on daily mandates, production plans, delivery '
             'notes with client e-signature and monthly billing sheets for this '
             'company\'s catering orders only.')
    ecs_tz = fields.Selection(_tz_get, string='Operations Time Zone', default='Asia/Dubai')
    ecs_mandate_cutoff = fields.Float(
        string='Mandate Cut-off (day before)', default=14.0,
        help='Clients can change the next day\'s quantities until this time on the day '
             'before. After it, unchanged lines are confirmed at the contract baseline.')
    ecs_plan_horizon = fields.Integer(
        string='Planning Horizon (days)', default=14,
        help='How many days ahead daily mandates are generated from confirmed orders.')
    ecs_variance_pct = fields.Float(
        string='Production Allowance %', default=1.5,
        help='Added to the confirmed quantity when planning production (wastage and '
             'portion control). Industry range is 1 to 1.5%.')
    ecs_cook_min = fields.Float(string='Cooking Core Min (°C)', default=75.0)
    ecs_hot_min = fields.Float(string='Hot Holding Min (°C)', default=63.0)
    ecs_cold_max = fields.Float(string='Cold Holding Max (°C)', default=5.0)
    ecs_ops_manager_id = fields.Many2one(
        'res.users', string='Operations Manager',
        help='Receives temperature alerts, disputes and pending adjustments.')
