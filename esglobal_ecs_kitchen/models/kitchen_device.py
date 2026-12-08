"""Kitchen devices, the kitchen team's PIN, and the log of what the kitchen recorded."""
import hashlib
import json
import logging
import secrets
from datetime import timedelta

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.http import request

_logger = logging.getLogger(__name__)


def _sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


class EcsKitchenDevice(models.Model):
    """A tablet or phone paired to one kitchen. It holds a secret token instead of an Odoo login."""
    _name = 'ecs.kitchen.device'
    _description = 'Kitchen Device'
    _order = 'kitchen_id, name'

    name = fields.Char(required=True, default=lambda self: _('Kitchen tablet'))
    kitchen_id = fields.Many2one('ecs.kitchen', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='kitchen_id.company_id', store=True)
    active = fields.Boolean(default=True)
    token_hash = fields.Char(readonly=True, copy=False, groups='base.group_system')
    salt = fields.Char(readonly=True, copy=False, default=lambda self: secrets.token_hex(8))
    paired_on = fields.Datetime(readonly=True, copy=False)
    last_sync = fields.Datetime(readonly=True, copy=False)
    event_ids = fields.One2many('ecs.kitchen.event', 'device_id', string='Activity')
    pending_note = fields.Char(string='Status', compute='_compute_pending_note')

    def _compute_pending_note(self):
        for device in self:
            if not device.paired_on:
                device.pending_note = _('No link')
            elif device.last_sync:
                device.pending_note = _('Last used %s', fields.Datetime.to_string(device.last_sync))
            else:
                device.pending_note = _('Link ready, not opened yet')

    access_token = fields.Char(readonly=True, copy=False, groups='esglobal_ecs_delivery.group_ecs_manager')
    screen_link = fields.Char(compute='_compute_screen_link', string='Kitchen Screen Link',
                              groups='esglobal_ecs_delivery.group_ecs_manager',
                              help='Open this link on any phone or tablet in the kitchen. Keep it inside the team.')

    def _compute_screen_link(self):
        base = request.httprequest.host_url.rstrip('/') if request else self.get_base_url()
        for device in self:
            token = device.sudo().access_token
            device.screen_link = '%s/kitchen#k=%s' % (base, token) if token else False

    @api.model_create_multi
    def create(self, vals_list):
        devices = super().create(vals_list)
        for device in devices:
            device._ecs_new_token()
        return devices

    def _ecs_new_token(self):
        self.ensure_one()
        token = secrets.token_urlsafe(32)
        self.sudo().write({'access_token': token, 'token_hash': _sha(token),
                           'paired_on': fields.Datetime.now(), 'last_sync': False})
        return token

    def action_new_link(self):
        """Replace the link: phones still using the old one stop syncing."""
        for device in self:
            device._ecs_new_token()
        return True

    def action_pair(self):
        return self.action_new_link()

    def action_unpair(self):
        self.sudo().write({'token_hash': False, 'access_token': False, 'paired_on': False})
        return True

    def action_open_screen(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_url', 'url': self.screen_link, 'target': 'new'}

    @api.model
    def _ecs_ensure_links(self):
        """Every active kitchen gets a screen link (run on install / upgrade)."""
        devices = self.sudo().search([])
        for device in devices.filtered(lambda d: not d.access_token):
            device._ecs_new_token()
        for kitchen in self.env['ecs.kitchen'].sudo().search([]):
            if not devices.filtered(lambda d: d.kitchen_id == kitchen):
                self.sudo().create({'name': _('%s kitchen screen', kitchen.code or kitchen.name), 'kitchen_id': kitchen.id})
        return True

    @api.model
    def _ecs_from_token(self, token):
        if not token or len(token) < 20:
            return self.browse()
        return self.sudo().with_context(active_test=True).search([('token_hash', '=', _sha(token))], limit=1)

    # ------------------------------------------------------------------ PIN
    def _ecs_pin_proof(self, employee):
        """What the device compares a typed PIN against: sha256(salt:employee:pin)."""
        self.ensure_one()
        pin = employee.sudo().pin
        return _sha('%s:%s:%s' % (self.salt, employee.id, pin)) if pin else False

    def _ecs_team(self):
        self.ensure_one()
        return self.env['hr.employee'].sudo().search([
            ('ecs_kitchen_id', '=', self.kitchen_id.id), ('pin', '!=', False)], order='name')


class EcsKitchenScreenLink(models.Model):
    _inherit = 'ecs.kitchen'

    ecs_device_ids = fields.One2many('ecs.kitchen.device', 'kitchen_id', string='Kitchen Screens')
    ecs_screen_link = fields.Char(compute='_compute_ecs_screen_link', string='Kitchen Screen Link',
                                  groups='esglobal_ecs_delivery.group_ecs_manager')

    def _compute_ecs_screen_link(self):
        for kitchen in self:
            kitchen.ecs_screen_link = kitchen.ecs_device_ids.filtered('active')[:1].screen_link or False

    @api.model_create_multi
    def create(self, vals_list):
        kitchens = super().create(vals_list)
        for kitchen in kitchens:
            self.env['ecs.kitchen.device'].sudo().create({
                'name': _('%s kitchen screen', kitchen.code or kitchen.name), 'kitchen_id': kitchen.id})
        return kitchens

    def action_ecs_open_screen(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_url', 'url': self.ecs_screen_link, 'target': 'new'}


class EcsKitchenPairWizard(models.TransientModel):
    _name = 'ecs.kitchen.pair.wizard'
    _description = 'Pair Kitchen Device'

    device_id = fields.Many2one('ecs.kitchen.device', readonly=True)
    link = fields.Char(readonly=True)


class EcsKitchenEvent(models.Model):
    """One entry made on a kitchen device (possibly offline), applied once when it reaches the server."""
    _name = 'ecs.kitchen.event'
    _description = 'Kitchen Activity'
    _order = 'happened_at desc, id desc'
    _rec_name = 'summary'

    uuid = fields.Char(required=True, readonly=True, index=True)
    device_id = fields.Many2one('ecs.kitchen.device', readonly=True, index=True, ondelete='set null')
    kitchen_id = fields.Many2one('ecs.kitchen', readonly=True, index=True)
    company_id = fields.Many2one(related='kitchen_id.company_id', store=True)
    employee_id = fields.Many2one('hr.employee', string='Cook', readonly=True)
    kind = fields.Selection([('book', 'Production booked'), ('waste', 'Wastage'), ('temp', 'Temperature'),
                             ('hygiene', 'Hygiene check'), ('requisition', 'Ingredient requisition')], readonly=True, required=True)
    happened_at = fields.Datetime(string='Done At', readonly=True, help='When it was entered on the device.')
    received_at = fields.Datetime(string='Received At', readonly=True, default=fields.Datetime.now)
    offline = fields.Boolean(string='Entered Offline', readonly=True)
    payload = fields.Text(readonly=True)
    state = fields.Selection([('done', 'Applied'), ('error', 'Refused')], readonly=True)
    message = fields.Char(readonly=True)
    summary = fields.Char(readonly=True)
    res_model = fields.Char(readonly=True)
    res_id = fields.Integer(readonly=True)

    _uuid_unique = models.Constraint('UNIQUE(uuid)', 'This kitchen entry was already received.')

    def action_open_record(self):
        self.ensure_one()
        if not self.res_model or not self.res_id:
            return False
        return {'type': 'ir.actions.act_window', 'res_model': self.res_model, 'res_id': self.res_id,
                'view_mode': 'form'}


class HrEmployeeKitchenPin(models.Model):
    _inherit = 'hr.employee'

    ecs_has_pin = fields.Boolean(compute='_compute_ecs_pin', string='Kitchen PIN Set')
    ecs_new_pin = fields.Char(compute='_compute_ecs_pin', inverse='_inverse_ecs_new_pin', string='New Kitchen PIN',
                              help='4 to 6 digits. Used to sign in on the kitchen tablet.')

    def _compute_ecs_pin(self):
        for employee in self:
            employee.ecs_has_pin = bool(employee.sudo().pin)
            employee.ecs_new_pin = False

    def _inverse_ecs_new_pin(self):
        for employee in self:
            pin = (employee.ecs_new_pin or '').strip()
            if not pin:
                continue
            if not pin.isdigit() or not 4 <= len(pin) <= 6:
                raise ValidationError(_('The kitchen PIN must be 4 to 6 digits.'))
            employee.sudo().pin = pin


class MrpProductionKitchenCook(models.Model):
    _inherit = 'mrp.production'

    ecs_booked_by_id = fields.Many2one('hr.employee', string='Booked By (Kitchen)', readonly=True, copy=False)
    ecs_booked_at = fields.Datetime(string='Booked At (Kitchen)', readonly=True, copy=False)


class EcsWastageCook(models.Model):
    _inherit = 'ecs.production.wastage'

    employee_id = fields.Many2one('hr.employee', string='Cook', readonly=True)


class EcsTemperatureCook(models.Model):
    _inherit = 'ecs.temperature.log'

    employee_id = fields.Many2one('hr.employee', string='Cook', readonly=True)


class EcsHygieneCook(models.Model):
    _inherit = 'ecs.hygiene.check'

    employee_id = fields.Many2one('hr.employee', string='Done By (Cook)', readonly=True)


class EcsProductionPlanKitchen(models.Model):
    _inherit = 'ecs.production.plan'

    def action_release(self):
        """Releasing to the kitchen also prepares the manufacturing orders the kitchen will book."""
        result = super().action_release()
        for plan in self:
            if plan.line_ids.filtered(lambda l: l.product_id and not l.production_id):
                try:
                    with self.env.cr.savepoint():
                        plan.action_create_manufacturing_orders()
                except UserError as error:
                    plan.message_post(body=_('Manufacturing orders not created on release: %s', error))
        return result
