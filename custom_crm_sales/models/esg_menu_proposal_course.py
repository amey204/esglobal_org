"""Which courses the client gets on an event menu, and how many dishes they pick in each.

The sales user decides per proposal: welcome drink, starter, soup, main course, dessert, drinks ...
A course switched off disappears from the client page (its common items too); "Client Picks" overrides
how many dishes the client chooses in that course in every menu set offered.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class EsgMenuProposalCourse(models.Model):
    _name = 'esg.menu.proposal.course'
    _description = 'Event Menu Course for the Client'
    _order = 'sequence, id'

    proposal_id = fields.Many2one('esg.menu.proposal', required=True, ondelete='cascade', index=True)
    course_id = fields.Many2one('esg.catering.course', string='Course', required=True, ondelete='cascade',
                                domain="[('service_kind', 'in', ('event', 'both'))]")
    sequence = fields.Integer(related='course_id.sequence', store=True)
    included = fields.Boolean(string='Offer to Client', default=True)
    picks = fields.Integer(string='Max Picks', help='Most dishes the client may choose in this course, across all '
                                                    'menu sets they combine. 0 = no limit.')
    set_picks = fields.Char(compute='_compute_set_picks', string='In the Menu Sets')
    note = fields.Char(string='Note to Client')

    _course_unique = models.Constraint('UNIQUE(proposal_id, course_id)', 'This course is already listed.')

    @api.depends('course_id', 'proposal_id.package_ids.slot_ids.choose_qty')
    def _compute_set_picks(self):
        for line in self:
            parts = []
            for package in line.proposal_id.package_ids:
                slots = package.slot_ids.filtered(lambda s: s.course_id == line.course_id)
                if slots:
                    qty = sum(0 if s.fixed else (1 if s.kind == 'builder' else s.choose_qty) for s in slots)
                    parts.append('%s: %s' % (package.name, _('included') if not qty else qty))
            line.set_picks = ' · '.join(parts)

    @api.constrains('picks')
    def _check_picks(self):
        for line in self:
            if line.picks < 0:
                raise ValidationError(_('Client picks cannot be negative.'))


class EsgMenuProposalCourses(models.Model):
    _inherit = 'esg.menu.proposal'

    selected_package_ids = fields.Many2many('esg.menu.package', 'esg_menu_proposal_selected_pkg_rel', 'proposal_id',
                                            'package_id', string='Menu Sets Combined', readonly=True)

    course_line_ids = fields.One2many('esg.menu.proposal.course', 'proposal_id', string='Courses for the Client')

    # ------------------------------------------------------------------ rules used by the page and the submit
    def _esg_course_line(self, slot):
        return self.course_line_ids.filtered(lambda l: l.course_id == slot.course_id)[:1] if slot.course_id else False

    def _esg_slot_included(self, slot):
        line = self._esg_course_line(slot)
        return not line or line.included

    def _esg_slots(self, package):
        """The package's courses this client gets."""
        self.ensure_one()
        return package.slot_ids.filtered(lambda s: self._esg_slot_included(s))

    def _esg_picks(self, slot):
        """Dishes the client picks in a slot: the proposal's override, capped by the dishes available."""
        self.ensure_one()
        line = self._esg_course_line(slot)
        if not line or not line.picks or slot.fixed or slot.kind != 'pick':
            return slot.choose_qty
        return min(line.picks, len(slot.dish_ids)) if slot.dish_ids else line.picks

    def _esg_slot_limit(self, slot):
        """Most dishes the client may pick in this slot's course (0 = no limit), set on the proposal."""
        line = self._esg_course_line(slot)
        return line.picks if line and line.picks > 0 and not slot.fixed and slot.kind == 'pick' else 0

    def _esg_slot_note(self, slot):
        line = self._esg_course_line(slot)
        return (line.note if line else '') or slot.note

    # ------------------------------------------------------------------ course list
    def _esg_sync_courses(self):
        """One line per course found in the menu sets offered (kept when already there)."""
        for proposal in self:
            courses = proposal.package_ids.slot_ids.course_id.filtered(
                lambda c: c.service_kind in ('event', 'both')
                and (not c.company_ids or proposal.company_id in c.company_ids))
            existing = proposal.course_line_ids.course_id
            new = courses - existing
            if new:
                proposal.course_line_ids = [(0, 0, {'course_id': c.id}) for c in new]

    @api.model_create_multi
    def create(self, vals_list):
        proposals = super().create(vals_list)
        proposals._esg_sync_courses()
        return proposals

    def write(self, vals):
        result = super().write(vals)
        if 'package_ids' in vals:
            self._esg_sync_courses()
        return result

    def action_esg_load_courses(self):
        self._esg_sync_courses()
        return True


