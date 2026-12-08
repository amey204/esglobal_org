"""Driver page for a trip: works offline (actions are queued in the phone and sent when back online)."""
import secrets

from odoo import fields, http
from odoo.http import request


class EcsDriverPage(http.Controller):

    def _trip(self, trip_id, token):
        trip = request.env['ecs.trip'].sudo().browse(trip_id).exists()
        if not trip or not token or not trip.driver_token or not secrets.compare_digest(trip.driver_token, token):
            return None
        return trip

    @http.route('/ecs/driver/<int:trip_id>', type='http', auth='public', csrf=False)
    def ecs_driver_page(self, trip_id, token=None, **kw):
        trip = self._trip(trip_id, token)
        if not trip:
            return request.not_found()
        return request.render('esglobal_ecs_delivery.ecs_driver_page', {'trip': trip, 'token': token})

    @http.route('/ecs/driver/<int:trip_id>/sync', type='jsonrpc', auth='public', csrf=False)
    def ecs_driver_sync(self, trip_id, token=None, events=None, **kw):
        trip = self._trip(trip_id, token)
        if not trip:
            return {'ok': False, 'error': 'invalid link'}
        done = 0
        for event in events or []:
            try:
                at = fields.Datetime.to_datetime((event.get('at') or '').replace('T', ' ')[:19]) or fields.Datetime.now()
            except ValueError:
                at = fields.Datetime.now()
            kind = event.get('type')
            if kind in ('arrive', 'done', 'skip'):
                stop = trip.stop_ids.filtered(lambda s: s.id == int(event.get('stop_id') or 0))
                if not stop:
                    continue
                if kind == 'arrive' and stop.state == 'todo':
                    stop.write({'state': 'arrived', 'arrived_at': at})
                    notes = stop._ecs_notes() if hasattr(stop, '_ecs_notes') else stop.delivery_note_id
                    for note in notes.filtered(lambda n: n.state == 'dispatched'):
                        note.action_arrive()
                        note.arrived_at = at
                elif kind == 'done' and stop.state in ('todo', 'arrived'):
                    stop.action_done()
                    stop.left_at = at
                elif kind == 'skip' and stop.state == 'todo':
                    stop.action_skip()
                done += 1
            elif kind == 'temp':
                line = request.env['ecs.temperature.log'].sudo().browse(int(event.get('line_id') or 0)).exists()
                notes = trip.stop_ids.mapped('delivery_note_ids') | trip.stop_ids.mapped('delivery_note_id')
                if line and line.note_id in notes:
                    line.write({'arrival_reading': float(event.get('value') or 0), 'has_arrival': True})
                    done += 1
            elif kind == 'start' and trip.state in ('planned', 'loading'):
                trip.action_start()
                done += 1
        if done:
            trip.message_post(body='Driver page: %s update(s) received.' % done)
        return {'ok': True, 'applied': done}


class EcsVisitPage(http.Controller):
    """Site-visit form for the visiting team's phone: works offline, syncs when back online."""

    def _visit(self, visit_id, token):
        visit = request.env['ecs.site.visit'].sudo().browse(visit_id).exists()
        if not visit or not token or not visit.mobile_token or not secrets.compare_digest(visit.mobile_token, token):
            return None
        return visit

    @http.route('/ecs/visit/<int:visit_id>', type='http', auth='public', csrf=False)
    def ecs_visit_page(self, visit_id, token=None, **kw):
        visit = self._visit(visit_id, token)
        if not visit:
            return request.not_found()
        return request.render('esglobal_ecs_delivery.ecs_visit_page', {'visit': visit, 'token': token})

    @http.route('/ecs/visit/<int:visit_id>/sync', type='jsonrpc', auth='public', csrf=False)
    def ecs_visit_sync(self, visit_id, token=None, events=None, **kw):
        visit = self._visit(visit_id, token)
        if not visit:
            return {'ok': False}
        applied = 0
        for event in events or []:
            if event.get('type') == 'save':
                vals = {'feedback': (event.get('feedback') or '').strip() or visit.feedback,
                        'findings_open': bool(event.get('followup'))}
                if event.get('rating') in ('1', '2', '3', '4', '5'):
                    vals['rating'] = event['rating']
                visit.write(vals)
                applied += 1
            elif event.get('type') == 'done' and visit.state == 'planned':
                if visit.feedback:
                    visit.action_done()
                    applied += 1
        return {'ok': True, 'applied': applied, 'state': visit.state}
