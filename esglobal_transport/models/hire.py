"""Hired resources (vehicle, equipment, manpower) for trips and client jobs, analysed apart."""
from odoo import api, fields, models

HIRE_TYPES = [('vehicle', 'Vehicle'), ('equipment', 'Equipment'), ('manpower', 'Manpower')]


class EcsHire(models.Model):
    _name = 'ecs.hire'
    _inherit = ['mail.thread']
    _description = 'Hired Resource'
    _order = 'date_from desc, id desc'

    name = fields.Char(string='Description', required=True)
    hire_type = fields.Selection(HIRE_TYPES, required=True, default='equipment', tracking=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    vendor_id = fields.Many2one('res.partner', string='Hired From', tracking=True)
    order_id = fields.Many2one('sale.order', string='For Order / Event')
    trip_id = fields.Many2one('ecs.trip', string='Trip')
    vehicle_id = fields.Many2one('fleet.vehicle')
    date_from = fields.Date(required=True, default=fields.Date.context_today)
    date_to = fields.Date()
    unit = fields.Selection([('hour', 'Hour'), ('day', 'Day'), ('trip', 'Trip'), ('month', 'Month'),
                             ('lump', 'Lump sum')], default='day', required=True)
    qty = fields.Float(string='Quantity', default=1.0)
    rate = fields.Monetary()
    amount = fields.Monetary(compute='_compute_amount', store=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    purchase_id = fields.Many2one('purchase.order', string='Purchase Order')
    state = fields.Selection([('planned', 'Planned'), ('active', 'In use'), ('done', 'Returned / closed'),
                              ('cancelled', 'Cancelled')], default='planned', tracking=True)
    notes = fields.Text()

    @api.depends('qty', 'rate')
    def _compute_amount(self):
        for hire in self:
            hire.amount = hire.qty * hire.rate


class EcsTripHire(models.Model):
    _inherit = 'ecs.trip'

    def action_done(self):
        res = super().action_done()
        Hire = self.env['ecs.hire']
        for trip in self.filtered(lambda t: t.vehicle_third_party and t.hire_cost):
            if not Hire.search_count([('trip_id', '=', trip.id)]):
                Hire.create({'name': '%s – %s' % (trip.vehicle_id.display_name, trip.name), 'hire_type': 'vehicle',
                             'company_id': trip.company_id.id, 'vendor_id': trip.vehicle_vendor_id.id,
                             'trip_id': trip.id, 'vehicle_id': trip.vehicle_id.id,
                             'date_from': trip.date, 'date_to': trip.date, 'unit': 'trip', 'qty': 1,
                             'rate': trip.hire_cost, 'state': 'done'})
        return res