class EsgMenuProposalReceipt(models.Model):
    _inherit = 'esg.menu.proposal'

    def _esg_receipt_courses(self):
        """The saved menu, by course, for the client's confirmation: [{name, items: [{...}]}]."""
        self.ensure_one()
        order, groups = [], {}
        for choice in self.choice_ids.sorted(lambda c: ((c.slot_id.course_id.sequence or 50), c.slot_id.sequence, c.id)):
            slot = choice.slot_id
            if slot.kind == 'builder':
                key, label = ('b', slot.id), slot.name
            elif slot.fixed:
                key, label = ('f', slot.course_id.id or slot.id), slot.name
            else:
                key, label = ('c', slot.course_id.id or slot.id), slot.course_id.name or slot.name
            if key not in groups:
                groups[key] = {'name': label, 'fixed': bool(slot.fixed), 'items': [], 'combo': slot.kind == 'builder'}
                order.append(key)
            group = groups[key]
            if group['combo']:
                if not group['items']:
                    group['items'].append({'name': choice.combo_name or slot.name, 'parts': []})
                group['items'][0]['parts'].append(choice.dish_id.name)
                continue
            group['items'].append({
                'name': choice.dish_id.name, 'veg': choice.dish_id.is_veg,
                'options': ' · '.join(choice.option_ids.mapped('name')),
                'recipe': choice.recipe_summary or '',
            })
        return [groups[k] for k in order]

    def action_send(self):
        for proposal in self:
            lead = proposal.lead_id
            guests = lead._esg_guest_count() if lead else 0
            if guests > 1:
                # The enquiry's guest count is the one the quotation uses.
                if proposal.guests != guests:
                    proposal.guests = guests
            elif proposal.guests > 1 and lead and 'esg_evt_guests' in lead._fields:
                # Entered on the proposal only: carry it to the enquiry so both say the same.
                lead.esg_evt_guests = proposal.guests
            if not proposal.guests or proposal.guests < 2:
                raise UserError(_('Enter the number of guests (on this proposal or the enquiry\'s Catering Requirements) '
                                         'before sending the menu: prices and totals depend on it.'))
        return super().action_send()


class CrmLeadClientMenu(models.Model):
    """The client's menu on the lead itself, from the moment it is submitted.

    The applied dishes live in the Pre-quote tab, which only an opportunity shows, so on a lead the
    submitted menu was out of sight. This tab shows the current proposal as the client saw it.
    """
    _inherit = 'crm.lead'

    esg_menu_current_id = fields.Many2one('esg.menu.proposal', string='Current Menu Proposal',
                                          compute='_compute_esg_client_menu')
    esg_menu_current_state = fields.Selection(related='esg_menu_current_id.state', string='Menu Status')
    esg_menu_locked = fields.Boolean(related='esg_menu_current_id.esg_locked', string='Menu Final')
    esg_menu_client_edit = fields.Boolean(related='esg_menu_current_id.esg_client_edit_allowed', string='Client May Edit')
    esg_menu_change_request = fields.Text(related='esg_menu_current_id.esg_change_request', string='Menu Change Requested')
    esg_menu_change_requested_at = fields.Datetime(related='esg_menu_current_id.esg_change_requested_at',
                                                   string='Menu Change Requested On')

    def action_esg_menu_edit_backend(self):
        self.ensure_one()
        return self.esg_menu_current_id.action_esg_edit_menu_backend()

    def action_esg_menu_allow_client_edit(self):
        self.ensure_one()
        return self.esg_menu_current_id.action_esg_allow_client_edit()

    def action_esg_menu_lock_client(self):
        self.ensure_one()
        return self.esg_menu_current_id.action_esg_withdraw_client_edit()
    esg_client_menu_html = fields.Html(string='Client Menu', compute='_compute_esg_client_menu',
                                       sanitize=False)

    @api.depends('esg_menu_proposal_ids.state', 'esg_menu_proposal_ids.choice_ids',
                 'esg_menu_proposal_ids.client_notes', 'esg_menu_proposal_ids.guests')
    def _compute_esg_client_menu(self):
        for lead in self:
            proposal = lead._esg_current_menu_proposal() if lead.id else self.env['esg.menu.proposal']
            lead.esg_menu_current_id = proposal
            lead.esg_client_menu_html = proposal._esg_lead_menu_html() if proposal else False

    def action_esg_open_menu_proposal(self):
        self.ensure_one()
        if not self.esg_menu_current_id:
            return self.action_esg_menu_proposal()
        return {'type': 'ir.actions.act_window', 'res_model': 'esg.menu.proposal',
                'res_id': self.esg_menu_current_id.id, 'view_mode': 'form', 'target': 'current'}

    def action_esg_apply_client_menu(self):
        self.ensure_one()
        self.esg_menu_current_id.action_apply_to_lead()
        return True


