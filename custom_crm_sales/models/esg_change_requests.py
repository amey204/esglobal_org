# -*- coding: utf-8 -*-
"""Client change requests, visible where the salesperson looks.

A change request drafts the next revision and leaves the quotation it was
raised on superseded. That quotation now says so plainly -- On hold, with the
client's reason and a way to the revision being worked on -- and the
opportunity counts the requests on a smart button, open ones first.
"""
from odoo import _, api, fields, models


class SaleOrderChangeHold(models.Model):
    _inherit = 'sale.order'

    esg_superseded_by_id = fields.Many2one(
        'sale.order', string='Replaced By', compute='_compute_esg_hold')
    esg_hold_reason = fields.Text(string='Client Asked For', compute='_compute_esg_hold')
    esg_hold_since = fields.Datetime(string='On Hold Since', compute='_compute_esg_hold')
    esg_change_status = fields.Selection(
        [('open', 'Open: revision being prepared'), ('answered', 'Answered: revision sent'),
         ('closed', 'Closed')],
        string='Request Status', compute='_compute_esg_change_status')

    @api.depends('esg_revision_superseded', 'esg_revision_root_id', 'esg_revision_number')
    def _compute_esg_hold(self):
        for order in self:
            successor = self.browse()
            if order.esg_revision_superseded and order.id:
                root = order.esg_revision_root_id or order
                successor = self.search([
                    ('esg_revision_root_id', '=', root.id),
                    ('esg_revision_number', '>', order.esg_revision_number),
                ], order='esg_revision_number', limit=1)
            order.esg_superseded_by_id = successor
            order.esg_hold_reason = successor.esg_revision_reason
            order.esg_hold_since = successor.esg_revision_created_on or successor.create_date

    @api.depends('state', 'esg_revision_superseded', 'signed_on')
    def _compute_esg_change_status(self):
        for order in self:
            answered = order.state == 'sent' or bool(order.signed_on)
            if order.state == 'draft' and not order.esg_revision_superseded and not answered:
                order.esg_change_status = 'open'
            elif order.state in ('draft', 'sent') and not order.esg_revision_superseded:
                order.esg_change_status = 'answered'
            else:
                order.esg_change_status = 'closed'

    def action_esg_open_successor(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'res_model': 'sale.order',
            'res_id': self.esg_superseded_by_id.id, 'view_mode': 'form',
        }


class CrmLeadChangeRequests(models.Model):
    _inherit = 'crm.lead'

    esg_change_request_count = fields.Integer(compute='_compute_esg_change_requests')
    esg_change_request_open = fields.Integer(compute='_compute_esg_change_requests')

    def _esg_change_request_domain(self):
        return [('opportunity_id', 'in', self.ids), ('esg_revision_number', '>', 0),
                ('esg_revision_reason', '!=', False)]

    def _compute_esg_change_requests(self):
        Order = self.env['sale.order']
        for lead in self:
            if not lead.id or not isinstance(lead.id, int):
                lead.esg_change_request_count = lead.esg_change_request_open = 0
                continue
            requests = Order.search(lead._esg_change_request_domain())
            lead.esg_change_request_count = len(requests)
            lead.esg_change_request_open = len(requests.filtered(
                lambda order: order.esg_change_status == 'open'))

    def action_esg_view_change_requests(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Change Requests'),
            'res_model': 'sale.order',
            'view_mode': 'list,form',
            'views': [(self.env.ref('custom_crm_sales.esg_change_request_list').id, 'list'),
                      (False, 'form')],
            'domain': self._esg_change_request_domain(),
            'context': {'create': False},
        }
