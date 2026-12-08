"""Event brief (Catering Requirements) filled from the client's menu.

What the client already told us on the menu link -- guests, the menu sets and courses chosen, their
notes and the vegetarian share -- is written to the brief when the menu is applied (and again when the
client changes it). Text the salesperson typed over is never replaced: a field is refreshed only while
it still holds the text the menu wrote last time. What is left to fill is listed on the tab.
"""
from odoo import _, api, fields, models

BRIEF_TODO = [
    ('esg_evt_date', 'Event date'), ('esg_evt_venue', 'Venue'), ('esg_evt_guests', 'Guest count'),
    ('esg_evt_style', 'Service style'), ('esg_evt_cancellation_term_id', 'Cancellation terms'),
    ('esg_evt_staffing', 'Staffing'), ('esg_evt_equipment', 'Equipment'), ('esg_evt_transport', 'Transport'),
    ('esg_cat_kitchen', 'Kitchen'),
]


class CrmLeadEventBrief(models.Model):
    _inherit = 'crm.lead'

    esg_evt_menu_pref_auto = fields.Text(copy=False)
    esg_evt_dietary_auto = fields.Text(copy=False)
    esg_evt_brief_missing = fields.Char(string='Still to fill', compute='_compute_esg_evt_brief_missing')
    esg_menu_sets_label = fields.Char(string='Menu Sets', compute='_compute_esg_menu_brief')
    esg_menu_price_guest = fields.Monetary(string='Price per Guest', compute='_compute_esg_menu_brief',
                                           currency_field='company_currency')
    esg_client_menu_dishes_html = fields.Html(string='Client Menu Dishes', compute='_compute_esg_menu_brief',
                                              sanitize=False)
    esg_menu_guests = fields.Integer(related='esg_menu_current_id.guests', string='Guests on the Menu')
    esg_menu_estimate = fields.Monetary(string='Estimate', compute='_compute_esg_menu_brief',
                                        currency_field='company_currency')

    @api.depends(lambda self: [f for f, _l in BRIEF_TODO if f in self._fields])
    def _compute_esg_evt_brief_missing(self):
        for lead in self:
            missing = []
            for f, label in BRIEF_TODO:
                if f not in lead._fields:
                    continue
                empty = lead[f] < 2 if f == 'esg_evt_guests' else not lead[f]
                if empty:
                    missing.append(_(label))
            lead.esg_evt_brief_missing = ', '.join(missing)

    @api.depends('esg_menu_proposal_ids.state', 'esg_menu_proposal_ids.price_per_guest',
                 'esg_menu_proposal_ids.guests', 'esg_menu_proposal_ids.choice_ids',
                 'esg_menu_proposal_ids.client_notes')
    def _compute_esg_menu_brief(self):
        for lead in self:
            p = lead.esg_menu_current_id
            lead.esg_menu_sets_label = ', '.join((p.selected_package_ids or p.selected_package_id).mapped('name'))
            lead.esg_menu_price_guest = p.price_per_guest or p.price_per_head if p else 0.0
            lead.esg_menu_estimate = p.offer_amount if p else 0.0
            lead.esg_client_menu_dishes_html = p._esg_lead_menu_html(header=True) \
                if p and p.state in ('submitted', 'applied') else False

    def _esg_brief_from_menu(self, proposal):
        """Write what the client's menu tells us onto the event brief."""
        self.ensure_one()
        vals = {}
        if proposal.guests > 1 and self.esg_evt_guests < 2:
            vals['esg_evt_guests'] = proposal.guests
        if not self.esg_evt_pricing:
            vals['esg_evt_pricing'] = 'per_head'
        pref = proposal._esg_brief_menu_text()
        if pref and (not (self.esg_evt_menu_preference or '').strip()
                     or self.esg_evt_menu_preference == self.esg_evt_menu_pref_auto):
            vals['esg_evt_menu_preference'] = pref
        vals['esg_evt_menu_pref_auto'] = pref
        diet = proposal._esg_brief_dietary_text()
        if diet and (not (self.esg_cat_dietary_notes or '').strip()
                     or self.esg_cat_dietary_notes == self.esg_evt_dietary_auto):
            vals['esg_cat_dietary_notes'] = diet
        vals['esg_evt_dietary_auto'] = diet
        self.write(vals)

    def action_esg_brief_from_menu(self):
        for lead in self:
            if lead.esg_menu_current_id.state in ('submitted', 'applied'):
                lead._esg_brief_from_menu(lead.esg_menu_current_id)
        return True


class EsgMenuProposalBrief(models.Model):
    _inherit = 'esg.menu.proposal'

    def _esg_brief_menu_text(self):
        self.ensure_one()
        if not self.choice_ids:
            return ''
        sets = ' + '.join((self.selected_package_ids or self.selected_package_id).mapped('name'))
        lines = [_('Client menu %(p)s: %(sets)s', p=self.name, sets=sets)]
        for course in self._esg_receipt_courses():
            if course['combo']:
                names = ['%s (%s)' % (i['name'], ', '.join(i['parts'])) for i in course['items']]
            else:
                names = [i['name'] for i in course['items']]
            lines.append('%s%s: %s' % (course['name'], _(' (included)') if course['fixed'] else '',
                                       ', '.join(names)))
        return '\n'.join(lines)

    def _esg_brief_dietary_text(self):
        self.ensure_one()
        dishes = self.choice_ids.dish_id
        if not dishes:
            return ''
        parts = []
        veg = dishes.filtered('is_veg')
        parts.append(_('%(v)s of %(n)s dishes chosen are vegetarian.', v=len(veg), n=len(dishes)))
        if self.client_notes:
            parts.append(_('Client notes: %s', self.client_notes.strip()))
        return '\n'.join(parts)

    def action_apply_to_lead(self):
        result = super().action_apply_to_lead()
        for proposal in self:
            proposal.lead_id._esg_brief_from_menu(proposal)
        return result