class EsgMenuProposalLeadHtml(models.Model):
    _inherit = 'esg.menu.proposal'

    def _esg_lead_menu_html(self, header=True):
        """The client's menu for the back office: summary chips, then the courses as cards."""
        from markupsafe import escape as e
        self.ensure_one()
        states = dict(self._fields['state'].selection)
        if self.state not in ('submitted', 'applied'):
            return ('<div class="text-muted">%s <b>%s</b>: %s</div>' % (
                e(_('Menu proposal')), e(self.name),
                e(_('the client has not submitted a menu yet (%s).') % states.get(self.state, ''))))
        cur = self.currency_id.name or ''
        out = []
        if header:
            sets = (self.selected_package_ids or self.selected_package_id).mapped('name')
            submitted = fields.Datetime.context_timestamp(self, self.submitted_at).strftime('%d %b %Y, %H:%M') \
                if self.submitted_at else ''
            chips = [
                (_('Menu sets'), ' + '.join(sets) or '-'),
                (_('Guests'), '{:,}'.format(self.guests)),
                (_('Per guest'), '{:,.2f} {}'.format(self.price_per_guest or self.price_per_head, cur)),
                (_('Estimate'), '{:,.2f} {}'.format(self.offer_amount, cur)),
                (_('Submitted'), '%s%s' % (submitted, (' by %s' % self.submitted_by) if self.submitted_by else '')),
            ]
            out.append('<div class="d-flex flex-wrap gap-2 mb-3">%s</div>' % ''.join(
                '<div class="border rounded px-3 py-2" style="min-width:140px">'
                '<div class="text-muted small text-uppercase" style="letter-spacing:.04em">%s</div>'
                '<div class="fw-semibold">%s</div></div>' % (e(k), e(v)) for k, v in chips))
            if self.guests < 2:
                out.append('<div class="alert alert-warning py-2">%s</div>' % e(_(
                    'Guest count on the menu is %s. Enter the Guest Count under Catering Requirements; the '
                    'estimate uses it.') % self.guests))
        courses = self._esg_receipt_courses()
        veg = '<span class="text-success ms-1" title="%s"><i class="fa fa-leaf"/></span>' % e(_('Vegetarian'))
        cards, included = [], []
        for course in courses:
            if course['fixed']:
                included += course['items']
                continue
            items = []
            for item in course['items']:
                if course['combo']:
                    items.append('<li class="mb-1"><span class="fw-semibold">%s</span>'
                                 '<div class="small text-muted">%s</div></li>' % (
                                     e(item['name']), e(' + '.join(item['parts']))))
                    continue
                extra = ' · '.join(x for x in (item.get('options'), item.get('recipe')) if x)
                items.append('<li class="mb-1">%s%s%s</li>' % (
                    e(item['name']), veg if item.get('veg') else '',
                    '<span class="small text-muted ms-2">%s</span>' % e(extra) if extra else ''))
            cards.append('<div class="col-12 col-md-6 col-xl-4"><div class="border rounded h-100 p-3">'
                         '<div class="d-flex justify-content-between align-items-baseline mb-2">'
                         '<span class="fw-bold text-uppercase small" style="letter-spacing:.05em">%s</span>'
                         '<span class="badge rounded-pill text-bg-light border">%s</span></div>'
                         '<ul class="list-unstyled mb-0">%s</ul></div></div>' % (
                             e(course['name']), len(course['items']), ''.join(items)))
        out.append('<div class="row g-3 mb-3">%s</div>' % ''.join(cards))
        if included:
            out.append('<div class="mb-3"><span class="fw-bold text-uppercase small me-2" style="letter-spacing:.05em">'
                       '%s</span>%s</div>' % (e(_('Served with every menu')), ', '.join(
                           '%s%s' % (e(i['name']), veg if i.get('veg') else '') for i in included)))
        if self.client_notes:
            out.append('<div class="border-start border-3 border-warning ps-3 py-1">'
                       '<div class="fw-bold small text-uppercase" style="letter-spacing:.05em">%s</div>'
                       '<div style="white-space:pre-line">%s</div></div>' % (e(_("Client's notes")), e(self.client_notes)))
        return ''.join(out)


