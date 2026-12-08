from markupsafe import Markup
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class SaleOrderPortalRevision(models.Model):
    _inherit = 'sale.order'

    esg_revision_preview_available = fields.Boolean(compute='_compute_revision_preview_available')

    @api.depends(lambda model: ['state', 'company_id'] + [field for field in ('dyn_approval_state', 'dyn_approval_request_id') if field in model._fields])
    def _compute_revision_preview_available(self):
        for order in self:
            order.esg_revision_preview_available = order._esg_portal_approval_ready()

    def action_esg_preview_revision(self):
        self.ensure_one()
        self.check_access('read')
        if not self._esg_portal_approval_ready():
            raise UserError(_('The quotation must be approved before previewing.'))
        return {'type': 'ir.actions.act_url', 'url': self.get_portal_url(query_string='&esg_history=1'), 'target': 'new'}

    def _esg_portal_approval_ready(self):
        """Read configuration without invoking the approval addon's analytic side effects."""
        self.ensure_one()
        if 'dyn_approval_state' not in self._fields:
            return True
        if self.dyn_approval_state == 'approved':
            return True
        if (self.esg_revision_source == 'customer' and self.esg_revision_root_id
                and self.esg_revision_root_id.dyn_approval_state == 'approved'):
            # A domain or amount change must not remove the fresh-approval requirement.
            return False
        # A cancelled request leaves its link behind; it no longer holds the
        # quotation back -- the active bands below decide, as for a new one.
        live_request = self.dyn_approval_request_id.filtered(
            lambda request: request.sudo().state != 'cancelled')
        if self.dyn_approval_state != 'draft' or live_request:
            return False
        configs = self.env['dynamic.approval.config'].sudo().search([
            ('model_name', '=', self._name), ('active', '=', True),
            ('company_id', '=', self.company_id.id),
        ], order='record_domain desc, id')
        config = next((config for config in configs if config._matches_record(self)), False)
        return not (config and config.has_approval and config.line_ids)

    def _esg_check_customer_revision_approval(self):
        for order in self.filtered(lambda record: record.esg_revision_source == 'customer'):
            if not order._esg_portal_approval_ready():
                raise UserError(_('The customer-requested revision requires fresh approval before sending or confirming.'))

    def action_quotation_send(self):
        self._esg_check_customer_revision_approval()
        return super().action_quotation_send()

    def action_confirm(self):
        self._esg_check_customer_revision_approval()
        return super().action_confirm()

    def _esg_portal_revision_family(self):
        """Only use after normal document access checks; never mix customers or companies."""
        self.ensure_one()
        root = self.esg_revision_root_id or self
        return self.search([
            '|', ('id', '=', root.id), ('esg_revision_root_id', '=', root.id),
            ('company_id', '=', self.company_id.id), ('partner_id', '=', self.partner_id.id),
        ], order='esg_revision_number,id').sorted(key=lambda record: (record.esg_revision_number, record.id))

    def _esg_portal_visible_revisions(self):
        self.ensure_one()
        # Internal users can inspect every record already accessible through ORM rules.
        family = self._esg_portal_revision_family()
        if not (self.env.user.share or self.env.context.get('esg_portal_customer_view')):
            return family
        return family.filtered(lambda order: order.state in ('sent', 'sale') and order._esg_portal_approval_ready())

    def _esg_customer_can_request_changes(self):
        self.ensure_one()
        # transaction_ids is restricted to the Accounting/Invoicing group by Odoo core;
        # this is only a yes/no gate, not exposing payment data to the caller, so read
        # it via sudo() - otherwise a plain salesperson (or the public portal controller
        # before this session's change) can't even check whether changes are allowed.
        return bool(self.state in ('draft', 'sent') and not self.esg_revision_superseded
                    and not self.sudo().transaction_ids.filtered(lambda tx: tx.state in ('pending', 'authorized', 'done')))

    def _esg_create_customer_revision(self, reason, customer_partner):
        """Private entry point: the controller must verify the document token first."""
        self.ensure_one()
        if len(reason or '') > 4000:
            raise UserError(_('Please keep your change request within 4,000 characters.'))
        # Keep attribution scoped to the authorized quotation customer.
        if customer_partner.commercial_partner_id != self.partner_id.commercial_partner_id:
            raise UserError(_('The requester does not belong to this quotation customer.'))
        actor = self.user_id.filtered('active') or self.create_uid.filtered('active') or self.env.user
        # Stock token access returns SUPERUSER_ID. Preserve the existing sales owner's
        # creator-based edit rules when automation creates the replacement quotation.
        # _esg_create_revision() already notifies whoever is currently Assigned To
        # (activity + inbox push) - see sale_revision.py.
        return self.with_user(actor).sudo().with_company(self.company_id)._esg_create_revision(
            reason, customer_request=True, customer_partner=customer_partner)

    def _on_approval_changes_requested(self, approval_request):
        result = super()._on_approval_changes_requested(approval_request)
        for order in self:
            body = Markup('<p><strong>Internal changes requested on %s.</strong> This revision is retained for correction and resubmission.</p><p>Reason: %s</p>') % (
                order.esg_revision_label, approval_request.changes_required_remark or '')
            order.message_post(body=body, subtype_xmlid='mail.mt_note')
        return result

    def _has_to_be_signed(self):
        self.ensure_one()
        return not self.esg_revision_superseded and self._esg_portal_approval_ready() and super()._has_to_be_signed()

    def _has_to_be_paid(self):
        self.ensure_one()
        return not self.esg_revision_superseded and self._esg_portal_approval_ready() and super()._has_to_be_paid()

    def _esg_revision_changes(self):
        """Readable commercial differences; no costs, margins, or internal CRM notes."""
        self.ensure_one()
        previous = self._esg_portal_visible_revisions().filtered(lambda order: order.esg_revision_number < self.esg_revision_number)[-1:]
        if not previous:
            return []
        changes = []
        before = previous.order_line.filtered(lambda line: not line.display_type)
        after = self.order_line.filtered(lambda line: not line.display_type)
        for index in range(max(len(before), len(after))):
            old = before[index:index + 1]
            new = after[index:index + 1]
            if not old:
                changes.append(_('Added: %s', new.name))
                continue
            if not new:
                changes.append(_('Removed: %s', old.name))
                continue
            for field, label in [('name', _('Description')), ('esg_personnel_count', _('Personnel')),
                                 ('product_uom_qty', _('Quantity')), ('price_unit', _('Unit price')),
                                 ('discount', _('Discount')), ('esg_billing_basis', _('Rate basis')),
                                 ('esg_hours_per_day', _('Hours / day')), ('esg_days_per_month', _('Days / month')),
                                 ('esg_ot_flat_rate', _('OT / holiday rate'))]:
                if field not in new._fields:
                    continue
                if old[field] != new[field]:
                    changes.append(_('%(position)s — %(field)s: %(old)s → %(new)s',
                                     position=new.product_id.display_name, field=label, old=old[field], new=new[field]))
        for field, label in [('esg_site_location', _('Site')), ('esg_duration', _('Duration')),
                             ('esg_duration_unit', _('Duration unit')), ('validity_date', _('Valid until'))]:
            if previous[field] != self[field]:
                changes.append(_('%(field)s: %(old)s → %(new)s', field=label, old=previous[field] or '—', new=self[field] or '—'))
        return changes


class SaleOrderLinePortalRevision(models.Model):
    _inherit = 'sale.order.line'

    esg_ot_flat_rate = fields.Float(string='OT / Holiday Flat Rate', digits='Product Price',
                                  help='Hourly rate for overtime, weekly offs and public holidays, billed on actuals outside the regular quotation total.')

    @api.constrains('esg_ot_flat_rate')
    def _check_esg_ot_flat_rate(self):
        if any(line.esg_ot_flat_rate < 0 for line in self):
            raise UserError(_('The overtime / holiday rate cannot be negative.'))
