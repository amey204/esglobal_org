"""Kitchen Access: who can sign in on the kitchen screen, and their PIN, set by the operations manager."""
from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class EcsKitchenPinWizard(models.TransientModel):
    _name = 'ecs.kitchen.pin.wizard'
    _description = 'Set Kitchen PIN'

    employee_id = fields.Many2one('hr.employee', required=True, readonly=True)
    kitchen_id = fields.Many2one('ecs.kitchen', string='Kitchen', required=True)
    pin = fields.Char(string='PIN', required=True, help='4 to 6 digits.')
    pin_confirm = fields.Char(string='Repeat PIN', required=True)

    def action_set(self):
        self.ensure_one()
        pin = (self.pin or '').strip()
        if not pin.isdigit() or not 4 <= len(pin) <= 6:
            raise ValidationError(_('The kitchen PIN must be 4 to 6 digits.'))
        if pin != (self.pin_confirm or '').strip():
            raise ValidationError(_('The two PINs are not the same.'))
        others = self.env['hr.employee'].sudo().search([
            ('ecs_kitchen_id', '=', self.kitchen_id.id), ('id', '!=', self.employee_id.id), ('pin', '=', pin)])
        if others:
            raise ValidationError(_('Another member of this kitchen already uses this PIN. Choose another one.'))
        self.employee_id.sudo().write({'pin': pin, 'ecs_kitchen_id': self.kitchen_id.id})
        self.employee_id.message_post(body=_('Kitchen screen access set for %s.', self.kitchen_id.display_name))
        return {'type': 'ir.actions.act_window_close'}


class HrEmployeeKitchenAccess(models.Model):
    _inherit = 'hr.employee'

    def action_ecs_set_pin(self):
        self.ensure_one()
        kitchen = self.sudo().ecs_kitchen_id
        if not kitchen:
            kitchen = self.env['ecs.kitchen'].search([('company_id', '=', self.company_id.id)], limit=1)
        return {'type': 'ir.actions.act_window', 'res_model': 'ecs.kitchen.pin.wizard', 'view_mode': 'form',
                'target': 'new', 'name': _('Kitchen access · %s', self.name),
                'context': {'default_employee_id': self.id, 'default_kitchen_id': kitchen.id or False}}

    def action_ecs_remove_pin(self):
        for employee in self:
            employee.sudo().write({'pin': False})
            employee.message_post(body=_('Kitchen screen access removed.'))
        return True
