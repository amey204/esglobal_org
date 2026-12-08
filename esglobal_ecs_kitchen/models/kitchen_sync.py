"""What a kitchen device downloads, and how the entries it sends are applied."""
import base64
import json
import logging
from datetime import datetime, timedelta

import pytz

from odoo import SUPERUSER_ID, _, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

TEMP_FOR_HOLD = {'hot': 'hot', 'cold': 'cold'}


class EcsKitchenDeviceSync(models.Model):
    _inherit = 'ecs.kitchen.device'

    # ------------------------------------------------------------------ helpers
    def _ecs_env(self):
        """Work as the system in the kitchen's company: the device has no Odoo user."""
        self.ensure_one()
        company = self.kitchen_id.company_id
        return self.env(user=SUPERUSER_ID, context=dict(self.env.context, allowed_company_ids=[company.id],
                                                        tz=self.env.user.tz or 'Asia/Dubai'))

    def _ecs_today(self):
        tz = pytz.timezone(self.kitchen_id.company_id.partner_id.tz or self.env.user.tz or 'Asia/Dubai')
        return datetime.now(pytz.utc).astimezone(tz).date()

    def _ecs_plans(self, env):
        today = self._ecs_today()
        return env['ecs.production.plan'].search([
            ('kitchen_id', '=', self.kitchen_id.id), ('state', 'in', ('released', 'done')),
            ('date', '>=', today - timedelta(days=1)), ('date', '<=', today + timedelta(days=1))], order='date')

    # ------------------------------------------------------------------ download
    def _ecs_snapshot(self):
        self.ensure_one()
        env = self._ecs_env()
        device = self.with_env(env)
        meal_labels = dict(env['ecs.production.plan.line']._fields['meal']._description_selection(env))
        hold_labels = dict(env['ecs.production.plan.line']._fields['hold_type']._description_selection(env))
        today = self._ecs_today()
        company = self.kitchen_id.company_id
        days = []
        for plan in device._ecs_plans(env):
            meals = []
            for meal in sorted(set(plan.line_ids.mapped('meal')),
                               key=lambda m: min(plan.line_ids.filtered(lambda l: l.meal == m).mapped('meal_sequence'))):
                lines = []
                for line in plan.line_ids.filtered(lambda l: l.meal == meal and l.plan_qty):
                    mo = line.production_id
                    lines.append({
                        'id': line.id, 'dish': line.dish_id.name or '', 'mandate': line.mandate_qty,
                        'to_cook': line.plan_qty, 'pans': line.pans, 'per_pan': line.portions_per_pan,
                        'pan_size': line.pan_size or '', 'hold': line.hold_type or '',
                        'hold_label': hold_labels.get(line.hold_type, ''), 'sites': line.sites or '',
                        'mo': mo and {
                            'id': mo.id, 'name': mo.name, 'state': mo.state, 'qty': mo.product_qty,
                            'produced': mo.qty_produced, 'product_id': mo.product_id.id,
                            'uom': mo.product_uom_id.name,
                            'booked_by': mo.ecs_booked_by_id.name or '',
                            'wasted': sum(mo.ecs_wastage_ids.filtered(lambda w: w.state == 'done').mapped('quantity')),
                            'components': [{
                                'id': move.id, 'product_id': move.product_id.id, 'name': move.product_id.name,
                                'uom': move.product_uom.name, 'recipe': round(move.ecs_recipe_qty or move.product_uom_qty, 3),
                                'yield': move.ecs_yield_pct or 100.0, 'to_consume': round(move.product_uom_qty, 3),
                                'consumed': round(move.quantity, 3) if move.picked or move.state == 'done' else None,
                            } for move in mo.move_raw_ids.filtered(lambda m: m.state != 'cancel')],
                        } or None,
                    })
                if lines:
                    meals.append({'meal': meal, 'label': meal_labels.get(meal, meal), 'lines': lines})
            days.append({
                'date': fields.Date.to_string(plan.date),
                'label': _('Today') if plan.date == today else (
                    _('Tomorrow') if plan.date == today + timedelta(days=1) else _('Yesterday')),
                'plan': {'id': plan.id, 'name': plan.name, 'state': plan.state, 'meals': meals,
                         'total': sum(l['to_cook'] for m in meals for l in m['lines'])},
                'temps': [{'id': t.id, 'item': t.item, 'check_type': t.check_type, 'limit': t.limit,
                           'reading': t.reading if t.has_reading else None, 'status': t.status,
                           'by': t.employee_id.name or ''} for t in plan.temperature_ids.filtered(lambda t: not t.note_id)],
                'hygiene': [{'id': h.id, 'name': h.name, 'done': h.done, 'by': h.employee_id.name or ''}
                            for h in plan.hygiene_ids],
            })
        return {
            'kitchen': {'id': self.kitchen_id.id, 'name': self.kitchen_id.display_name},
            'device': {'name': self.name, 'salt': self.salt},
            'server_time': fields.Datetime.to_string(fields.Datetime.now()),
            'cooks': [{'id': e.id, 'name': e.name, 'job': e.job_title or '', 'proof': self._ecs_pin_proof(e)}
                      for e in self._ecs_team()],
            'reasons': [{'id': r.id, 'name': r.name, 'stage': r.stage}
                        for r in env['ecs.wastage.reason'].search([])],
            'check_types': [{'id': k, 'name': v, 'cold': k == 'cold', 'limit': {
                                'cook': company.ecs_cook_min, 'hot': company.ecs_hot_min,
                                'cold': company.ecs_cold_max}.get(k, 0.0)}
                            for k, v in env['ecs.temperature.log']._fields['check_type']._description_selection(env)],
            'requisition_tolerance': company.ecs_requisition_tolerance if 'ecs_requisition_tolerance' in company._fields else 2.0,
            'days': days,
        }

    # ------------------------------------------------------------------ upload
    def _ecs_apply_events(self, events):
        self.ensure_one()
        env = self._ecs_env()
        Event = env['ecs.kitchen.event']
        team = {e.id: e for e in self._ecs_team()}
        plans = self.with_env(env)._ecs_plans(env)
        results = []
        for raw in sorted(events or [], key=lambda e: e.get('at') or ''):
            uuid = str(raw.get('uuid') or '')[:64]
            if not uuid:
                continue
            done = Event.search([('uuid', '=', uuid)], limit=1)
            if done:
                results.append({'uuid': uuid, 'ok': done.state == 'done', 'message': done.message or '', 'dup': True})
                continue
            cook = team.get(int(raw.get('cook_id') or 0))
            happened = self._ecs_parse_time(raw.get('at'))
            vals = {'uuid': uuid, 'device_id': self.id, 'kitchen_id': self.kitchen_id.id,
                    'employee_id': cook.id if cook else False, 'kind': raw.get('kind'),
                    'happened_at': happened, 'offline': bool(raw.get('offline')),
                    'payload': json.dumps({k: v for k, v in (raw.get('data') or {}).items() if k != 'photo'})[:4000]}
            try:
                if raw.get('kind') not in ('book', 'waste', 'temp', 'hygiene', 'requisition'):
                    raise UserError(_('Unknown entry type.'))
                if not cook or raw.get('proof') != self._ecs_pin_proof(cook):
                    raise UserError(_('The cook or PIN is not valid for this kitchen any more.'))
                with env.cr.savepoint():
                    record, summary = getattr(self.with_env(env), '_ecs_do_%s' % raw['kind'])(
                        raw.get('data') or {}, cook, happened, plans)
                vals.update(state='done', summary=summary, res_model=record._name, res_id=record.id,
                            message=_('Applied'))
            except (UserError, ValueError, KeyError, TypeError) as error:
                message = error.args[0] if getattr(error, 'args', None) else str(error)
                vals.update(state='error', message=str(message)[:250],
                            summary=_('%(kind)s refused', kind=raw.get('kind') or '?'))
            except Exception as error:  # noqa: BLE001 - one bad entry must not block the queue
                _logger.exception('Kitchen entry %s failed', uuid)
                vals.update(state='error', message=_('Could not apply: %s', str(error)[:200]),
                            summary=_('%(kind)s refused', kind=raw.get('kind') or '?'))
            Event.create(vals)
            results.append({'uuid': uuid, 'ok': vals['state'] == 'done', 'message': vals['message']})
        self.sudo().last_sync = fields.Datetime.now()
        return results

    @staticmethod
    def _ecs_parse_time(value):
        try:
            stamp = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
            if stamp.tzinfo:
                stamp = stamp.astimezone(pytz.utc).replace(tzinfo=None)
            return min(stamp, fields.Datetime.now())
        except (TypeError, ValueError):
            return fields.Datetime.now()

    def _ecs_mo(self, data, plans):
        mo = self.env['mrp.production'].browse(int(data.get('mo_id') or 0)).exists()
        if not mo or mo not in plans.production_ids:
            raise UserError(_('This dish is not on a plan released to this kitchen.'))
        return mo

    def _ecs_do_book(self, data, cook, happened, plans):
        mo = self._ecs_mo(data, plans)
        if mo.state == 'done':
            raise UserError(_('%s was already booked.', mo.name))
        if mo.state == 'cancel':
            raise UserError(_('%s was cancelled by planning.', mo.name))
        if mo.state == 'draft':
            mo.action_confirm()
        used = {int(k): float(v) for k, v in (data.get('consumed') or {}).items() if v not in (None, '')}
        for move in mo.move_raw_ids.filtered(lambda m: m.state not in ('done', 'cancel')):
            if move.id in used and used[move.id] >= 0:
                move.quantity = used[move.id]
                move.picked = True
        produced = data.get('produced')
        planned = mo.product_qty
        vals = {}
        if produced not in (None, '') and float(produced) > 0:
            vals['ecs_produced_qty'] = float(produced)
        if data.get('shortfall_reason'):
            vals['ecs_shortfall_reason'] = str(data['shortfall_reason'])[:200]
        if vals:
            mo.write(vals)
        mo.action_ecs_record_production()
        mo.write({'ecs_booked_by_id': cook.id, 'ecs_booked_at': happened})
        short = planned - mo.qty_produced
        if short > 0.5:
            mo.message_post(body=_('%(cook)s produced %(p)s of %(q)s portions: %(short)s short (%(why)s).',
                                   cook=cook.name, p=mo.qty_produced, q=planned, short=short,
                                   why=mo.ecs_shortfall_reason or _('no reason given')))
            if data.get('need_cover'):
                manager = mo.ecs_kitchen_id.manager_id or mo.company_id.ecs_ops_manager_id or \
                    self.env.ref('base.user_admin')
                mo.activity_schedule('mail.mail_activity_data_todo', user_id=manager.id,
                                     summary=_('Cover the shortfall: %(n)s portions of %(dish)s', n=short,
                                               dish=mo.product_id.name),
                                     note=_('The kitchen asks a nearby kitchen to cook the missing portions. Use '
                                            '"Cover from another kitchen" on this MO.'))
        mo.message_post(body=_('Booked from the kitchen screen by %(cook)s at %(at)s.',
                               cook=cook.name, at=fields.Datetime.to_string(happened)))
        return mo, _('%(mo)s booked: %(qty)s %(dish)s', mo=mo.name, qty=mo.qty_produced, dish=mo.product_id.name)

    def _ecs_do_waste(self, data, cook, happened, plans):
        mo = self._ecs_mo(data, plans)
        kind = 'food' if data.get('kind') == 'food' else 'ingredient'
        product = self.env['product.product'].browse(int(data.get('product_id') or 0)).exists()
        allowed = mo.product_id if kind == 'food' else mo.move_raw_ids.product_id
        if product not in allowed:
            raise UserError(_('Pick an item of this dish.'))
        qty = float(data.get('qty') or 0)
        if qty <= 0:
            raise UserError(_('Enter the quantity wasted.'))
        reason = self.env['ecs.wastage.reason'].browse(int(data.get('reason_id') or 0)).exists()
        if not reason:
            raise UserError(_('Pick a reason.'))
        vals = {'production_id': mo.id, 'kind': kind, 'product_id': product.id, 'quantity': qty,
                'reason_id': reason.id, 'note': (data.get('note') or '')[:200],
                'date': happened, 'employee_id': cook.id}
        photo = data.get('photo')
        if photo and isinstance(photo, str) and ',' in photo:
            vals['photo'] = photo.split(',', 1)[1]
        waste = self.env['ecs.production.wastage'].create(vals)
        waste.action_record()
        return waste, _('Wastage %(qty)s %(uom)s %(item)s (%(reason)s)', qty=qty, uom=waste.uom_id.name,
                        item=product.name, reason=waste.reason_id.name)

    def _ecs_do_temp(self, data, cook, happened, plans):
        reading = float(data.get('reading'))
        log = self.env['ecs.temperature.log'].browse(int(data.get('log_id') or 0)).exists()
        if log:
            if log.plan_id not in plans:
                raise UserError(_('This check is not on a plan released to this kitchen.'))
        else:
            plan = plans.filtered(lambda p: p.id == int(data.get('plan_id') or 0))
            if not plan:
                raise UserError(_('This plan is not released to this kitchen.'))
            log = self.env['ecs.temperature.log'].create({
                'plan_id': plan.id, 'item': (data.get('item') or _('Dish'))[:120],
                'check_type': data.get('check_type') or 'cook'})
        log.write({'reading': reading, 'has_reading': True, 'recorded_at': happened, 'employee_id': cook.id,
                   'corrective_action': (data.get('corrective') or log.corrective_action or '')[:200] or False})
        return log, _('%(item)s %(reading).1f °C (%(status)s)', item=log.item, reading=reading,
                      status=dict(log._fields['status']._description_selection(self.env)).get(log.status, ''))

    def _ecs_do_requisition(self, data, cook, happened, plans):
        plan = self.env['ecs.production.plan'].browse(int(data.get('plan_id') or 0)).exists()
        if not plan or plan not in plans:
            raise UserError(_('This plan is not released to this kitchen.'))
        req = self.env['ecs.kitchen.requisition'].sudo()._ecs_from_kitchen(plan, data.get('lines') or [], cook.name)
        return req, _('%(req)s sent to the store (%(state)s)', req=req.name,
                      state=dict(req._fields['state']._description_selection(self.env)).get(req.state))

    def _ecs_do_hygiene(self, data, cook, happened, plans):
        check = self.env['ecs.hygiene.check'].browse(int(data.get('check_id') or 0)).exists()
        if not check or check.plan_id not in plans:
            raise UserError(_('This check is not on a plan released to this kitchen.'))
        check.write({'done': bool(data.get('done', True)), 'employee_id': cook.id})
        if check.done:
            check.sudo().write({'done_at': happened})
        return check, _('Hygiene: %s', check.name)
