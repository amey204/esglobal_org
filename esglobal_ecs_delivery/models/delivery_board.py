"""Data for the Delivery Board client action: a day's deliveries by stage."""
from datetime import timedelta

from odoo import _, api, fields, models

from .common import ECS_MEALS, ECS_MEAL_ORDER, local_today, ecs_meals, ecs_meal_order, ecs_meal_selection

COLUMNS = [
    ('todo', 'To pack', ('draft',)),
    ('packed', 'Packed', ('packed',)),
    ('road', 'On the road', ('dispatched',)),
    ('site', 'At site', ('arrived',)),
    ('signed', 'Signed', ('signed',)),
]
NEXT_STEP = {
    'draft': ('action_pack', 'Packed'),
    'packed': ('action_dispatch', 'Dispatch'),
    'dispatched': ('action_arrive', 'Arrived'),
}


class EcsDeliveryNoteBoard(models.Model):
    _inherit = 'ecs.delivery.note'

    @api.model
    def ecs_delivery_board_data(self, day=False, meal=False):
        company = self.env.company
        today = local_today(company)
        day = fields.Date.to_date(day) if day else today
        domain = [('company_id', '=', company.id), ('date', '=', day), ('state', 'not in', ('cancelled', 'hold'))]
        if meal:
            domain.append(('meal', '=', meal))
        notes = self.search(domain)
        meals = dict(ecs_meals(self.env))
        mandates = self.env['ecs.mandate'].search([
            ('company_id', '=', company.id), ('date', '=', day), ('state', 'in', ('confirmed', 'planned')),
            ('delivery_note_id', '=', False)] + ([('meal', '=', meal)] if meal else []))

        def card(note):
            step = NEXT_STEP.get(note.state)
            return {
                'id': note.id, 'name': note.name,
                'client': note.partner_id.commercial_partner_id.name, 'site': note.site_name,
                'meal': meals.get(note.meal), 'window': note.window or '',
                'planned': note.planned_qty, 'delivered': note.delivered_qty,
                'rejected': note.rejected_qty, 'accepted': note.accepted_qty,
                'vehicle': note.vehicle_id.license_plate or note.vehicle_id.name or note.vehicle or '',
                'third_party': note.vehicle_third_party,
                'driver': (note.third_party_driver if note.vehicle_third_party else note.driver_id.name) or '',
                'temp': note.temp_status, 'client_state': note.client_state,
                'next_method': step[0] if step else False, 'next_label': step[1] if step else False,
                'needs_sign': note.state in ('dispatched', 'arrived'),
                'last_seen': fields.Datetime.context_timestamp(
                    note.with_context(tz=company.ecs_tz), note.last_seen).strftime('%H:%M')
                if note.last_seen and note.state in ('dispatched', 'arrived') else '',
                'map_url': note.last_map_url or '',
                'sort': (ecs_meal_order(self.env).get(note.meal, 99), note.window or '', note.name),
            }

        columns = []
        for key, label, states in COLUMNS:
            cards = sorted((card(n) for n in notes if n.state in states), key=lambda c: c['sort'])
            for c in cards:
                c.pop('sort')
            columns.append({'key': key, 'label': label, 'cards': cards, 'states': list(states),
                            'meals': sum(c['planned'] for c in cards)})
        signed = notes.filtered(lambda n: n.state == 'signed')
        return {
            'date': fields.Date.to_string(day), 'label': day.strftime('%A %d %b %Y'),
            'prev': fields.Date.to_string(day - timedelta(days=1)),
            'next': fields.Date.to_string(day + timedelta(days=1)),
            'today': fields.Date.to_string(today), 'company': company.name,
            'columns': columns,
            'unplanned': [{'id': m.id, 'client': m.partner_id.commercial_partner_id.name, 'site': m.site_name,
                           'meal': meals.get(m.meal), 'qty': m.qty, 'window': m.window or ''}
                          for m in mandates.sorted(lambda m: (m.meal_sequence, m.site_name))],
            'kpis': {
                'notes': len(notes), 'signed': len(signed),
                'road': len(notes.filtered(lambda n: n.state in ('dispatched', 'arrived'))),
                'alerts': len(notes.filtered(lambda n: n.temp_status == 'fail')),
                'awaiting': len(notes.filtered(lambda n: n.client_state in ('awaiting', 'disputed'))),
                'meals': sum(signed.mapped('accepted_qty')),
                'rejected': sum(notes.mapped('rejected_qty')),
            },
            'meals': [{'code': c, 'name': n} for c, n in ecs_meals(self.env)],
        }

    @api.model
    def ecs_board_step(self, note_id, method):
        note = self.browse(note_id)
        if method not in ('action_pack', 'action_dispatch', 'action_arrive'):
            return False
        getattr(note, method)()
        return True

    @api.model
    def ecs_board_create_notes(self, mandate_ids):
        mandates = self.env['ecs.mandate'].browse(mandate_ids)
        mandates.action_create_delivery_notes()
        return True
