from odoo import api, fields, models

class LeadHandover(models.Model):
    _inherit = 'crm.lead'
    esg_confirmed_service_order_ids = fields.One2many('sale.order','opportunity_id',domain=[('state','=','sale')],readonly=True,string='Confirmed Service Orders')
    esg_operations_handover_status = fields.Selection([('confirmation','Awaiting Confirmed Order'),('job','Awaiting Job Linkage'),('ready','Ready')],compute='_compute_operations_handover',string='Operations Handover')

    @api.depends('order_ids.state','order_ids.esg_operations_released')
    def _compute_operations_handover(self):
        for lead in self:
            orders=lead.order_ids.filtered(lambda order:order.state=='sale')
            lead.esg_operations_handover_status=('ready' if any(orders.mapped('esg_operations_released')) else 'job' if orders else 'confirmation')
