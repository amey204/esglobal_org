"""Site visits (industrial catering): enquiry visits, onboarding, recurring audits and client
visits, linked to the lead / quotation / order and shown on a kitchen calendar."""
from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError

VISIT_TYPES = [
    ('enquiry', 'Enquiry / requirement visit'),
    ('onboarding', 'Onboarding / mobilisation'),
    ('audit', 'Kitchen / hygiene audit'),
    ('client', 'Client visit'),
    ('sampling', 'Food sampling'),
    ('other', 'Other'),
]


class EcsSiteVisitType(models.Model):
    """Visit types master: who goes where and why."""
    _name = 'ecs.site.visit.type'
    _description = 'Visit Type'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    direction = fields.Selection([('outbound', 'We visit the client / site'),
                                  ('inbound', 'Client visits our kitchen / office')],
                                 required=True, default='outbound')
    team = fields.Selection([('sales', 'Sales'), ('operations', 'Operations'), ('production', 'Production'),
                             ('quality', 'Quality / HSE')], default='sales')
    duration = fields.Float(string='Usual Duration (h)', default=1.0)
    repeat_weeks = fields.Integer(string='Repeat every (weeks)', help='Default for recurring audits.')


class EcsSiteVisit(models.Model):
    _name = 'ecs.site.visit'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Site Visit'
    _order = 'start desc, id desc'

    name = fields.Char(default=lambda self: _('New'), readonly=True, copy=False)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    visit_type_id = fields.Many2one('ecs.site.visit.type', string='Visit Type', tracking=True)
    direction = fields.Selection(related='visit_type_id.direction', store=True)
    visit_type = fields.Selection(VISIT_TYPES, string='Category (old)')
    state = fields.Selection([('planned', 'Planned'), ('done', 'Completed'), ('cancelled', 'Cancelled')],
                             default='planned', required=True, tracking=True, index=True)
    partner_id = fields.Many2one('res.partner', string='Client', tracking=True)
    lead_id = fields.Many2one('crm.lead', string='Enquiry / Opportunity', index=True)
    order_id = fields.Many2one('sale.order', string='Quotation / Order', index=True)
    kitchen_id = fields.Many2one('ecs.kitchen', string='Kitchen')
    site_name = fields.Char(string='Location / Delivery Point')
    address = fields.Char()
    start = fields.Datetime(string='Visit Time', required=True, default=fields.Datetime.now, tracking=True)
    duration = fields.Float(string='Duration (h)', default=1.0)
    stop = fields.Datetime(compute='_compute_stop', store=True)
    user_id = fields.Many2one('res.users', string='Responsible', default=lambda self: self.env.user, tracking=True)
    visitor_ids = fields.Many2many('hr.employee', 'ecs_site_visit_employee_rel', 'visit_id', 'employee_id',
                                   string='Visited By')
    client_attendees = fields.Char(string='Client Attendees')
    team = fields.Selection([('sales', 'Sales'), ('operations', 'Operations'), ('production', 'Production'),
                             ('quality', 'Quality / HSE')], string='Team', default='sales')
    agenda = fields.Text()
    done_at = fields.Datetime(string='Completed At', readonly=True, copy=False)
    feedback = fields.Text(copy=False)
    rating = fields.Selection([('1', 'Poor'), ('2', 'Fair'), ('3', 'Good'), ('4', 'Very good'), ('5', 'Excellent')],
                              copy=False)
    findings_open = fields.Boolean(string='Follow-up Needed', copy=False)
    attachment_ids = fields.Many2many('ir.attachment', 'ecs_site_visit_attachment_rel', 'visit_id',
                                      'attachment_id', string='Photos / Reports')
    repeat_weeks = fields.Integer(string='Repeat every (weeks)',
                                  help='Recurring audit or client visit: the next visit is planned when this one '
                                       'is completed.')
    previous_id = fields.Many2one('ecs.site.visit', string='Previous Visit', readonly=True, copy=False)
    frontdesk_visitor_ref = fields.Char(string='Front-desk Visitor Ref',
                                        help='Visitor pass / front-desk reference when the visit is logged there.')

    @api.depends('start', 'duration')
    def _compute_stop(self):
        for visit in self:
            visit.stop = visit.start + timedelta(hours=visit.duration or 1.0) if visit.start else False

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('ecs.site.visit') or _('New')
        visits = super().create(vals_list)
        for visit in visits:
            visit._ecs_schedule_activity()
        return visits

    @api.onchange('visit_type_id')
    def _onchange_visit_type(self):
        vtype = self.visit_type_id
        if vtype:
            self.team = vtype.team or self.team
            self.duration = vtype.duration or self.duration
            if vtype.repeat_weeks and not self.repeat_weeks:
                self.repeat_weeks = vtype.repeat_weeks
            if vtype.direction == 'inbound' and not self.kitchen_id:
                self.kitchen_id = self.env['ecs.kitchen']._ecs_default(self.company_id or self.env.company)

    @api.onchange('lead_id')
    def _onchange_lead(self):
        if self.lead_id and not self.partner_id:
            self.partner_id = self.lead_id.partner_id

    @api.onchange('order_id')
    def _onchange_order(self):
        if self.order_id:
            self.partner_id = self.order_id.partner_id
            self.lead_id = self.order_id.opportunity_id or self.lead_id

    def _ecs_schedule_activity(self):
        activity_type = self.env.ref('mail.mail_activity_data_meeting', raise_if_not_found=False) or \
            self.env.ref('mail.mail_activity_data_todo', raise_if_not_found=False)
        for visit in self.filtered(lambda v: v.user_id and v.state == 'planned'):
            if activity_type:
                visit.activity_schedule(
                    activity_type_id=activity_type.id, user_id=visit.user_id.id,
                    date_deadline=fields.Date.to_date(fields.Datetime.context_timestamp(visit, visit.start)),
                    summary=_('%(type)s: %(where)s', type=visit.visit_type_id.name or '',
                              where=(visit.kitchen_id.display_name if visit.direction == 'inbound'
                                     else visit.site_name) or visit.partner_id.display_name or ''))

    def action_done(self):
        for visit in self:
            if not visit.feedback:
                raise UserError(_('Write the visit feedback before completing %s.', visit.name))
            visit.write({'state': 'done', 'done_at': fields.Datetime.now()})
            visit.activity_feedback(['mail.mail_activity_data_meeting', 'mail.mail_activity_data_todo'],
                                    feedback=_('Visit completed.'))
            for record in (visit.lead_id, visit.order_id):
                if record:
                    record.message_post(body=Markup('%s <b>%s</b> %s<br/>%s') % (
                        _('Site visit'), visit.name, _('completed.'), visit.feedback))
            if visit.repeat_weeks:
                visit.copy({'start': visit.start + timedelta(weeks=visit.repeat_weeks), 'previous_id': visit.id,
                            'state': 'planned'})._ecs_schedule_activity()
        return True

    def action_cancel(self):
        self.write({'state': 'cancelled'})
        self.activity_unlink(['mail.mail_activity_data_meeting', 'mail.mail_activity_data_todo'])
        return True

    def action_reset(self):
        self.write({'state': 'planned'})
        return True


