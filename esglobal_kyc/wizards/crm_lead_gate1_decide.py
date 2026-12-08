# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError


class EsgGate1Decide(models.TransientModel):
    """Record a Gate 1 decision from the Lead Qualification list.

    The list showed the decision and offered no way to make one: you opened
    each lead, set the field, and pressed Confirm on the form. Bypass and
    Reject both demand a reason, so an editable dropdown in the list would
    have let a decision through without one -- which is the one thing the
    documented flow is careful about ("Bypass KYC... / Reject... with reason").
    A dialog asks for the reason and cannot be skipped.

    Several leads can be decided at once, because a qualification queue is
    worked in batches and the reason is usually the same for all of them.
    """
    _name = 'esg.gate1.decide'
    _description = 'Gate 1 Decision'

    lead_ids = fields.Many2many('crm.lead', required=True)
    lead_count = fields.Integer(compute='_compute_lead_count')
    from_convert = fields.Boolean(default=lambda self: bool(self.env.context.get('esg_gate1_from_convert')))
    needs_capacity = fields.Boolean(compute='_compute_lead_count')
    confirm_capacity = fields.Boolean(
        string='Capacity is available',
        help='We can deliver this work (kitchen, staff, dates). Gate 1 cannot pass without it.')
    decision = fields.Selection([
        ('approve', 'Approve'),
        ('bypass', 'Approve - bypass KYC'),
        ('reject', 'Reject'),
    ], required=True, default='approve')
    reason = fields.Text(
        help='Mandatory when bypassing KYC or rejecting. It is written to the '
             'lead and posted to its log, because both are exceptions someone '
             'may have to account for later.')

    @api.depends('lead_ids')
    def _compute_lead_count(self):
        for wizard in self:
            wizard.lead_count = len(wizard.lead_ids)
            wizard.needs_capacity = bool(wizard.lead_ids.filtered(lambda l: not l.capacity_available))

    @api.model
    def default_get(self, names):
        values = super().default_get(names)
        leads = self.env.context.get('active_ids') or []
        if self.env.context.get('active_model') == 'crm.lead' and leads:
            values['lead_ids'] = [fields.Command.set(leads)]
        decision = self.env.context.get('esg_gate1_default_decision')
        if decision:
            values['decision'] = decision
        return values

    def action_confirm(self):
        self.ensure_one()
        if self.decision in ('bypass', 'reject') and not (self.reason or '').strip():
            raise UserError(_(
                'Give a reason. Bypassing KYC and rejecting a lead are both '
                'exceptions, and the reason is what makes them answerable.'))
        if not self.lead_ids:
            raise UserError(_('No leads selected.'))
        if self.decision in ('approve', 'bypass') and self.needs_capacity:
            if not self.confirm_capacity:
                raise UserError(_('Confirm that capacity is available before approving.'))
            self.lead_ids.filtered(lambda l: not l.capacity_available).action_esg_confirm_capacity()
        for lead in self.lead_ids:
            lead.write({
                'esg_gate1_decision': self.decision,
                'esg_gate1_reason': self.reason or False,
            })
            # The existing confirm does the real work: it checks the decider is
            # a sales manager, refuses a lead already decided, and writes the
            # audit and the log entry. Going through it keeps the list and the
            # form on exactly one set of rules.
            lead.action_esg_gate1_confirm()
        unconverted = self.env['crm.lead']
        if self.decision in ('approve', 'bypass'):
            unconverted = self._esg_convert_decided_leads()
        if unconverted:
            # Named rather than raised: the decisions above are recorded and
            # must not roll back because one lead has nothing to make a
            # customer from.
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'type': 'warning',
                    'title': _('Decision recorded'),
                    'message': _(
                        'Not converted, no company or contact name to make a '
                        'customer from: %s. Add one, then Convert to '
                        'Opportunity.',
                        ', '.join(unconverted.mapped('name'))),
                    'next': {'type': 'ir.actions.act_window_close'},
                },
            }
        converted = self.lead_ids.filtered(lambda lead: lead.type == 'opportunity')
        if self.from_convert and len(converted) == 1 and len(self.lead_ids) == 1:
            # Started from the lead's Convert button: land on the enquiry itself.
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'type': 'success',
                    'title': _('Converted to opportunity'),
                    'message': _('%(deal)s is now at %(stage)s', deal=converted.name,
                                 stage=converted.stage_id.name or _('Opportunity')),
                    'next': {'type': 'ir.actions.act_window', 'res_model': 'crm.lead',
                             'res_id': converted.id, 'views': [(False, 'form')],
                             'view_mode': 'form', 'target': 'current'},
                },
            }
        if self.decision in ('approve', 'bypass') and converted:
            # The converted lead leaves the Leads list, so say where it went
            # rather than letting the row just vanish.
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'type': 'success',
                    'title': _('Converted to opportunity'),
                    # Name the stage it actually reached: a pipeline that
                    # registers the enquiry on conversion moves it on to Enquiry.
                    'message': '; '.join(
                        _('%(deal)s is now at %(stage)s', deal=lead.name,
                          stage=lead.stage_id.name or _('Opportunity'))
                        for lead in converted),
                    'next': {'type': 'ir.actions.act_window_close'},
                },
            }
        return {'type': 'ir.actions.act_window_close'}

    def _esg_convert_decided_leads(self):
        """Approving at Gate 1 converts the lead, rather than unlocking a button.

        The decision IS the authority to work the deal, so making someone press
        Convert afterwards adds a step that can only be answered one way.

        Conversion goes through the normal convert_opportunity, so the
        company's conversion rules, the KYC checks and the stage move all still
        apply -- a bypass converts without KYC exactly as intended, because
        that is what the bypass is for.

        A lead with no customer gets one the way the stock Convert wizard
        would: an existing contact with the same email is linked, otherwise a
        customer is created from the lead's company and contact name. This
        used to leave the lead unconverted and send the user through Verify
        Customer and then Convert, two clicks that could only end one way.
        Matching is on exact email only. The wizard's name match is a loose
        'ilike', fine when a person is looking at the suggestion, too loose to
        apply unseen. A lead with neither a company nor a contact name has
        nothing to build a customer from, so it is returned to the caller.
        """
        self.ensure_one()
        unconverted = self.env['crm.lead']
        for lead in self.lead_ids:
            if lead.type != 'lead':
                continue
            partner = lead.partner_id or self._esg_customer_for(lead)
            if not partner:
                unconverted |= lead
                continue
            lead.convert_opportunity(partner)
        return unconverted

    def _esg_customer_for(self, lead):
        """An existing contact with the lead's email, else a new customer."""
        Partner = self.env['res.partner']
        if lead.email_normalized:
            existing = Partner.search([
                ('email_normalized', '=', lead.email_normalized),
                ('company_id', 'in', [lead.company_id.id, False]),
            ], limit=1)
            if existing:
                lead.partner_id = existing
                return existing
        if not (lead.partner_name or lead.contact_name):
            return Partner
        lead._handle_partner_assignment(create_missing=True)
        return lead.partner_id
