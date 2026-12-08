# -*- coding: utf-8 -*-
"""Event catering: digital menu proposal.

Sales prepares menu packages (4, 5 or 6 courses; price per head; minimum
guests; meal type). Each package has course slots -- soup, main, non-veg,
veg, dessert, common items -- with the dishes the client may choose from and
how many may be chosen. The client gets a link, picks a package and the
allowed number of dishes per course, and submits. The choice becomes the
event menu on the enquiry and the proposed offer (price per head x guests).
Recipes never appear here: they belong to operations.
"""
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .esg_meal_type import meal_selection


class EsgMenuPackage(models.Model):
    _name = 'esg.menu.package'
    _inherit = ['image.mixin']
    _description = 'Event Menu Package'
    _order = 'sequence, price_per_head'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    meal = fields.Selection(selection=lambda self: meal_selection(self.env) + [
        ('gala', 'Gala dinner'), ('buffet', 'Buffet'), ('coffee', 'Coffee break')],
                            string='Meal Type', default='dinner')
    course_count = fields.Integer(compute='_compute_course_count', string='Courses')
    price_per_head = fields.Monetary(required=True)
    min_guests = fields.Integer(string='Minimum Guests', default=50)
    description = fields.Text(translate=True)
    tagline = fields.Char(translate=True, help='Short line on the package card, e.g. Most popular.')
    slot_ids = fields.One2many('esg.menu.package.slot', 'package_id', string='Course Slots', copy=True)

    @api.depends('slot_ids.choose_qty', 'slot_ids.fixed')
    def _compute_course_count(self):
        for package in self:
            package.course_count = len(package.slot_ids.filtered(lambda s: not s.fixed))

    @api.depends('name', 'course_count', 'price_per_head')
    def _compute_display_name(self):
        for package in self:
            package.display_name = '%s (%s courses)' % (package.name, package.course_count) \
                if package.course_count else package.name


