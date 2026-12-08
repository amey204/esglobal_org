from odoo import _, api, fields, models

from .common import CHECK_TYPES


class EcsTemperatureLog(models.Model):
    """A probe reading at production, or at dispatch and arrival on a delivery."""
    _name = 'ecs.temperature.log'
    _description = 'Food Temperature Reading'
    _order = 'sequence, id'

    sequence = fields.Integer(default=10)
    plan_id = fields.Many2one('ecs.production.plan', ondelete='cascade', index=True)
    note_id = fields.Many2one('ecs.delivery.note', ondelete='cascade', index=True)
    company_id = fields.Many2one('res.company', compute='_compute_company_id', store=True)
    item = fields.Char(required=True)
    check_type = fields.Selection(CHECK_TYPES, required=True, default='hot')
    limit = fields.Float(string='Limit (°C)', compute='_compute_limit')
    reading = fields.Float(string='Reading (°C)', help='Production, or dispatch on a delivery note.')
    arrival_reading = fields.Float(string='At Arrival (°C)')
    has_reading = fields.Boolean(string='Dispatch Recorded')
    has_arrival = fields.Boolean(string='Arrival Recorded')
    passed = fields.Boolean(compute='_compute_passed', store=True)
    status = fields.Selection(
        [('pending', 'Not read'), ('ok', 'Within limit'), ('fail', 'Out of range')],
        compute='_compute_passed', store=True)
    recorded_at = fields.Datetime(default=fields.Datetime.now)
    recorded_by_id = fields.Many2one('res.users', default=lambda self: self.env.user)
    corrective_action = fields.Char()
    alert_sent = fields.Boolean(readonly=True, copy=False)

    @api.depends('plan_id.company_id', 'note_id.company_id')
    def _compute_company_id(self):
        for log in self:
            log.company_id = log.plan_id.company_id or log.note_id.company_id

    @api.depends('check_type', 'company_id')
    def _compute_limit(self):
        for log in self:
            company = log.company_id or self.env.company
            log.limit = {'cook': company.ecs_cook_min, 'hot': company.ecs_hot_min,
                         'cold': company.ecs_cold_max}.get(log.check_type, 0.0)

    def _within(self, value):
        self.ensure_one()
        return value <= self.limit if self.check_type == 'cold' else value >= self.limit

    @api.depends('check_type', 'reading', 'arrival_reading', 'has_reading', 'has_arrival', 'company_id')
    def _compute_passed(self):
        for log in self:
            values = []
            if log.has_reading:
                values.append(log.reading)
            if log.has_arrival:
                values.append(log.arrival_reading)
            if not values:
                log.passed, log.status = False, 'pending'
                continue
            ok = all(log._within(value) for value in values)
            log.passed, log.status = ok, 'ok' if ok else 'fail'

    @api.onchange('reading')
    def _onchange_reading(self):
        if self.reading:
            self.has_reading = True

    @api.onchange('arrival_reading')
    def _onchange_arrival_reading(self):
        if self.arrival_reading:
            self.has_arrival = True

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('reading'):
                vals.setdefault('has_reading', True)
            if vals.get('arrival_reading'):
                vals.setdefault('has_arrival', True)
        logs = super().create(vals_list)
        logs._ecs_alert()
        return logs

    def write(self, vals):
        if vals.get('reading'):
            vals.setdefault('has_reading', True)
        if vals.get('arrival_reading'):
            vals.setdefault('has_arrival', True)
        res = super().write(vals)
        if {'reading', 'arrival_reading', 'has_reading', 'has_arrival', 'check_type'} & set(vals):
            self._ecs_alert()
        return res

    def _ecs_alert(self):
        """Out-of-range readings notify the operations manager once."""
        for log in self.filtered(lambda l: l.status == 'fail' and not l.alert_sent):
            parent = log.note_id or log.plan_id
            if not parent:
                continue
            body = _('Temperature out of range: %(item)s (%(kind)s, limit %(limit)s °C) read %(value)s °C.',
                     item=log.item, kind=dict(CHECK_TYPES).get(log.check_type), limit=log.limit,
                     value=log.arrival_reading if log.has_arrival and not log._within(log.arrival_reading)
                     else log.reading)
            parent.message_post(body=body, subtype_xmlid='mail.mt_note')
            manager = parent.company_id.ecs_ops_manager_id
            if manager:
                parent.activity_schedule(
                    'mail.mail_activity_data_todo', user_id=manager.id,
                    summary=_('Temperature alert: %s', log.item), note=body)
            log.sudo().alert_sent = True
