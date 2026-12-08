from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .common import ECS_MEALS, ECS_MEAL_ORDER, MANDATE_SOURCES, cutoff_for, ecs_meals, ecs_meal_order, ecs_meal_selection

MANDATE_STATES = [
    ('forecast', 'Forecast'),
    ('confirmed', 'Confirmed'),
    ('planned', 'In Production'),
    ('delivered', 'Delivered'),
    ('signed', 'Signed'),
    ('cancelled', 'Cancelled'),
]


class EcsMandate(models.Model):
    """One site, one meal, one day: what the client wants delivered."""
    _name = 'ecs.mandate'
    _inherit = ['mail.thread']
    _description = 'Daily Meal Mandate'
    _order = 'date, order_id, site_name, meal_sequence, id'
    _rec_names_search = ['order_id', 'site_name', 'partner_id']

    order_id = fields.Many2one('sale.order', string='Order', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='order_id.company_id', store=True, index=True)
    partner_id = fields.Many2one(related='order_id.partner_id', store=True, string='Client')
    catering_kind = fields.Selection(related='order_id.esg_cat_mode', string='Kind')
    baseline_id = fields.Many2one('ecs.delivery.baseline', ondelete='set null')
    sale_line_id = fields.Many2one('sale.order.line', string='Billed On', ondelete='set null')
    site_name = fields.Char(string='Delivery Point', required=True)
    meal = fields.Selection(selection=ecs_meal_selection, required=True)
    meal_sequence = fields.Integer(compute='_compute_meal_sequence', store=True)
    date = fields.Date(required=True, index=True)
    window = fields.Char(string='Delivery Window')
    baseline_qty = fields.Integer(string='Contract Qty', readonly=True)
    qty = fields.Integer(string='Confirmed Qty', tracking=True)
    change_qty = fields.Integer(string='Change', compute='_compute_change_qty', store=True)
    is_changed = fields.Boolean(compute='_compute_change_qty', store=True)
    source = fields.Selection(MANDATE_SOURCES, default='baseline', required=True, tracking=True)
    state = fields.Selection(MANDATE_STATES, default='forecast', required=True, tracking=True, index=True)
    cutoff_at = fields.Datetime(string='Cut-off', compute='_compute_cutoff_at', store=True)
    confirmed_at = fields.Datetime(readonly=True)
    confirmed_by = fields.Char(readonly=True)
    delivery_note_id = fields.Many2one('ecs.delivery.note', readonly=True, copy=False)
    plan_id = fields.Many2one('ecs.production.plan', readonly=True, copy=False)
    note = fields.Char()

    _site_meal_day_unique = models.Constraint(
        'UNIQUE(order_id, site_name, meal, date)',
        'There is already a mandate for this order, site, meal and day.')

    @api.depends('order_id', 'site_name', 'meal', 'date')
    def _compute_display_name(self):
        meals = dict(ecs_meals(self.env))
        for mandate in self:
            mandate.display_name = '%s · %s · %s' % (
                mandate.site_name or '', meals.get(mandate.meal, ''), mandate.date or '')

    @api.depends('meal')
    def _compute_meal_sequence(self):
        for mandate in self:
            mandate.meal_sequence = ecs_meal_order(self.env).get(mandate.meal, 99)

    @api.depends('qty', 'baseline_qty')
    def _compute_change_qty(self):
        for mandate in self:
            mandate.change_qty = mandate.qty - mandate.baseline_qty
            mandate.is_changed = mandate.qty != mandate.baseline_qty

    @api.depends('date', 'company_id.ecs_mandate_cutoff', 'company_id.ecs_tz')
    def _compute_cutoff_at(self):
        for mandate in self:
            mandate.cutoff_at = cutoff_for(mandate.company_id, mandate.date) \
                if mandate.date and mandate.company_id else False

    @api.constrains('qty')
    def _check_qty(self):
        for mandate in self:
            if mandate.qty < 0:
                raise UserError(_('A mandate quantity cannot be negative.'))

    def write(self, vals):
        if 'qty' in vals and not self.env.context.get('ecs_mandate_system'):
            locked = self.filtered(lambda m: m.state in ('delivered', 'signed', 'cancelled'))
            if locked:
                raise UserError(_(
                    'These mandates are already delivered; change the quantity on the '
                    'delivery note or raise an adjustment instead.'))
            if self.filtered(lambda m: m.state == 'planned') and \
                    not self.env.user.has_group('esglobal_ecs_delivery.group_ecs_manager'):
                raise UserError(_('Only the Operations Manager can change a mandate already in production.'))
        return super().write(vals)

    def _client_can_edit(self):
        now = fields.Datetime.now()
        return self.filtered(lambda m: m.state in ('forecast', 'confirmed') and m.cutoff_at and m.cutoff_at > now)

    def action_confirm_mandate(self):
        for mandate in self.filtered(lambda m: m.state == 'forecast'):
            mandate.write({
                'state': 'confirmed',
                'confirmed_at': fields.Datetime.now(),
                'confirmed_by': mandate.confirmed_by or self.env.user.name,
            })
        return True

    cancel_reason = fields.Char(string='Cancellation Reason', readonly=True, tracking=True)
    cancelled_by = fields.Many2one('res.users', string='Cancelled By', readonly=True)

    def action_cancel_mandate(self):
        """Ask why: a daily line is a confirmed order line, it is never just removed."""
        self._ecs_assert_cancellable()
        return {
            'type': 'ir.actions.act_window', 'name': _('Cancel Daily Order'),
            'res_model': 'ecs.mandate.cancel', 'view_mode': 'form', 'target': 'new',
            'context': {'default_mandate_ids': [fields.Command.set(self.ids)]},
        }

    def _ecs_assert_cancellable(self):
        if not self.env.user.has_group('esglobal_ecs_delivery.group_ecs_manager'):
            raise UserError(_('Only the Operations Manager can cancel a daily order.'))
        if self.filtered(lambda m: m.state in ('planned', 'delivered', 'signed') or m.delivery_note_id):
            raise UserError(_('This daily order is already in production or delivery. Change the quantity on '
                              'the delivery note or raise an adjustment instead.'))

    def _ecs_cancel(self, reason):
        self._ecs_assert_cancellable()
        reason = (reason or '').strip()
        if not reason:
            raise UserError(_('Give the reason for cancelling.'))
        for mandate in self:
            mandate.with_context(ecs_mandate_system=True).write({
                'state': 'cancelled', 'qty': 0, 'cancel_reason': reason, 'cancelled_by': self.env.uid})
            mandate.message_post(body=_('Cancelled by %(user)s (was %(qty)s): %(reason)s',
                                        user=self.env.user.name, qty=mandate.baseline_qty, reason=reason))
            if mandate.order_id:
                mandate.order_id.message_post(body=_('Daily order %(m)s cancelled by %(user)s: %(reason)s',
                                                     m=mandate.display_name, user=self.env.user.name,
                                                     reason=reason))
        return True

    def action_create_delivery_notes(self):
        notes = self.env['ecs.delivery.note']
        for mandate in self.filtered(lambda m: m.state in ('confirmed', 'planned') and not m.delivery_note_id):
            notes |= self.env['ecs.delivery.note'].create(mandate._ecs_note_vals())
        if not notes:
            raise UserError(_('Nothing to deliver: pick confirmed mandates without a delivery note.'))
        action = self.env['ir.actions.act_window']._for_xml_id('esglobal_ecs_delivery.action_ecs_delivery_note')
        action['domain'] = [('id', 'in', notes.ids)]
        return action

    def _ecs_note_vals(self):
        self.ensure_one()
        return {
            'mandate_id': self.id,
            'order_id': self.order_id.id,
            'company_id': self.company_id.id,
            'site_name': self.site_name,
            'meal': self.meal,
            'date': self.date,
            'window': self.window,
            'planned_qty': self.qty,
            'delivered_qty': self.qty,
        }

    @api.model
    def _cron_ecs_daily(self):
        """Roll the horizon forward and confirm lines whose cut-off has passed."""
        orders = self.env['sale.order'].search([
            ('state', '=', 'sale'), ('company_id.ecs_delivery_enabled', '=', True)])
        orders.filtered('ecs_delivery_active')._ecs_generate_mandates()
        due = self.search([('state', '=', 'forecast'), ('cutoff_at', '<=', fields.Datetime.now())])
        for mandate in due:
            mandate.write({
                'state': 'confirmed',
                'confirmed_at': fields.Datetime.now(),
                'confirmed_by': _('Cut-off (no change by client)'),
            })


class EcsMandateCancel(models.TransientModel):
    _name = 'ecs.mandate.cancel'
    _description = 'Cancel Daily Order'

    mandate_ids = fields.Many2many('ecs.mandate', required=True)
    reason = fields.Char(required=True, help='Shown on the board and in the order history.')

    def action_confirm(self):
        self.mandate_ids._ecs_cancel(self.reason)
        return {'type': 'ir.actions.act_window_close'}
