from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .common import ECS_MEALS, ecs_meals, ecs_meal_order, ecs_meal_selection

ADJ_TYPES = [
    ('rejection', 'Rejection at handover'),
    ('short', 'Short delivery'),
    ('extra', 'Extra quantity'),
    ('dispute', 'Client dispute'),
]
ADJ_STATES = [('pending', 'Pending client approval'), ('approved', 'Approved'), ('refused', 'Refused')]
CHANNELS = [('delivery_note', 'Delivery note'), ('portal', 'Client portal'), ('backend', 'Recorded by ECS')]


class EcsDeliveryAdjustment(models.Model):
    """A change to the billed quantity that the client has to agree to."""
    _name = 'ecs.delivery.adjustment'
    _inherit = ['mail.thread']
    _description = 'Delivery Quantity Adjustment'
    _order = 'date desc, id desc'

    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    order_id = fields.Many2one('sale.order', string='Order', required=True, index=True,
                               domain="[('state', '=', 'sale'), ('company_id', '=', company_id)]")
    partner_id = fields.Many2one(related='order_id.partner_id', store=True, string='Client')
    note_id = fields.Many2one('ecs.delivery.note', string='Delivery Note', ondelete='set null', index=True)
    date = fields.Date(required=True, default=fields.Date.context_today)
    meal = fields.Selection(selection=ecs_meal_selection, required=True)
    site_name = fields.Char(string='Delivery Point')
    adj_type = fields.Selection(ADJ_TYPES, string='Type', required=True, default='extra')
    qty = fields.Integer(string='Meals (+/-)', required=True,
                         help='Negative reduces the bill, positive adds to it.')
    reason = fields.Char(required=True)
    state = fields.Selection(ADJ_STATES, default='pending', required=True, tracking=True, index=True)
    channel = fields.Selection(CHANNELS, default='backend', required=True)
    decided_by = fields.Char(readonly=True)
    decided_at = fields.Datetime(readonly=True)
    billing_sheet_id = fields.Many2one('ecs.billing.sheet', readonly=True, copy=False)

    @api.depends('adj_type', 'qty', 'meal', 'date')
    def _compute_display_name(self):
        types = dict(ADJ_TYPES)
        meals = dict(ecs_meals(self.env))
        for adj in self:
            adj.display_name = '%s %+d %s (%s)' % (types.get(adj.adj_type, ''), adj.qty, meals.get(adj.meal, ''),
                                                   adj.date or '')

    @api.onchange('adj_type')
    def _onchange_adj_type(self):
        if self.adj_type in ('rejection', 'short', 'dispute') and self.qty > 0:
            self.qty = -self.qty

    def _ecs_decide(self, state, who, channel):
        if self.filtered(lambda a: a.billing_sheet_id.state in ('signed', 'invoiced')):
            raise UserError(_('This adjustment is already on a signed billing sheet.'))
        self.write({'state': state, 'decided_by': who, 'decided_at': fields.Datetime.now(), 'channel': channel})
        self.mapped('order_id')._ecs_sync_delivered()
        return True

    def action_approve(self):
        return self._ecs_decide('approved', _('%s (on behalf of the client)', self.env.user.name), 'backend')

    def action_refuse(self):
        return self._ecs_decide('refused', _('%s (on behalf of the client)', self.env.user.name), 'backend')

    def action_reset(self):
        return self._ecs_decide('pending', False, self[:1].channel or 'backend')
