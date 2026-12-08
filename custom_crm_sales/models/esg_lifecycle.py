# -*- coding: utf-8 -*-
# Part of custom_crm_sales. See LICENSE file for full copyright and licensing details.
"""Two time-based rules from the agreed flow that had no implementation.

1. Stale enquiries. The flow promises a 24-hour first response and an alert when
   an enquiry then goes quiet. `esg_response_due` recorded the promise but
   nothing ever chased it.
2. Renewals. Facility Management, Elevator AMC, Storage & warehousing, 3PL and
   Industrial Catering renew annually with a rate revision, and the agreed rule
   is to raise the renewal 60 days before the contract ends. The enquiry type
   "Renewal (FM, 60 days before expiry)" existed as a label only.

Both are driven by master data (the Service Type flags, a per-company day
count), not hardcoded, so the other companies get them by configuration.
"""
import logging
from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)

_UNIT_DELTA = {
    'days': lambda n: relativedelta(days=int(n)),
    'weeks': lambda n: relativedelta(weeks=int(n)),
    'months': lambda n: relativedelta(months=int(n)),
    'years': lambda n: relativedelta(years=int(n)),
}


class CompanyLifecycle(models.Model):
    _inherit = 'res.company'

    esg_stale_lead_days = fields.Integer(
        string='Alert on enquiries idle for (days)', default=7,
        help='An open opportunity with no logged activity and no update for this many '
             'days raises a reminder for its salesperson. 0 switches the alert off.',
    )
    esg_renewal_enabled = fields.Boolean(
        string='Raise renewal opportunities automatically', default=True,
        help='Creates the renewal enquiry ahead of contract expiry for Service Types '
             'marked "Renews annually".',
    )


class SettingsLifecycle(models.TransientModel):
    _inherit = 'res.config.settings'

    esg_stale_lead_days = fields.Integer(
        related='company_id.esg_stale_lead_days', readonly=False)
    esg_renewal_enabled = fields.Boolean(
        related='company_id.esg_renewal_enabled', readonly=False)


class LeadLifecycle(models.Model):
    _inherit = 'crm.lead'

    esg_stale_notified_on = fields.Date(readonly=True, copy=False, string='Idle Alert Sent')

    @api.model
    def _cron_esg_stale_leads(self):
        """Remind the salesperson about opportunities that have gone quiet."""
        today = fields.Date.context_today(self)
        for company in self.env['res.company'].search([('esg_stale_lead_days', '>', 0)]):
            cutoff = fields.Datetime.now() - relativedelta(days=company.esg_stale_lead_days)
            leads = self.with_company(company).search([
                ('company_id', '=', company.id),
                ('type', '=', 'opportunity'),
                ('active', '=', True),
                ('user_id', '!=', False),
                ('write_date', '<', fields.Datetime.to_string(cutoff)),
                ('activity_ids', '=', False),
                '|', ('esg_stale_notified_on', '=', False),
                     ('esg_stale_notified_on', '<', fields.Date.to_string(
                         today - relativedelta(days=company.esg_stale_lead_days))),
            ])
            for lead in leads:
                if lead.stage_id.is_won or lead.probability >= 100:
                    continue
                try:
                    lead.activity_schedule(
                        'mail.mail_activity_data_todo', user_id=lead.user_id.id,
                        date_deadline=today,
                        summary=_('Idle enquiry — no activity for %(days)s days',
                                  days=company.esg_stale_lead_days),
                        note=_('This opportunity has had no logged activity or update '
                               'since %(date)s. Progress it or record why it is parked.',
                               date=fields.Date.to_string(
                                   fields.Date.to_date(lead.write_date))))
                    lead.sudo().write({'esg_stale_notified_on': today})
                except Exception:
                    _logger.exception(
                        'Could not raise the idle-enquiry reminder for lead %s', lead.id)


