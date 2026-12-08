"""Vessels / service assets with a physical tag number: where each one is (kitchen, client,
washing, repair), movements, and review-for-scrap of idle or damaged items."""
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError

VESSEL_TYPES = [
    ('hot_box', 'Hot box / insulated carrier'), ('gn_pan', 'Gastronorm pan'), ('container', 'Food container'),
    ('chafing', 'Chafing dish'), ('urn', 'Beverage urn / thermos'), ('trolley', 'Trolley'),
    ('crate', 'Crate'), ('equipment', 'Kitchen equipment'), ('other', 'Other'),
]
LOCATIONS = [
    ('kitchen', 'In kitchen'), ('client', 'At client'), ('transit', 'In transit'), ('washing', 'Washing'),
    ('repair', 'Under repair'), ('review', 'To review'), ('scrapped', 'Scrapped'),
]


class EcsVessel(models.Model):
    _name = 'ecs.vessel'
    _inherit = ['mail.thread']
    _description = 'Vessel / Service Asset'
    _order = 'tag_no'
    _rec_name = 'tag_no'

    tag_no = fields.Char(string='Tag No.', required=True, copy=False, tracking=True,
                         help='Number painted / engraved on the item.')
    paper_ref = fields.Char(string='Old / Paper Ref', help='Number used in the paper register, if different.')
    vessel_type = fields.Selection(VESSEL_TYPES, string='Type', required=True, default='hot_box')
    description = fields.Char()
    size = fields.Char(help='e.g. GN 1/1 65 mm, 40 L.')
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    kitchen_id = fields.Many2one('ecs.kitchen', string='Home Kitchen')
    location = fields.Selection(LOCATIONS, required=True, default='kitchen', tracking=True)
    partner_id = fields.Many2one('res.partner', string='At Client', tracking=True)
    site_name = fields.Char(string='Delivery Point')
    last_moved = fields.Datetime(readonly=True, default=fields.Datetime.now)
    idle_days = fields.Integer(compute='_compute_idle_days')
    purchase_date = fields.Date()
    value = fields.Monetary()
    currency_id = fields.Many2one(related='company_id.currency_id')
    condition = fields.Selection([('good', 'Good'), ('worn', 'Worn'), ('damaged', 'Damaged')], default='good',
                                 tracking=True)
    scrap_reason = fields.Char(tracking=True)
    active = fields.Boolean(default=True)
    move_ids = fields.One2many('ecs.vessel.move', 'vessel_id', string='Movements')

    _tag_unique = models.Constraint('UNIQUE(company_id, tag_no)', 'This tag number is already used.')

    def _compute_idle_days(self):
        now = fields.Datetime.now()
        for vessel in self:
            vessel.idle_days = (now - vessel.last_moved).days if vessel.last_moved else 0

    def _ecs_move(self, location, partner=False, site=False, trip=False, note=False):
        Move = self.env['ecs.vessel.move']
        for vessel in self:
            if vessel.location == 'scrapped':
                raise UserError(_('%s is scrapped.', vessel.tag_no))
            Move.create({'vessel_id': vessel.id, 'from_location': vessel.location, 'to_location': location,
                         'partner_id': (partner or vessel.partner_id).id if location == 'client' else False,
                         'site_name': site or False, 'trip_id': trip.id if trip else False, 'note': note})
            vessel.write({'location': location, 'last_moved': fields.Datetime.now(),
                          'partner_id': (partner or vessel.partner_id).id if location == 'client' else False,
                          'site_name': (site or vessel.site_name) if location == 'client' else False})
        return True

    def action_to_kitchen(self):
        return self._ecs_move('kitchen')

    def action_to_washing(self):
        return self._ecs_move('washing')

    def action_to_repair(self):
        return self._ecs_move('repair')

    def action_to_review(self):
        return self._ecs_move('review')

    def action_scrap(self):
        for vessel in self:
            if not vessel.scrap_reason:
                raise UserError(_('Enter the scrap reason for %s first.', vessel.tag_no))
        self._ecs_move('scrapped', note=self[:1].scrap_reason)
        self.write({'active': False})
        return True

    @api.model
    def _cron_flag_idle(self, days=90):
        idle = self.search([('location', 'in', ('kitchen', 'washing')),
                            ('last_moved', '<', fields.Datetime.subtract(fields.Datetime.now(), days=days))])
        idle.write({'location': 'review'})
        return True


class EcsVesselMove(models.Model):
    _name = 'ecs.vessel.move'
    _description = 'Vessel Movement'
    _order = 'date desc, id desc'

    vessel_id = fields.Many2one('ecs.vessel', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='vessel_id.company_id', store=True)
    date = fields.Datetime(default=fields.Datetime.now, required=True)
    from_location = fields.Selection(LOCATIONS)
    to_location = fields.Selection(LOCATIONS, required=True)
    partner_id = fields.Many2one('res.partner', string='Client')
    site_name = fields.Char(string='Delivery Point')
    trip_id = fields.Many2one('ecs.trip', string='Trip')
    user_id = fields.Many2one('res.users', default=lambda self: self.env.user, readonly=True)
    note = fields.Char()


class EcsDeliveryNoteVessels(models.Model):
    _inherit = 'ecs.delivery.note'

    vessel_ids = fields.Many2many('ecs.vessel', 'ecs_delivery_note_vessel_rel', 'note_id', 'vessel_id',
                                  string='Vessels Sent')
    vessels_returned = fields.Boolean(string='Vessels Collected', copy=False)

    def action_ecs_vessels_out(self):
        for note in self:
            note.vessel_ids.filtered(lambda v: v.location != 'client')._ecs_move(
                'client', partner=note.partner_id, site=note.site_name, note=note.name)
            note.message_post(body=_('%s vessel(s) left with the client.', len(note.vessel_ids)))
        return True

    def action_ecs_vessels_back(self):
        for note in self:
            note.vessel_ids.filtered(lambda v: v.location == 'client')._ecs_move('washing', note=note.name)
            note.vessels_returned = True
            note.message_post(body=Markup(_('%s vessel(s) collected and sent to washing.')) % len(note.vessel_ids))
        return True