class EsgMenuProposalLock(models.Model):
    """The client may change the menu until the quotation is signed; after that nobody can.

    Signed means a quotation of the enquiry carries the client's signature, or was confirmed.
    Until then a menu already applied to the enquiry can still be changed from the client link:
    the change is applied to the enquiry again and the salesperson is told to update the quotation.
    """
    _inherit = 'esg.menu.proposal'

    esg_locked = fields.Boolean(string='Locked (quotation signed)', compute='_compute_esg_locked')
    esg_client_edit_allowed = fields.Boolean(
        string='Client May Edit', tracking=True, copy=False,
        help='A submitted menu is locked for the client. Sales opens it for one change; it locks again '
             'when the client resubmits.')
    esg_change_request = fields.Text(string='Change Requested by Client', readonly=True, copy=False)
    esg_change_requested_at = fields.Datetime(string='Change Requested On', readonly=True, copy=False)

    _ESG_LOCKED_FIELDS = {'guests', 'package_ids', 'course_line_ids', 'choice_ids', 'selected_package_id',
                          'selected_package_ids', 'state', 'client_notes', 'price_per_guest',
                          'food_cost_per_guest', 'submitted_at', 'submitted_by', 'lead_id'}

    def _compute_esg_locked(self):
        for proposal in self:
            proposal.esg_locked = proposal.lead_id._esg_menu_signed() if proposal.lead_id else False

    def _esg_assert_unlocked(self):
        for proposal in self:
            if proposal.lead_id and proposal.lead_id.sudo()._esg_menu_signed():
                raise UserError(_('The quotation for %(lead)s has been signed: the menu is final and can no '
                                  'longer be changed.', lead=proposal.lead_id.name))

    @api.model_create_multi
    def create(self, vals_list):
        leads = self.env['crm.lead'].browse([v['lead_id'] for v in vals_list if v.get('lead_id')])
        for lead in leads.sudo():
            if lead._esg_menu_signed():
                raise UserError(_('The quotation for %(lead)s has been signed: the menu is final and no new '
                                  'menu proposal can be started.', lead=lead.name))
        return super().create(vals_list)

    def write(self, vals):
        if self._ESG_LOCKED_FIELDS & set(vals) and not self.env.context.get('esg_menu_lock_bypass'):
            self._esg_assert_unlocked()
        return super().write(vals)

    def _esg_client_can_edit(self, staff=False):
        """A submitted menu opens again only for the sales team, or for the client once sales allows it."""
        self.ensure_one()
        me = self.sudo()
        return me.state in ('submitted', 'applied') and not me.esg_locked and \
            bool(staff or me.esg_client_edit_allowed)

    def action_esg_allow_client_edit(self):
        self._esg_assert_unlocked()
        for proposal in self:
            if proposal.state not in ('submitted', 'applied'):
                raise UserError(_('The client has not submitted a menu yet; the link is already open.'))
            proposal.esg_client_edit_allowed = True
            proposal.message_post(body=_('%s opened the menu for the client to change. It locks again when the '
                                         'client resubmits.', self.env.user.name), subtype_xmlid='mail.mt_note')
        return True

    def action_esg_withdraw_client_edit(self):
        self.write({'esg_client_edit_allowed': False})
        return True

    def action_esg_edit_menu_backend(self):
        """Sales changes the menu on the client page itself, on behalf of the client."""
        self.ensure_one()
        self._esg_assert_unlocked()
        return self.action_copy_link()

    def _esg_client_request_change(self, text):
        self.ensure_one()
        text = (text or '').strip()[:2000]
        if not text:
            raise UserError(_('Tell us what you would like to change.'))
        self._esg_assert_unlocked()
        self.write({'esg_change_request': text, 'esg_change_requested_at': fields.Datetime.now()})
        body = _('The client asked to change the menu (%(p)s): %(t)s', p=self.name, t=text)
        self.message_post(body=body, subtype_xmlid='mail.mt_note')
        lead = self.lead_id
        if lead:
            lead.message_post(body=body, subtype_xmlid='mail.mt_note')
            summary = _('Client asked to change the menu')
            if not lead.activity_ids.filtered(lambda a: a.summary == summary):
                lead.activity_schedule('mail.mail_activity_data_todo', user_id=lead.user_id.id or self.env.uid,
                                       summary=summary, note=text)
        return True

    def _esg_client_submit(self, *args, **kwargs):
        self._esg_assert_unlocked()
        staff = self.env.context.get('esg_staff_edit')
        for proposal in self:
            if proposal.state in ('submitted', 'applied') and not proposal.esg_client_edit_allowed and not staff:
                raise UserError(_('Your menu has been submitted and is locked. Use "Request a change" and our '
                                  'team will update it or open it for you.'))
        was_applied = self.filtered(lambda p: p.state == 'applied')
        if was_applied:
            # Re-open for the submit: the change goes through the same checks as a first submit.
            super(EsgMenuProposalLock, was_applied).write({'state': 'submitted'})
        try:
            result = super()._esg_client_submit(*args, **kwargs)
        except Exception:
            if was_applied:
                super(EsgMenuProposalLock, was_applied).write({'state': 'applied'})
            raise
        super(EsgMenuProposalLock, self).write({'esg_client_edit_allowed': False, 'esg_change_request': False,
                                                'esg_change_requested_at': False})
        if staff:
            for proposal in self:
                proposal.message_post(body=_('Menu changed by %s on behalf of the client.', staff),
                                      subtype_xmlid='mail.mt_note')
        for proposal in was_applied:
            proposal.action_apply_to_lead()
            lead = proposal.lead_id
            quoted = lead.order_ids.filtered(lambda o: o.state != 'cancel')
            lead.message_post(body=_('The client changed the menu after it was applied (%(p)s). The enquiry menu '
                                     'and BOQ are updated.%(q)s', p=proposal.name,
                                     q=_(' Update the quotation %s before it is signed.') % ', '.join(quoted.mapped('name'))
                                     if quoted else ''))
            if quoted and not lead.activity_ids.filtered(
                    lambda a: a.summary == _('Client changed the menu: update the quotation')):
                lead.activity_schedule('mail.mail_activity_data_todo', user_id=lead.user_id.id or self.env.uid,
                                       summary=_('Client changed the menu: update the quotation'))
        return result

    def action_apply_to_lead(self):
        self._esg_assert_unlocked()
        return super().action_apply_to_lead()

    def action_cancel(self):
        self._esg_assert_unlocked()
        return super().action_cancel()


class CrmLeadMenuSigned(models.Model):
    _inherit = 'crm.lead'

    def _esg_menu_signed(self):
        """A quotation of this enquiry is signed by the client, or confirmed."""
        self.ensure_one()
        orders = self.sudo().order_ids.filtered(lambda o: o.state != 'cancel')
        return bool(orders.filtered(lambda o: o.signature or o.state == 'sale'
                                    or ('signed_on' in o._fields and o.signed_on)))