class CrmLeadSiteVisit(models.Model):
    _inherit = 'crm.lead'

    ecs_visit_ids = fields.One2many('ecs.site.visit', 'lead_id', string='Site Visits')
    ecs_visit_count = fields.Integer(compute='_compute_ecs_visit_count')

    def _compute_ecs_visit_count(self):
        for lead in self:
            lead.ecs_visit_count = len(lead.ecs_visit_ids)

    def action_ecs_site_visits(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Site Visits'), 'res_model': 'ecs.site.visit',
                'view_mode': 'list,calendar,form', 'domain': [('lead_id', '=', self.id)],
                'context': {'default_lead_id': self.id, 'default_partner_id': self.partner_id.id,
                            'default_company_id': self.company_id.id or self.env.company.id}}


class SaleOrderSiteVisit(models.Model):
    _inherit = 'sale.order'

    ecs_visit_ids = fields.One2many('ecs.site.visit', 'order_id', string='Site Visits')
    ecs_visit_count = fields.Integer(compute='_compute_ecs_visit_count')

    def _compute_ecs_visit_count(self):
        for order in self:
            order.ecs_visit_count = len(order.ecs_visit_ids)

    def action_ecs_site_visits(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Site Visits'), 'res_model': 'ecs.site.visit',
                'view_mode': 'list,calendar,form', 'domain': [('order_id', '=', self.id)],
                'context': {'default_order_id': self.id, 'default_partner_id': self.partner_id.id,
                            'default_lead_id': self.opportunity_id.id, 'default_company_id': self.company_id.id,
                            }}


class EcsKitchenFrontdesk(models.Model):
    _inherit = 'ecs.kitchen'

    frontdesk_id = fields.Many2one('frontdesk.frontdesk', string='Front Desk Station',
                                   help='Visitors to this kitchen are registered at this front desk.')


class EcsSiteVisitFrontdesk(models.Model):
    _inherit = 'ecs.site.visit'

    frontdesk_visitor_ids = fields.One2many('frontdesk.visitor', 'ecs_visit_id', string='Front Desk Entries')
    visitor_names = fields.Char(string='Visitor Names', help='Client people coming, comma separated.')

    def action_register_frontdesk(self):
        Visitor = self.env['frontdesk.visitor'].sudo()
        for visit in self:
            station = visit.kitchen_id.frontdesk_id
            if not station:
                raise UserError(_('Set a Front Desk Station on kitchen %s first.', visit.kitchen_id.display_name or '-'))
            names = [n.strip() for n in (visit.visitor_names or visit.client_attendees or
                                         visit.partner_id.name or '').split(',') if n.strip()]
            host = self.env['hr.employee'].search([('user_id', '=', visit.user_id.id)], limit=1)
            Visitor.create([{
                'name': name, 'company': visit.partner_id.commercial_partner_id.name or False,
                'email': visit.partner_id.email or False, 'phone': visit.partner_id.phone or False,
                'station_id': station.id, 'company_id': station.company_id.id or visit.company_id.id,
                'host_ids': [(6, 0, host.ids)], 'ecs_visit_id': visit.id, 'state': 'planned',
            } for name in names])
            visit.message_post(body=_('%s visitor(s) pre-registered at %s.', len(names), station.display_name))
        return True


class EcsSiteVisitMobile(models.Model):
    _inherit = 'ecs.site.visit'

    mobile_token = fields.Char(copy=False, groups='esglobal_ecs_delivery.group_ecs_user')
    mobile_url = fields.Char(compute='_compute_mobile_url', string='Phone Form (works offline)')

    def _compute_mobile_url(self):
        for visit in self:
            token = visit.sudo().mobile_token
            visit.mobile_url = '%s/ecs/visit/%s?token=%s' % (visit.get_base_url(), visit.id, token) if token else False

    def action_mobile_form(self):
        import secrets
        for visit in self:
            if not visit.sudo().mobile_token:
                visit.sudo().mobile_token = secrets.token_urlsafe(16)
        self.ensure_one()
        return {'type': 'ir.actions.act_url', 'url': self.mobile_url, 'target': 'new'}


class FrontdeskVisitorEcs(models.Model):
    _inherit = 'frontdesk.visitor'

    ecs_visit_id = fields.Many2one('ecs.site.visit', string='Site / Kitchen Visit', index=True)
