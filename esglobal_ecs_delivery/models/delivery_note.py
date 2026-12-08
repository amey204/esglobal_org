from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .common import ECS_MEALS, ecs_meals, ecs_meal_order, ecs_meal_selection

NOTE_STATES = [
    ('draft', 'Draft'),
    ('packed', 'Packed'),
    ('dispatched', 'Dispatched'),
    ('arrived', 'At Site'),
    ('signed', 'Signed'),
    ('cancelled', 'Cancelled'),
]
SIGN_CHANNELS = [
    ('on_site', 'Client e-signs on our device'),
    ('link', 'Client e-signs by link'),
    ('paper', 'Signed on paper (scan uploaded)'),
    ('countersigned', 'ECS supervisor countersigns, client confirms later'),
]
CLIENT_STATES = [
    ('na', 'Not yet'),
    ('confirmed', 'Confirmed by client'),
    ('awaiting', 'Awaiting client'),
    ('disputed', 'Disputed by client'),
]


class EcsDeliveryNote(models.Model):
    """Proof of delivery for one site, one meal, one day."""
    _name = 'ecs.delivery.note'
    _inherit = ['portal.mixin', 'mail.thread', 'mail.activity.mixin']
    _description = 'Catering Delivery Note'
    _order = 'date desc, id desc'

    name = fields.Char(default=lambda self: _('New'), readonly=True, copy=False)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    mandate_id = fields.Many2one(
        'ecs.mandate', string='Daily Mandate', ondelete='set null',
        domain="[('company_id', '=', company_id), ('order_id', '=?', order_id), "
               "('state', 'in', ('confirmed', 'planned')), ('delivery_note_id', '=', False)]")
    order_id = fields.Many2one(
        'sale.order', string='Sales / Service Order', required=True, index=True,
        domain="[('company_id', '=', company_id), ('state', '=', 'sale'), "
               "('esg_service_type_id.esg_catering_mode', '!=', False)]")
    partner_id = fields.Many2one(related='order_id.partner_id', store=True, string='Client')
    site_name = fields.Char(string='Delivery Point', required=True)
    meal = fields.Selection(selection=ecs_meal_selection, required=True)
    date = fields.Date(required=True, index=True)
    window = fields.Char(string='Delivery Window')
    state = fields.Selection(NOTE_STATES, default='draft', required=True, tracking=True, index=True)

    planned_qty = fields.Integer(string='Mandate', readonly=True)
    delivered_qty = fields.Integer(string='Delivered', tracking=True)
    rejected_qty = fields.Integer(string='Rejected', tracking=True)
    rejection_reason_id = fields.Many2one('ecs.rejection.reason', string='Rejection Reason')
    rejection_note = fields.Char(string='Rejection Details')
    rejection_billable = fields.Boolean(string='Rejected Meals Billable',
                                        help='Keep rejected meals on the bill (no credit).')
    rejection_action = fields.Selection(
        [('none', 'No replacement'), ('replace', 'Replace the same day'), ('back_order', 'Back-order next day')],
        string='Follow-up', default='none')
    replacement_of_id = fields.Many2one('ecs.delivery.note', string='Replaces', readonly=True, copy=False)
    replacement_ids = fields.One2many('ecs.delivery.note', 'replacement_of_id', string='Replacements')
    accepted_qty = fields.Integer(string='Accepted', compute='_compute_accepted_qty', store=True)

    driver_id = fields.Many2one('hr.employee', string='Driver')
    vehicle = fields.Char()
    packed_at = fields.Datetime(readonly=True)
    dispatched_at = fields.Datetime(readonly=True)
    arrived_at = fields.Datetime(readonly=True)
    signed_at = fields.Datetime(readonly=True)

    signature = fields.Image(max_width=1024, max_height=1024, copy=False, attachment=True)
    signed_by = fields.Char(copy=False)
    signed_by_role = fields.Char(string='Role', copy=False)
    sign_channel = fields.Selection(SIGN_CHANNELS, default='on_site', copy=False)
    signed_copy = fields.Binary(string='Signed Copy', attachment=True, copy=False,
                                help='Scan or photo of the printed delivery note signed by the client.')
    signed_copy_name = fields.Char(copy=False)
    client_state = fields.Selection(CLIENT_STATES, default='na', copy=False, tracking=True)
    client_signature = fields.Image(max_width=1024, max_height=1024, copy=False, attachment=True)
    client_signed_by = fields.Char(copy=False)
    client_signed_at = fields.Datetime(copy=False, readonly=True)
    client_comment = fields.Text(copy=False)

    temperature_ids = fields.One2many('ecs.temperature.log', 'note_id', string='Temperatures')
    temp_status = fields.Selection([('pending', 'Not read'), ('ok', 'All within limits'), ('fail', 'Out of range')],
                                   compute='_compute_temp_status', store=True, string='Temperatures')
    photo_ids = fields.Many2many('ir.attachment', 'ecs_delivery_note_photo_rel', 'note_id', 'attachment_id',
                                 string='Photos')
    adjustment_ids = fields.One2many('ecs.delivery.adjustment', 'note_id', string='Adjustments')
    portal_link = fields.Char(compute='_compute_portal_link', string='Client Link')

    @api.onchange('mandate_id')
    def _onchange_mandate_id(self):
        mandate = self.mandate_id
        if mandate:
            self.update({
                'order_id': mandate.order_id.id, 'site_name': mandate.site_name, 'meal': mandate.meal,
                'date': mandate.date, 'window': mandate.window, 'planned_qty': mandate.qty,
                'delivered_qty': mandate.qty,
            })

    @api.onchange('order_id')
    def _onchange_order_id(self):
        """An order with one delivery point fills it in; the mandate must belong to the order."""
        if self.mandate_id and self.mandate_id.order_id != self.order_id:
            self.mandate_id = False
        sites = set(self.order_id.ecs_baseline_ids.mapped('site_name'))
        if self.order_id and not self.site_name and len(sites) == 1:
            self.site_name = sites.pop()

    @api.depends('delivered_qty', 'rejected_qty')
    def _compute_accepted_qty(self):
        for note in self:
            note.accepted_qty = note.delivered_qty - note.rejected_qty

    @api.depends('temperature_ids.status')
    def _compute_temp_status(self):
        for note in self:
            statuses = set(note.temperature_ids.mapped('status'))
            note.temp_status = 'fail' if 'fail' in statuses else 'ok' if statuses == {'ok'} else 'pending'

    def _compute_access_url(self):
        super()._compute_access_url()
        for note in self:
            note.access_url = '/my/ecs/notes/%s' % note.id

    def _compute_portal_link(self):
        base = self.env['ir.config_parameter'].sudo().get_param('web.base.url')
        for note in self:
            note.portal_link = note.id and base + note.get_portal_url() or False

    @api.constrains('delivered_qty', 'rejected_qty')
    def _check_qty(self):
        for note in self:
            if note.delivered_qty < 0 or note.rejected_qty < 0:
                raise UserError(_('Quantities cannot be negative.'))
            if note.rejected_qty > note.delivered_qty:
                raise UserError(_('You cannot reject more meals than were delivered.'))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('ecs.delivery.note') or _('New')
        Mandate = self.env['ecs.mandate']
        for vals in vals_list:
            if vals.get('mandate_id') and not vals.get('planned_qty'):
                mandate = Mandate.browse(vals['mandate_id'])
                vals['planned_qty'] = mandate.qty
                if not vals.get('delivered_qty'):
                    vals['delivered_qty'] = mandate.qty
        notes = super().create(vals_list)
        for note in notes:
            if note.mandate_id:
                note.mandate_id.delivery_note_id = note
            note._ecs_seed_temperatures()
        return notes

    def write(self, vals):
        old = {note.id: note.mandate_id for note in self} if 'mandate_id' in vals else {}
        res = super().write(vals)
        for note in self.filtered(lambda n: n.id in old):
            if old[note.id] and old[note.id] != note.mandate_id:
                old[note.id].delivery_note_id = False
            if note.mandate_id:
                note.mandate_id.delivery_note_id = note
        return res

    def _ecs_seed_temperatures(self):
        """One reading line per dish on the day's plan for this meal."""
        self.ensure_one()
        plan = self.mandate_id.plan_id or self.env['ecs.production.plan'].search([
            ('company_id', '=', self.company_id.id), ('date', '=', self.date)], limit=1)
        lines = plan.line_ids.filtered(lambda l: l.meal == self.meal and l.dish_id)
        vals = [{'note_id': self.id, 'item': line.name,
                 'check_type': 'cold' if line.hold_type == 'cold' else 'hot'} for line in lines]
        if not vals:
            vals = [{'note_id': self.id, 'item': _('Hot food'), 'check_type': 'hot'},
                    {'note_id': self.id, 'item': _('Cold food'), 'check_type': 'cold'}]
        self.env['ecs.temperature.log'].create(vals)

    # ------------------------------------------------------------------ steps
    def _ecs_step(self, allowed, state, stamp):
        for note in self:
            if note.state not in allowed:
                raise UserError(_('%(note)s is %(state)s.', note=note.name,
                                  state=dict(NOTE_STATES)[note.state]))
            note.write({'state': state, stamp: fields.Datetime.now()})
        return True

    def action_pack(self):
        return self._ecs_step(('draft',), 'packed', 'packed_at')

    def action_dispatch(self):
        for note in self:
            missing = note.temperature_ids.filtered(lambda l: not l.has_reading)
            if missing:
                raise UserError(_('Record the dispatch temperature of: %s', ', '.join(missing.mapped('item'))))
        return self._ecs_step(('draft', 'packed'), 'dispatched', 'dispatched_at')

    def action_arrive(self):
        res = self._ecs_step(('dispatched',), 'arrived', 'arrived_at')
        self.mapped('mandate_id').with_context(ecs_mandate_system=True).write({'state': 'delivered'})
        return res

    def _ecs_check_before_sign(self):
        self.ensure_one()
        if self.state not in ('arrived', 'dispatched'):
            raise UserError(_('Mark the delivery as dispatched or arrived before signing.'))
        missing = self.temperature_ids.filtered(lambda l: not l.has_arrival)
        if missing:
            raise UserError(_('Record the arrival temperature of: %s', ', '.join(missing.mapped('item'))))
        if self.rejected_qty and not self.rejection_reason_id:
            raise UserError(_('Give a reason for the rejected meals.'))

    def action_sign(self):
        for note in self:
            if note.sign_channel == 'link':
                raise UserError(_('The client signs this one from the link. Use "Send E-sign Link".'))
            note._ecs_check_before_sign()
            if not note.signed_by:
                raise UserError(_('Enter the name of the person signing.'))
            if note.sign_channel == 'paper' and not note.signed_copy:
                raise UserError(_('Upload the signed paper copy first.'))
            if note.sign_channel != 'paper' and not note.signature:
                raise UserError(_('The signature is required.'))
            note._ecs_finish_sign(client_confirmed=note.sign_channel in ('on_site', 'paper'))
        return True

    def _ecs_finish_sign(self, client_confirmed):
        self.ensure_one()
        if self.env.context.get('ecs_link_sign'):
            self._ecs_check_before_sign()
        now = fields.Datetime.now()
        self.write({
            'state': 'signed',
            'signed_at': now,
            'arrived_at': self.arrived_at or now,
            'client_state': 'confirmed' if client_confirmed else 'awaiting',
        })
        if self.mandate_id:
            self.mandate_id.with_context(ecs_mandate_system=True).write({'state': 'signed'})
        if self.rejected_qty and self.rejection_action in ('replace', 'back_order') and not self.replacement_ids:
            self._ecs_create_replacement()
        if self.rejected_qty and self.rejection_billable:
            self.message_post(body=_('%s rejected meal(s) remain billable (%s).',
                                     self.rejected_qty, self.rejection_reason_id.name or '-'))
        elif self.rejected_qty:
            self.env['ecs.delivery.adjustment'].sudo().create({
                'note_id': self.id,
                'order_id': self.order_id.id,
                'company_id': self.company_id.id,
                'date': self.date,
                'meal': self.meal,
                'site_name': self.site_name,
                'adj_type': 'rejection',
                'qty': -self.rejected_qty,
                'reason': self.rejection_reason_id.name + (
                    ' — %s' % self.rejection_note if self.rejection_note else ''),
                'state': 'approved' if client_confirmed else 'pending',
                'channel': 'delivery_note',
                'decided_by': self.signed_by if client_confirmed else False,
                'decided_at': now if client_confirmed else False,
            })
        self.message_post(body=_(
            '%(qty)s %(meal)s meals accepted, %(rej)s rejected. Signed by %(who)s%(role)s (%(channel)s).',
            qty=self.accepted_qty, meal=dict(ecs_meals(self.env))[self.meal].lower(), rej=self.rejected_qty,
            who=self.signed_by, role=' — %s' % self.signed_by_role if self.signed_by_role else '',
            channel=dict(SIGN_CHANNELS)[self.sign_channel]))
        if not client_confirmed:
            self._ecs_request_client_confirmation()
        self.order_id._ecs_sync_delivered()

    def _ecs_request_client_confirmation(self):
        for note in self:
            note._portal_ensure_token()
            partners = note.order_id.partner_id
            note.message_post(
                body=Markup(_('Please confirm delivery %(name)s (%(qty)s meals accepted) or raise a dispute: '
                              '<a href="%(url)s">open the delivery note</a>.')) % {
                    'name': note.name, 'qty': note.accepted_qty, 'url': note.portal_link},
                partner_ids=partners.ids, subtype_xmlid='mail.mt_comment', message_type='comment')

    def action_send_sign_link(self):
        """The client signs remotely: the link opens the note with a signature box."""
        for note in self:
            if note.state not in ('dispatched', 'arrived'):
                raise UserError(_('Send the e-sign link once the delivery is dispatched or at site.'))
            note.sign_channel = 'link'
            note._portal_ensure_token()
            note.message_post(
                body=Markup(_('Please check and sign delivery %(name)s (%(qty)s %(meal)s meals): '
                              '<a href="%(url)s">sign the delivery note</a>.')) % {
                    'name': note.name, 'qty': note.accepted_qty,
                    'meal': dict(ecs_meals(self.env))[note.meal].lower(), 'url': note.portal_link},
                partner_ids=note.order_id.partner_id.ids, subtype_xmlid='mail.mt_comment', message_type='comment')
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'type': 'success', 'message': _('E-sign link sent to the client. You can also copy '
                                                           'it from the Client Link field.')}}

    def _ecs_client_sign_link(self, name, signature):
        """Client signs the delivery itself from the link."""
        self.ensure_one()
        if self.rejected_qty and not self.rejection_reason_id:
            raise UserError(_('A reason is needed for the rejected meals.'))
        self.write({'signed_by': name, 'signature': signature, 'sign_channel': 'link'})
        self.with_context(ecs_link_sign=True)._ecs_finish_sign(client_confirmed=True)

    def action_print(self):
        return self.env.ref('esglobal_ecs_delivery.action_report_delivery_note').report_action(self)

    def action_view_order(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'sale.order', 'res_id': self.order_id.id,
                'views': [(False, 'form')]}

    def action_cancel(self):
        if self.filtered(lambda n: n.state == 'signed'):
            raise UserError(_('A signed delivery note cannot be cancelled.'))
        self.write({'state': 'cancelled'})
        self.mapped('mandate_id').write({'delivery_note_id': False})
        return True

    def action_reset_draft(self):
        self.filtered(lambda n: n.state == 'cancelled').write({'state': 'draft'})
        return True

    # ------------------------------------------------------------------ client portal
    def _ecs_client_confirm(self, name, signature=None, comment=None):
        self.ensure_one()
        self.write({
            'client_state': 'confirmed',
            'client_signed_by': name,
            'client_signature': signature,
            'client_signed_at': fields.Datetime.now(),
            'client_comment': comment,
        })
        self.adjustment_ids.filtered(lambda a: a.state == 'pending')._ecs_decide('approved', name, 'portal')
        self.message_post(body=_('Delivery confirmed by %s in the client portal.', name))
        self.order_id._ecs_sync_delivered()

    def _ecs_client_dispute(self, name, comment):
        self.ensure_one()
        self.write({'client_state': 'disputed', 'client_signed_by': name, 'client_comment': comment,
                    'client_signed_at': fields.Datetime.now()})
        body = _('Delivery disputed by %(who)s: %(why)s', who=name, why=comment)
        self.message_post(body=body)
        manager = self.company_id.ecs_ops_manager_id
        if manager:
            self.activity_schedule('mail.mail_activity_data_todo', user_id=manager.id,
                                   summary=_('Client dispute on %s', self.name), note=body)

    @api.onchange('rejection_reason_id')
    def _onchange_rejection_reason_billing(self):
        if self.rejection_reason_id:
            self.rejection_billable = self.rejection_reason_id.billable
            self.rejection_action = self.rejection_reason_id.default_action

    def _ecs_create_replacement(self):
        self.ensure_one()
        day = self.date + timedelta(days=1) if self.rejection_action == 'back_order' else self.date
        replacement = self.sudo().copy({
            'date': day, 'planned_qty': self.rejected_qty, 'delivered_qty': self.rejected_qty,
            'rejected_qty': 0, 'rejection_reason_id': False, 'rejection_note': False,
            'rejection_action': 'none', 'rejection_billable': False, 'state': 'draft',
            'replacement_of_id': self.id, 'mandate_id': False,
            'packed_at': False, 'dispatched_at': False, 'arrived_at': False, 'signed_at': False,
        })
        self.message_post(body=_('%(kind)s %(name)s raised for %(qty)s meal(s) on %(day)s.',
                                 kind=_('Replacement') if self.rejection_action == 'replace' else _('Back-order'),
                                 name=replacement.name, qty=self.rejected_qty, day=day))
        return replacement

    def action_ecs_create_replacement(self):
        for note in self:
            if not note.rejected_qty:
                raise UserError(_('Nothing was rejected on %s.', note.name))
            if note.rejection_action == 'none':
                note.rejection_action = 'replace'
            note._ecs_create_replacement()
        return True
