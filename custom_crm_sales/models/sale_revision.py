from markupsafe import Markup
from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

_REVISION_WRITE_TOKEN = object()

class SaleOrderRevision(models.Model):
    _inherit = 'sale.order'

    esg_revision_root_id = fields.Many2one('sale.order', string='Original Quotation', copy=False, readonly=True, ondelete='restrict', index=True)
    esg_revision_number = fields.Integer(string='Revision Number', copy=False, readonly=True)
    esg_revision_label = fields.Char(string='Revision', compute='_compute_revision_label')
    esg_revision_reason = fields.Text(string='Change Reason', copy=False, readonly=True)
    esg_revision_source = fields.Selection([('internal', 'Internal'), ('customer', 'Customer Portal')], string='Revision Source', copy=False, readonly=True)
    esg_revision_customer_id = fields.Many2one('res.partner', string='Customer Requester', copy=False, readonly=True)
    esg_revision_created_on = fields.Datetime(string='Revision Date', copy=False, readonly=True)
    esg_revision_created_by = fields.Many2one('res.users', string='Revision Requested By', copy=False, readonly=True)
    esg_revision_superseded = fields.Boolean(string='Superseded', copy=False, readonly=True)
    esg_revision_ids = fields.Many2many('sale.order', compute='_compute_revision_ids', string='Revision History')
    esg_revision_approval_status = fields.Char(string='Current Approval Status', compute='_compute_revision_approval')
    esg_revision_approved_by = fields.Char(string='Approved By', compute='_compute_revision_approval')
    esg_revision_cycles = fields.Integer(
        string='Approval Cycles Count', copy=False, readonly=True, default=0,
        help='How many times THIS revision has been submitted for approval - starts at 0 and '
             'increments on every Submit for Approval, so an internal Reject or Request Changes '
             'followed by a resubmit shows as further cycles on the same revision, not a new one. '
             'Technical counter behind esg_revision_cycles_label; not shown directly on any view.',
    )
    esg_revision_cycles_label = fields.Char(string='Approval Cycles', compute='_compute_revision_approval')

    @api.depends('esg_revision_number')
    def _compute_revision_label(self):
        for order in self:
            order.esg_revision_label = 'Rev-%02d' % order.esg_revision_number

    def _compute_revision_ids(self):
        for order in self:
            root = order.esg_revision_root_id or order
            order.esg_revision_ids = root | self.search([('esg_revision_root_id', '=', root.id)], order='esg_revision_number,id')

    def _compute_revision_approval(self):
        for order in self:
            status = order['dyn_approval_state'] if 'dyn_approval_state' in order._fields else False
            if 'dyn_approval_request_id' in order._fields:
                # Show only the approval summary of an already accessible order;
                # do not require salespeople to access the approval request model.
                request = order.sudo().dyn_approval_request_id
                if request and request.state == 'cancelled':
                    status = 'cancelled'
            order.esg_revision_approval_status = status or _('Not configured')
            names = []
            if 'dyn_approval_history_ids' in order._fields:
                names = order.sudo().dyn_approval_history_ids.filtered(lambda row: row.state == 'approved').mapped('approver_id.name')
            order.esg_revision_approved_by = ', '.join(dict.fromkeys(names))
            order.esg_revision_cycles_label = (
                _('1 approval cycle') if order.esg_revision_cycles == 1
                else _('%s approval cycles', order.esg_revision_cycles)
            )

    esg_can_request_changes = fields.Boolean(
        string='Can Request Changes', compute='_compute_can_request_changes',
    )

    @api.depends(lambda model: ['state', 'esg_revision_superseded'] + [name for name in ('dyn_approval_state', 'can_dyn_approve_current') if name in model._fields])
    @api.depends_context('uid')
    def _compute_can_request_changes(self):
        for order in self:
            order.esg_can_request_changes = bool(
                order.state in ('draft', 'sent') and not order.esg_revision_superseded
                and 'dyn_approval_state' in order._fields
                and order['dyn_approval_state'] == 'pending'
                and 'can_dyn_approve_current' in order._fields
                and order['can_dyn_approve_current']
            )

    def _esg_check_change_request_allowed(self):
        self.invalidate_recordset(['esg_can_request_changes'])
        if any(not order.esg_can_request_changes for order in self):
            raise UserError(_('Only the current approver can request changes while this quotation is pending approval.'))

    def _esg_check_revision_editable(self):
        if self.filtered('esg_revision_superseded'):
            raise UserError(_('This quotation has been superseded. Open the latest revision from Revision History.'))

    def action_esg_change_request(self):
        self.ensure_one()
        self.check_access('write')
        self._esg_check_revision_editable()
        self._esg_check_change_request_allowed()
        if self.state not in ('draft', 'sent'):
            raise UserError(_('Change requests are available only for draft or sent quotations.'))
        return {'type': 'ir.actions.act_window', 'name': _('Change Request'),
                'res_model': 'esg.sale.change.request', 'view_mode': 'form', 'target': 'new',
                'context': {'default_order_id': self.id}}

    esg_can_log_revised_quotation = fields.Boolean(
        string='Can Log Revised Quotation', compute='_compute_can_log_revised_quotation',
    )

    @api.depends('state', 'esg_revision_superseded')
    def _compute_can_log_revised_quotation(self):
        for order in self:
            # Matches the artifact's own gate exactly: the "Client response" panel
            # that holds this button is wrapped in `qSent` (state === 'sent'), not
            # 'draft' - there is nothing to negotiate on a quotation the customer
            # has not actually seen yet. Reaching 'sent' already guarantees
            # approval is complete when one is configured (the native Send button
            # itself is blocked until dyn_approval_state == 'approved' - see
            # dynamic_approval_workflow's invisible condition on quotation_send),
            # so no separate approval-state check is needed here.
            order.esg_can_log_revised_quotation = bool(
                order.state == 'sent' and not order.esg_revision_superseded
            )

    def action_esg_revised_quotation(self):
        """"Revised quotation" / "Negotiate" from the quote screen's own Client
        Response panel - staff log what the customer asked for over the phone/
        email (same mechanism and gate as a customer portal change request,
        _esg_customer_can_request_changes, not the approver-only gate above),
        without needing the customer to use the portal themselves. Opens the
        SAME wizard as Request Changes; its "Revised Quotation" button there
        is what actually creates the next revision."""
        self.ensure_one()
        self.check_access('write')
        self._esg_check_revision_editable()
        if self.state != 'sent':
            raise UserError(_('A revised quotation can only be created once this quotation has been sent to the customer.'))
        return {'type': 'ir.actions.act_window', 'name': _('Revised Quotation'),
                'res_model': 'esg.sale.change.request', 'view_mode': 'form', 'target': 'new',
                'context': {'default_order_id': self.id}}

    def _esg_create_revision(self, reason, customer_request=False, customer_partner=None):
        self.ensure_one()
        self.check_access('write')
        reason = (reason or '').strip()
        if not reason:
            raise UserError(_('Enter the reason for the requested changes.'))
        root = self.esg_revision_root_id or self
        root.check_access('read')
        # Serialize revision allocation for this quotation family.
        self.env.cr.execute('SELECT id FROM sale_order WHERE id = %s FOR UPDATE', [root.id])
        self.invalidate_recordset()
        self._esg_check_revision_editable()
        if customer_request:
            if not self._esg_customer_can_request_changes():
                raise UserError(_('Change requests require the current unconfirmed quotation without an active or completed payment.'))
        else:
            self._esg_check_change_request_allowed()
        if self.state not in ('draft', 'sent'):
            raise UserError(_('A confirmed or cancelled order cannot be revised.'))
        family = root | self.search([('esg_revision_root_id', '=', root.id)])
        number = max(family.mapped('esg_revision_number')) + 1
        name = '%s Rev-%02d' % (root.name, number)
        values = {'name': name, 'state': 'draft', 'esg_revision_root_id': root.id,
                  'esg_revision_number': number, 'esg_revision_reason': reason,
                  'esg_revision_cycles': 0, 'esg_revision_created_on': fields.Datetime.now(),
                  'esg_revision_created_by': self.env.uid, 'esg_revision_superseded': False}
        values.update(esg_revision_source='customer' if customer_request else 'internal',
                      esg_revision_customer_id=customer_partner.id if customer_request and customer_partner else False)
        # The job anchor fields are copy=False (a duplicated order must not
        # inherit another order's job), but a revision is the same deal: it
        # keeps the vessel / building, voyage and site of the quotation it
        # revises. The job itself (esg_job_id, linkage) is never carried.
        for field_name in ('esg_job_anchor_kind', 'esg_job_anchor_id', 'esg_job_voyage',
                           'esg_job_site', 'esg_job_scope'):
            if field_name in self._fields and self[field_name]:
                value = self[field_name]
                values[field_name] = value.id if hasattr(value, '_name') else value
        # Approval and customer signature must never carry into a revised offer.
        for field_name, value in [('dyn_approval_state', 'draft'), ('dyn_approval_request_id', False),
                                  ('signature', False), ('signed_by', False), ('signed_on', False),
                                  ('access_token', False)]:
            if field_name in self._fields:
                values[field_name] = value
        source_opportunity_id = self.opportunity_id.id if 'opportunity_id' in self._fields else False
        if 'opportunity_id' in self._fields:
            # Passing opportunity_id through copy()/create() here would (re-)run the
            # unrelated pre-quote-completion gate (enquiry_prequote.py's create()
            # override) against the opportunity - irrelevant to, and must never block,
            # revising an ALREADY-existing quotation. Create without it, then set it
            # directly below; the opportunity link itself is guaranteed dynamically
            # (never a hardcoded id) by _esg_check_revision_opportunity_matches_root.
            values['opportunity_id'] = False
        revised = self.with_context(
            esg_revision_write_token=_REVISION_WRITE_TOKEN,
            # Narrowly scoped to this one create() call: opportunity_id is
            # momentarily False above (root_id is already set), which would
            # otherwise trip _esg_check_revision_opportunity_matches_root before
            # the unconditional SQL fix-up below ever runs. Deliberately NOT
            # folded into esg_revision_write_token itself, which also guards
            # ordinary writes - a write changing opportunity_id away from the
            # root must still be rejected even under that token.
            esg_revision_opportunity_pending=True,
        ).copy(values)
        if source_opportunity_id:
            self.env.cr.execute('UPDATE sale_order SET opportunity_id = %s WHERE id = %s', [source_opportunity_id, revised.id])
            revised.invalidate_recordset(['opportunity_id'])
        if 'dyn_approval_request_id' in self._fields:
            request = self.dyn_approval_request_id
            # The caller already has write access to this quotation. Cancel only
            # its own obsolete pending request, never another record's approval.
            if request and request.sudo().state == 'pending':
                if request.sudo().res_model == self._name and request.sudo().res_id == self.id:
                    request.sudo().action_cancel()
        context = self._approval_write_context() if hasattr(self, '_approval_write_context') else {}
        self.with_context(**context, esg_revision_write_token=_REVISION_WRITE_TOKEN).write({'esg_revision_superseded': True})
        requester = customer_partner.display_name if customer_request and customer_partner else self.env.user.display_name
        body = Markup('<p>Change request by <strong>%s</strong>: <strong>%s</strong> created from <strong>%s</strong>.</p><p>Reason: %s</p><p>The previous revision is read-only. The new quotation must be reviewed and approved before sending.</p>') % (requester, revised.name, self.name, reason)
        self.message_post(body=body, subtype_xmlid='mail.mt_note')
        revised.message_post(body=body, subtype_xmlid='mail.mt_note')
        revised._esg_notify_change_request(reason, customer_request=customer_request)
        family.invalidate_recordset(['esg_revision_ids'])
        return revised

    def _esg_notify_change_request(self, reason, customer_request=False):
        """Push a direct, guaranteed notification - a to-do activity plus a Discuss
        inbox push - to whoever is CURRENTLY "Assigned To" on this order (read live,
        so it always tracks a reassignment rather than whoever created it). A plain
        chatter note alone only reaches followers, which may not include them.
        Used for both the customer-portal revision flow and the internal
        approver-driven "Request Changes" (which stays on the SAME revision -
        see action_request_changes below)."""
        self.ensure_one()
        assignee = self.user_id
        if not (assignee and assignee.active):
            return
        summary = _('Customer requested quotation changes') if customer_request else _('Approver requested quotation changes')
        self.activity_schedule('mail.mail_activity_data_todo', user_id=assignee.id, summary=summary, note=_('Reason: %s', reason))
        message = self.sudo().message_post(
            body=_('%(summary)s: %(reason)s', summary=summary, reason=reason),
            subtype_xmlid='mail.mt_note', notify_skip_followers=True,
        )
        self.sudo()._notify_thread_by_inbox(message, [{'id': assignee.partner_id.id, 'uid': assignee.id, 'notif': 'inbox'}])

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get('esg_revision_write_token') is not _REVISION_WRITE_TOKEN:
            if any(any(value for name, value in vals.items() if name.startswith('esg_revision_')) for vals in vals_list):
                raise UserError(_('Use Change Request to create quotation revisions.'))
        return super().create(vals_list)

    def write(self, vals):
        if any(name.startswith('esg_revision_') for name in vals):
            if self.env.context.get('esg_revision_write_token') is not _REVISION_WRITE_TOKEN:
                raise UserError(_('Revision metadata can only be changed by the Change Request workflow.'))
        if vals == {'state': 'cancel'}:
            return super().write(vals)
        business_fields = [name for name in vals if not name.startswith(('dyn_', 'message_', 'activity_', 'esg_revision_')) and name != 'access_token']
        if business_fields:
            self._esg_check_revision_editable()
        protected = {'name','state','partner_id','pricelist_id','currency_id','payment_term_id','validity_date','order_line','note','signature','signed_by','signed_on','opportunity_id'}
        if protected.intersection(vals) or any(name.startswith('esg_') and not name.startswith('esg_revision_') for name in vals):
            self._esg_check_revision_editable()
        return super().write(vals)

    def unlink(self):
        history_delete = self.env.user.has_group('base.group_system') or (self.env.context.get('esg_revision_history_delete') and self.env.user.has_group('sales_team.group_sale_manager'))
        if not history_delete and self.filtered(lambda order: order.esg_revision_root_id or order.esg_revision_superseded):
            raise UserError(_('Quotation revisions must be retained for their history.'))
        return super().unlink()

    @api.constrains('opportunity_id', 'esg_revision_root_id')
    def _esg_check_revision_opportunity_matches_root(self):
        """A revision must always stay linked to the SAME opportunity as the
        quotation it was revised from - enforced here, dynamically, for every
        future write to either field (not just the create path in
        _esg_create_revision), so this can never silently drift no matter what
        code ends up creating or editing a revision.

        Skipped only under the narrow esg_revision_opportunity_pending context:
        _esg_create_revision itself briefly creates the new record with
        opportunity_id unset (to avoid re-running the unrelated pre-quote-completion
        gate - see the comment there) before unconditionally setting the correct
        value right after via direct SQL, in the SAME transaction - that fix-up is
        itself the authoritative guarantee for this one call. Everything else,
        including ordinary writes made under the broader esg_revision_write_token,
        is still fully guarded.
        """
        if self.env.context.get('esg_revision_opportunity_pending'):
            return
        if 'opportunity_id' not in self._fields:
            return
        for order in self.filtered('esg_revision_root_id'):
            if order.opportunity_id != order.esg_revision_root_id.opportunity_id:
                raise ValidationError(_(
                    'A quotation revision must stay linked to the same opportunity as %s.',
                    order.esg_revision_root_id.display_name,
                ))

    def action_confirm(self):
        self._esg_check_revision_editable()
        return super().action_confirm()

    def action_quotation_send(self):
        self._esg_check_revision_editable()
        return super().action_quotation_send()

    def action_submit_for_dyn_approval(self):
        """Every submit - including a resubmit after an internal Reject or Request
        Changes on the SAME revision - counts as another approval cycle on that
        revision (artifact: cycles only resets when a new revision is created, in
        _esg_create_revision above)."""
        result = super().action_submit_for_dyn_approval()
        self.with_context(esg_revision_write_token=_REVISION_WRITE_TOKEN).write({
            'esg_revision_cycles': self.esg_revision_cycles + 1,
        })
        return result

