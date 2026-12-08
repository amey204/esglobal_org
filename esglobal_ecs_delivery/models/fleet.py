from odoo import api, fields, models


class EcsDeliveryNoteVehicle(models.Model):
    _inherit = 'ecs.delivery.note'

    vehicle_id = fields.Many2one(
        'fleet.vehicle', string='Vehicle',
        domain="['|', ('company_id', '=', False), ('company_id', '=', company_id)]",
        help='From the Fleet app. Hired vehicles are fleet vehicles marked Third-party.')
    vehicle_third_party = fields.Boolean(related='vehicle_id.ecs_third_party', string='Third-party')
    vehicle_vendor_id = fields.Many2one(related='vehicle_id.ecs_vendor_id', string='Transport Vendor')
    third_party_driver = fields.Char(string='Vendor Driver', help='Driver supplied by the transport vendor.')

    @api.onchange('vehicle_id')
    def _onchange_vehicle_id(self):
        if self.vehicle_id:
            self.vehicle = self.vehicle_id.license_plate or self.vehicle_id.name