class SaleOrderLifecycle(models.Model):
    _inherit = 'sale.order'

    esg_contract_end_date = fields.Date(
        string='Contract End', compute='_compute_esg_contract_end_date', store=True,
        help='Derived from the expected start date and the agreed duration.',
    )
    esg_annual_contract_value = fields.Monetary(
        string='Annual Contract Value', currency_field='currency_id',
        compute='_compute_esg_annual_contract_value', store=True,
        help='What this order is worth over a year, and the value the Gate 2 bands '
             'compare. A Service Type marked recurring prices one month, so its '
             'annual value is the order total times twelve; a one-off job keeps its '
             'own total. Set the basis on the Service Type.',
    )
    esg_renewal_lead_id = fields.Many2one(
        'crm.lead', string='Renewal Enquiry', readonly=True, copy=False,
        help='The renewal opportunity raised from this contract.',
    )

    @api.depends('amount_untaxed', 'esg_service_type_id.esg_value_basis')
    def _compute_esg_annual_contract_value(self):
        """Month x 12 for a recurring contract, the order value for a one-off job.

        Flat twelve, not the agreed duration: the approval route compares what the
        contract is worth over a year, so a six-month and an eighteen-month contract
        at the same monthly rate are approved by the same people.
        """
        for order in self:
            recurring = order.esg_service_type_id.esg_value_basis == 'recurring'
            order.esg_annual_contract_value = (
                order.amount_untaxed * 12 if recurring else order.amount_untaxed)

    @api.depends('esg_expected_start_date', 'esg_duration', 'esg_duration_unit')
    def _compute_esg_contract_end_date(self):
        for order in self:
            start, duration = order.esg_expected_start_date, order.esg_duration
            builder = _UNIT_DELTA.get(order.esg_duration_unit)
            order.esg_contract_end_date = (
                start + builder(duration) if start and duration and builder else False)

    @api.model
    def _cron_esg_contract_renewals(self):
        """Raise the renewal enquiry ahead of expiry for renewing service lines."""
        today = fields.Date.context_today(self)
        horizon = today + relativedelta(days=365)
        orders = self.search([
            ('state', '=', 'sale'),
            ('esg_renewal_lead_id', '=', False),
            ('esg_contract_end_date', '!=', False),
            ('esg_contract_end_date', '<=', fields.Date.to_string(horizon)),
            ('esg_service_type_id.esg_renewal_required', '=', True),
            ('company_id.esg_renewal_enabled', '=', True),
        ])
        for order in orders:
            service_type = order.esg_service_type_id
            notice = service_type.esg_renewal_notice_days or 60
            if order.esg_contract_end_date > today + relativedelta(days=notice):
                continue
            try:
                lead = self.env['crm.lead'].with_company(order.company_id).create({
                    'name': _('Renewal — %(order)s (%(customer)s)',
                              order=order.name, customer=order.partner_id.display_name),
                    'type': 'opportunity',
                    'company_id': order.company_id.id,
                    'partner_id': order.partner_id.id,
                    'user_id': order.user_id.id,
                    'team_id': order.team_id.id,
                    'esg_enquiry_type': 'renewal',
                    'esg_service_line': order.esg_service_line.id,
                    'esg_service_type_id': service_type.id,
                    'esg_scope': order.esg_job_scope or order.esg_scope,
                    'expected_revenue': order.amount_untaxed,
                    'description': _(
                        'Raised automatically %(days)s days before %(order)s expires on '
                        '%(date)s. Confirm the scope and the revised rates with the customer.',
                        days=notice, order=order.name,
                        date=fields.Date.to_string(order.esg_contract_end_date)),
                })
                order.sudo().write({'esg_renewal_lead_id': lead.id})
                order.message_post(
                    body=_('Renewal enquiry %(lead)s raised ahead of the contract end on '
                           '%(date)s.', lead=lead.name,
                           date=fields.Date.to_string(order.esg_contract_end_date)),
                    subtype_xmlid='mail.mt_note')
            except Exception:
                _logger.exception(
                    'Could not raise the renewal enquiry for order %s', order.id)