class SaleOrderLineRevision(models.Model):
    _inherit = 'sale.order.line'

    @api.model_create_multi
    def create(self, vals_list):
        order_ids = {vals.get('order_id') or self.env.context.get('default_order_id') for vals in vals_list}
        self.env['sale.order'].browse([record_id for record_id in order_ids if record_id])._esg_check_revision_editable()
        return super().create(vals_list)

    def write(self, vals):
        self.order_id._esg_check_revision_editable()
        if vals.get('order_id'):
            self.env['sale.order'].browse(vals['order_id'])._esg_check_revision_editable()
        return super().write(vals)

    def unlink(self):
        history_delete = self.env.user.has_group('base.group_system') or (self.env.context.get('esg_revision_history_delete') and self.env.user.has_group('sales_team.group_sale_manager'))
        if not history_delete:
            self.order_id._esg_check_revision_editable()
        return super().unlink()

class SaleChangeRequest(models.TransientModel):
    _name = 'esg.sale.change.request'
    _description = 'Quotation Change Request'

    order_id = fields.Many2one('sale.order', string='Quotation', required=True, readonly=True)
    reason = fields.Text(string='Reason for Changes', required=True)
    order_can_request_changes = fields.Boolean(related='order_id.esg_can_request_changes', readonly=True)

    def action_request_changes(self):
        """Internal "Request Changes" (approver, while a quotation is pending their
        approval): per the manager artifact this is explicitly NOT the same as a
        customer portal change request - "Internal change: the revision number
        stays the same." It keeps the SAME revision (just flags the approval
        changes_required and lets the salesperson edit and resubmit; each
        resubmit counts as another approval cycle - see esg_revision_cycles).
        Only a CUSTOMER-initiated request actually branches a new revision
        (action_create_revision / _esg_create_revision)."""
        self.ensure_one()
        reason = (self.reason or '').strip()
        if not reason:
            raise UserError(_('Enter the reason for the requested changes.'))
        order = self.order_id
        order.check_access('write')
        order._esg_check_revision_editable()
        order._esg_check_change_request_allowed()
        if not order.dyn_approval_request_id:
            raise UserError(_('No pending approval request was found.'))
        order.dyn_approval_request_id.action_request_changes(remark=reason)
        order._esg_notify_change_request(reason, customer_request=False)
        return {'type': 'ir.actions.act_window_close'}

    def action_create_revision(self):
        """"Revised quotation": logs what the CUSTOMER asked for (by phone/email,
        recorded by staff, or via the portal) - uses the customer-style gate
        (_esg_customer_can_request_changes: draft/sent, not superseded, no
        active payment), not the approver-only one, since whoever took the
        customer's call may not be the approver and the quotation may not even
        be pending approval yet."""
        self.ensure_one()
        order = self.order_id._esg_create_revision(
            self.reason, customer_request=True, customer_partner=self.order_id.partner_id,
        )
        return {'type': 'ir.actions.act_window', 'name': _('Revised Quotation'),
                'res_model': 'sale.order', 'res_id': order.id, 'view_mode': 'form', 'target': 'current'}