class EsgMenuPackageSlot(models.Model):
    _name = 'esg.menu.package.slot'
    _description = 'Menu Package Course Slot'
    _order = 'package_id, sequence, id'

    package_id = fields.Many2one('esg.menu.package', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(string='Course', required=True, translate=True,
                       help='As the client reads it: Soup, Main course (non-veg), Vegetables, Dessert ...')
    course_id = fields.Many2one('esg.catering.course', string='Category')
    note = fields.Char(string='Client Hint', translate=True, help='e.g. Served as a live station.')
    choose_qty = fields.Integer(string='Client Picks', default=1,
                                help='How many dishes the client may choose in this course.')
    fixed = fields.Boolean(string='Common Item (fixed)',
                           help='Served with every menu: shown to the client, not chosen.')
    dish_ids = fields.Many2many('esg.catering.dish', 'esg_menu_slot_dish_rel', 'slot_id', 'dish_id',
                                string='Dishes Offered')

    @api.constrains('choose_qty', 'dish_ids', 'fixed')
    def _check_qty(self):
        for slot in self.filtered(lambda s: not s.fixed):
            if slot.choose_qty < 1:
                raise ValidationError(_('"%s": the client must be able to pick at least one dish.', slot.name))
            if slot.dish_ids and slot.choose_qty > len(slot.dish_ids):
                raise ValidationError(_('"%s": more picks than dishes offered.', slot.name))


class EsgMenuProposal(models.Model):
    _name = 'esg.menu.proposal'
    _inherit = ['portal.mixin', 'mail.thread']
    _description = 'Event Menu Proposal'
    _order = 'id desc'

    name = fields.Char(default=lambda self: _('New'), readonly=True, copy=False)
    lead_id = fields.Many2one('crm.lead', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='lead_id.company_id', store=True)
    partner_id = fields.Many2one('res.partner', related='lead_id.partner_id', store=True, string='Client')
    currency_id = fields.Many2one(related='company_id.currency_id')
    guests = fields.Integer(required=True)
    event_date = fields.Datetime(related='lead_id.esg_evt_date')
    venue = fields.Char(related='lead_id.esg_evt_venue')
    package_ids = fields.Many2many('esg.menu.package', 'esg_menu_proposal_package_rel', 'proposal_id', 'package_id',
                                   string='Packages Offered', required=True)
    state = fields.Selection([('draft', 'Draft'), ('sent', 'Sent to Client'), ('submitted', 'Client Submitted'),
                              ('applied', 'Applied to Enquiry'), ('cancel', 'Cancelled')],
                             default='draft', tracking=True)
    selected_package_id = fields.Many2one('esg.menu.package', string='Client Chose', readonly=True, tracking=True)
    choice_ids = fields.One2many('esg.menu.proposal.choice', 'proposal_id', string='Dishes Chosen', readonly=True)
    client_notes = fields.Text(readonly=True)
    submitted_at = fields.Datetime(readonly=True)
    submitted_by = fields.Char(readonly=True)
    price_per_head = fields.Monetary(related='selected_package_id.price_per_head', string='Price per Head')
    offer_amount = fields.Monetary(compute='_compute_offer', string='Proposed Offer')

    @api.depends('selected_package_id.price_per_head', 'guests')
    def _compute_offer(self):
        for proposal in self:
            proposal.offer_amount = proposal.selected_package_id.price_per_head * proposal.guests

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('esg.menu.proposal') or _('New')
        return super().create(vals_list)

    def _compute_access_url(self):
        super()._compute_access_url()
        for proposal in self:
            proposal.access_url = '/menu-proposal/%s' % proposal.id

    def action_send(self):
        """Prepare the link and open the e-mail to the client (menu proposal template)."""
        for proposal in self:
            if not proposal.package_ids:
                raise UserError(_('Choose the packages to offer.'))
            proposal._portal_ensure_token()
            proposal.state = 'sent'
            link = proposal.get_base_url() + proposal.get_portal_url()
            proposal.lead_id.message_post(body=Markup(
                '%s <a href="%s" target="_blank">%s</a>') % (_('Menu proposal link for the client:'), link, link))
        self.ensure_one()
        template = self.env.ref('custom_crm_sales.mail_template_esg_menu_proposal', raise_if_not_found=False)
        return {
            'type': 'ir.actions.act_window', 'res_model': 'mail.compose.message', 'view_mode': 'form',
            'views': [(False, 'form')], 'target': 'new',
            'context': {
                'default_model': self._name, 'default_res_ids': self.ids,
                'default_template_id': template.id if template else False,
                'default_composition_mode': 'comment', 'default_email_layout_xmlid': 'mail.mail_notification_light',
                'force_email': True,
            },
        }

    def action_copy_link(self):
        self.ensure_one()
        self._portal_ensure_token()
        return {'type': 'ir.actions.act_url', 'url': self.get_portal_url(), 'target': 'new'}

    def _esg_client_submit(self, package, picks, name, notes):
        """picks: {slot_id: [dish ids]} as posted by the client."""
        self.ensure_one()
        if self.state not in ('sent', 'submitted'):
            raise UserError(_('This proposal is closed.'))
        if package not in self.package_ids:
            raise UserError(_('Choose one of the packages offered.'))
        choices = []
        for slot in package.slot_ids.filtered(lambda s: not s.fixed):
            chosen = [d for d in picks.get(slot.id, []) if d in slot.dish_ids.ids]
            if len(chosen) != slot.choose_qty:
                raise UserError(_('%(course)s: choose exactly %(n)s.', course=slot.name, n=slot.choose_qty))
            choices += [{'slot_id': slot.id, 'dish_id': dish_id} for dish_id in chosen]
        for slot in package.slot_ids.filtered('fixed'):
            choices += [{'slot_id': slot.id, 'dish_id': dish.id} for dish in slot.dish_ids]
        self.choice_ids.unlink()
        self.write({'selected_package_id': package.id, 'state': 'submitted',
                    'submitted_at': fields.Datetime.now(), 'submitted_by': name, 'client_notes': notes,
                    'choice_ids': [(0, 0, c) for c in choices]})
        self.lead_id.message_post(body=_('%(who)s chose %(pkg)s for %(n)s guests: proposed offer %(amt)s.',
                                         who=name or self.partner_id.name, pkg=package.display_name,
                                         n=self.guests, amt='%.2f %s' % (self.offer_amount, self.currency_id.name)))
        self.lead_id.activity_schedule('mail.mail_activity_data_todo', user_id=self.lead_id.user_id.id or
                                       self.env.uid, summary=_('Client submitted the menu: prepare the offer'))
        return True

    def action_apply_to_lead(self):
        """Write the chosen dishes as the event menu and the package price on the enquiry."""
        for proposal in self:
            if proposal.state != 'submitted':
                raise UserError(_('The client has not submitted a menu yet.'))
            lead = proposal.lead_id
            meal = proposal.selected_package_id.meal if proposal.selected_package_id.meal in dict(meal_selection(self.env)) else 'dinner'
            lead.esg_cat_menu_line_ids.filtered(lambda l: l.day == 1).unlink()
            lead.write({'esg_cat_menu_line_ids': [(0, 0, {
                'day': 1, 'meal': meal, 'dish_id': c.dish_id.id, 'course_id': c.slot_id.course_id.id or
                c.dish_id.course_id.id, 'sequence': c.slot_id.sequence}) for c in proposal.choice_ids]})
            vals = {}
            if 'esg_evt_guests' in lead._fields and lead.esg_evt_guests < 2 and proposal.guests > 1:
                vals['esg_evt_guests'] = proposal.guests
            if 'esg_evt_pricing' in lead._fields:
                vals['esg_evt_pricing'] = 'per_head'
            if vals:
                lead.write(vals)
            proposal.state = 'applied'
            lead.message_post(body=_('Event menu updated from %(p)s (%(pkg)s, %(pph).2f per head).',
                                     p=proposal.name, pkg=proposal.selected_package_id.display_name,
                                     pph=proposal.price_per_head))
        return True

    def action_cancel(self):
        self.write({'state': 'cancel'})
        return True


class EsgMenuProposalChoice(models.Model):
    _name = 'esg.menu.proposal.choice'
    _description = 'Menu Proposal Choice'
    _order = 'proposal_id, slot_sequence, id'

    proposal_id = fields.Many2one('esg.menu.proposal', required=True, ondelete='cascade', index=True)
    slot_id = fields.Many2one('esg.menu.package.slot', string='Course', required=True)
    slot_sequence = fields.Integer(related='slot_id.sequence', store=True)
    dish_id = fields.Many2one('esg.catering.dish', required=True)


class CrmLeadMenuProposal(models.Model):
    _inherit = 'crm.lead'

    esg_menu_proposal_ids = fields.One2many('esg.menu.proposal', 'lead_id', string='Menu Proposals')
    esg_menu_proposal_count = fields.Integer(compute='_compute_esg_menu_proposal_count')

    def _compute_esg_menu_proposal_count(self):
        for lead in self:
            lead.esg_menu_proposal_count = len(lead.esg_menu_proposal_ids)

    def _esg_guest_count(self):
        """Guests of the event (Guest Count), else the headcount on the requirement sheet."""
        self.ensure_one()
        return self.esg_evt_guests or getattr(self, 'esg_cat_headcount', 0) or 0

    def write(self, vals):
        result = super().write(vals)
        if 'esg_evt_guests' in vals or 'esg_cat_headcount' in vals:
            for lead in self:
                guests = lead._esg_guest_count()
                open_ones = lead.esg_menu_proposal_ids.filtered(lambda p: p.state in ('draft', 'sent'))
                if guests and open_ones:
                    open_ones.filtered(lambda p: p.guests != guests).write({'guests': guests})
                # The submitted / applied menu follows too (until the quotation is signed), and an applied
                # menu's BOQ line is re-costed for the new number of guests.
                if guests > 1 and not lead._esg_menu_signed():
                    taken = lead.esg_menu_proposal_ids.filtered(
                        lambda p: p.state in ('submitted', 'applied') and p.guests != guests)
                    for proposal in taken:
                        proposal.guests = guests
                        if proposal.state == 'applied' and hasattr(proposal, '_esg_menu_to_boq'):
                            proposal._esg_menu_to_boq()
        return result

    def _esg_current_menu_proposal(self):
        """The proposal this enquiry is working on: the newest one not cancelled, whatever its state.

        Applied proposals count too -- once the client's menu is applied to the enquiry it is still the
        enquiry's menu, and opening the button must show it rather than start an empty one.
        """
        self.ensure_one()
        live = self.esg_menu_proposal_ids.filtered(lambda p: p.state != 'cancel')
        if not live:
            return live
        rank = {'submitted': 3, 'applied': 3, 'sent': 2, 'draft': 1}
        return live.sorted(lambda p: (rank.get(p.state, 0), p.submitted_at or p.create_date, p.id),
                           reverse=True)[:1]

    def action_esg_menu_proposal(self):
        self.ensure_one()
        proposal = self._esg_current_menu_proposal()
        guests = self._esg_guest_count()
        if not proposal:
            domain = [('company_id', '=', self.company_id.id or self.env.company.id)]
            if guests > 1:
                domain.append(('min_guests', '<=', guests))
            packages = self.env['esg.menu.package'].search(domain)
            proposal = self.env['esg.menu.proposal'].create({
                'lead_id': self.id, 'guests': guests or 1, 'package_ids': [(6, 0, packages.ids)]})
        elif guests > 1 and proposal.guests != guests and proposal.state in ('draft', 'sent'):
            proposal.guests = guests
        return {'type': 'ir.actions.act_window', 'res_model': 'esg.menu.proposal', 'res_id': proposal.id,
                'view_mode': 'form', 'target': 'current'}
