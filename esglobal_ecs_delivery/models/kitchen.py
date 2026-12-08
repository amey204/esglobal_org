"""Kitchens: production, manpower and procurement are planned per kitchen."""
from odoo import _, api, fields, models
from odoo.exceptions import UserError

KITCHEN_TYPES = [
    ('central', 'Central kitchen (ECS)'),
    ('ecs_at_client', 'ECS-operated kitchen at client premises'),
    ('client_premises', 'Client-premises kitchen'),
]


class EcsKitchen(models.Model):
    _name = 'ecs.kitchen'
    _inherit = ['mail.thread']
    _description = 'Kitchen'
    _order = 'sequence, name'

    name = fields.Char(required=True, tracking=True)
    code = fields.Char(help='Short code shown on plans, e.g. CK1.')
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    kitchen_type = fields.Selection(KITCHEN_TYPES, string='Kitchen Model', required=True, default='central',
                                    tracking=True)
    warehouse_id = fields.Many2one(
        'stock.warehouse', string='Warehouse / Store',
        domain="[('company_id', '=', company_id)]",
        help='Stock location the kitchen produces from and receives purchases into.')
    partner_id = fields.Many2one('res.partner', string='Client',
                                 help='For kitchens at client premises.')
    address = fields.Char()
    latitude = fields.Float(digits=(10, 7))
    longitude = fields.Float(digits=(10, 7))
    manager_id = fields.Many2one('res.users', string='Kitchen Manager')
    capacity_meals = fields.Integer(string='Daily Capacity (meals)',
                                    help='Maximum meals the kitchen can produce in a day.')
    notes = fields.Text()
    employee_ids = fields.One2many('hr.employee', 'ecs_kitchen_id', string='Kitchen Team')
    employee_count = fields.Integer(compute='_compute_employee_count')

    def _compute_employee_count(self):
        for kitchen in self:
            kitchen.employee_count = len(kitchen.employee_ids)

    @api.depends('name', 'code')
    def _compute_display_name(self):
        for kitchen in self:
            kitchen.display_name = '%s · %s' % (kitchen.code, kitchen.name) if kitchen.code else kitchen.name

    @api.model
    def _ecs_default(self, company=None):
        company = company or self.env.company
        return company.ecs_default_kitchen_id or self.search(
            [('company_id', '=', company.id), ('kitchen_type', '=', 'central')], limit=1)

    def ecs_meals_on(self, day):
        """Meals planned for this kitchen on a day (all clients)."""
        self.ensure_one()
        return sum(self.env['ecs.mandate'].search([
            ('kitchen_id', '=', self.id), ('date', '=', day), ('state', 'not in', ('cancelled', 'hold'))]).mapped('qty'))


class ResCompanyKitchen(models.Model):
    _inherit = 'res.company'

    ecs_default_kitchen_id = fields.Many2one('ecs.kitchen', string='Default Kitchen',
                                             help='Serves delivery points that have no kitchen of their own.')


class HrEmployeeKitchenSite(models.Model):
    _inherit = 'hr.employee'

    ecs_kitchen_id = fields.Many2one('ecs.kitchen', string='Kitchen',
                                     help='Kitchen this person normally works in.')


class EsgCateringSiteKitchen(models.Model):
    _inherit = 'esg.catering.site'

    ecs_kitchen_id = fields.Many2one('ecs.kitchen', string='Served from Kitchen')


class EcsDeliveryBaselineKitchen(models.Model):
    _inherit = 'ecs.delivery.baseline'

    kitchen_id = fields.Many2one('ecs.kitchen', string='Kitchen')


class EcsMandateKitchen(models.Model):
    _inherit = 'ecs.mandate'

    kitchen_id = fields.Many2one('ecs.kitchen', string='Kitchen', index=True)


class SaleOrderKitchen(models.Model):
    _inherit = 'sale.order'

    def action_ecs_prepare_baseline(self):
        res = super().action_ecs_prepare_baseline()
        Kitchen = self.env['ecs.kitchen']
        for order in self:
            default = Kitchen._ecs_default(order.company_id)
            sites = {site.name: site.ecs_kitchen_id for site in order.esg_cat_site_ids}
            for baseline in order.ecs_baseline_ids.filtered(lambda b: not b.kitchen_id or b.kitchen_id == default):
                # An event has no delivery points: it is cooked in the kitchen chosen on the brief.
                kitchen = sites.get(baseline.site_name) or order.ecs_kitchen_ids[:1] or default
                if kitchen and baseline.kitchen_id != kitchen:
                    baseline.kitchen_id = kitchen
        return res

    def _ecs_generate_mandates(self):
        created = super()._ecs_generate_mandates()
        for mandate in created.filtered(lambda m: not m.kitchen_id):
            mandate.kitchen_id = mandate.baseline_id.kitchen_id or \
                self.env['ecs.kitchen']._ecs_default(mandate.company_id)
        return created


class EcsProductionPlanKitchen(models.Model):
    _inherit = 'ecs.production.plan'

    kitchen_id = fields.Many2one('ecs.kitchen', string='Kitchen', index=True)
    capacity_meals = fields.Integer(related='kitchen_id.capacity_meals', string='Kitchen Capacity')
    capacity_use = fields.Float(compute='_compute_capacity_use', string='Capacity Used %')

    _kitchen_day_unique = models.Constraint('UNIQUE(company_id, kitchen_id, date)',
                                            'There is already a production plan for this kitchen and day.')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('kitchen_id'):
                company = self.env['res.company'].browse(vals.get('company_id')) if vals.get('company_id') \
                    else self.env.company
                vals['kitchen_id'] = self.env['ecs.kitchen']._ecs_default(company).id or False
        return super().create(vals_list)

    @api.depends('total_meals', 'kitchen_id.capacity_meals')
    def _compute_capacity_use(self):
        for plan in self:
            plan.capacity_use = (plan.total_meals / plan.capacity_meals * 100.0) if plan.capacity_meals else 0.0

    def _ecs_mandates(self):
        mandates = super()._ecs_mandates()
        if self.kitchen_id:
            mandates = mandates.filtered(lambda m: m.kitchen_id == self.kitchen_id or not m.kitchen_id)
        return mandates

    def action_load_kitchen_team(self):
        """Only the plan's kitchen team (or staff without a kitchen)."""
        for plan in self:
            existing = plan.staff_ids.mapped('employee_id')
            team = self.env['hr.employee'].search([
                ('ecs_kitchen_role', '!=', False), ('company_id', 'in', (False, plan.company_id.id)),
                '|', ('ecs_kitchen_id', '=', False), ('ecs_kitchen_id', '=', plan.kitchen_id.id)]) - existing
            self.env['ecs.production.staff'].create([
                {'plan_id': plan.id, 'employee_id': emp.id, 'role': emp.ecs_kitchen_role} for emp in team])
        return True
