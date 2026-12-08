from markupsafe import Markup

from odoo import api, models, _
from odoo.exceptions import UserError


class ResPartner(models.Model):
    _inherit = ['res.partner', 'dynamic.approval.mixin']
    _name = 'res.partner'

    # ------------------------------------------------------------------
    # Creation: always archive + trigger approval regardless of type
    # ------------------------------------------------------------------

    # to uncomment
    def _approval_auto_trigger(self):
        return True

    def _approval_on_create_vals(self):
        return {'active': False}

    # ------------------------------------------------------------------
    # Custom write: company contacts re-approve, others free
    # The mixin's write() handles the generic logic, but res.partner
    # needs special handling based on is_company.
    # Only runs if config.approval_on_edit is True.
    # ------------------------------------------------------------------

    def write(self, vals):
        if self.env.context.get('skip_dyn_approval_check'):
            return super().write(vals)

        # Only enforce if write comes from res.partner form
        if not self._is_dyn_from_ui():
            return super().write(vals)

        # changing_real_fields = (
        #     set(vals.keys()) - self._APPROVAL_WRITABLE_FIELDS
        # )

        # if not changing_real_fields:
        #     return super().write(vals)

        # Split records by behavior
        company_re_approve = self.env['res.partner']
        blocked = self.env['res.partner']
        normal = self.env['res.partner']

        for rec in self:
            config = rec._get_dyn_approval_config()
            if not config or not config.has_approval or not config.approval_on_edit:
                normal |= rec
                continue

            state = rec.dyn_approval_state

            if state == 'pending':
                blocked |= rec
            elif state == 'approved' and rec.is_company:
                company_re_approve |= rec
            else:
                # approved non-company, draft, rejected → allow
                normal |= rec

        # Block pending records
        if blocked:
            raise UserError(_(
                'The following contacts are pending approval and '
                'cannot be edited:\n%s',
                ', '.join(blocked.mapped('display_name')),
            ))

        # Write to normal records first
        if normal:
            super(
                ResPartner,
                normal.with_context(skip_dyn_approval_check=True, tracking_disable=True),
            ).write(vals)

        # Write to company records, then archive + trigger approval
        if company_re_approve:
            super(
                ResPartner,
                company_re_approve.with_context(
                    skip_dyn_approval_check=True,
                ),
            ).write(vals)
            for rec in company_re_approve:
                config = rec._get_dyn_approval_config()
                if config:
                    rec._trigger_edit_approval(config)

        return True

    def _trigger_edit_approval(self, config):
        """Archive the partner and create a new approval request
        after an edit on a company-type partner."""
        for rec in self:
            # Cancel any lingering pending request
            if (
                rec.dyn_approval_request_id
                and rec.dyn_approval_request_id.state == 'pending'
            ):
                try:
                    rec.dyn_approval_request_id.action_cancel()
                except Exception:
                    rec.dyn_approval_request_id.write({
                        'state': 'cancelled',
                    })

            # Archive
            rec.with_context(**rec._approval_write_context()).write({
                'active': False,
            })

            # Create new approval request
            request = self.env['dynamic.approval.request'].with_context(mail_create_nosubscribe=True, mail_create_nolog=True).create({
                'config_id': config.id,
                'res_model': rec._name,
                'res_id': rec.id,
                'request_user_id': self.env.user.id,
            })

            rec.with_context(**rec._approval_write_context()).write({
                'dyn_approval_request_id': request.id,
                'dyn_approval_state': 'pending',
            })

            try:
                with self.env.cr.savepoint():
                    request.with_context(
                        mail_create_nosubscribe=True,
                    )._notify_current_approvers()
            except Exception:
                pass

            body = Markup(
                'Contact was edited and has been archived '
                'pending re-approval. Edited by <strong>%s</strong>.'
            ) % self.env.user.name
            rec._safe_message_post(
                request=request,
                body=body,
                message_type='notification',
                subtype_xmlid='mail.mt_note',
            )

    # ------------------------------------------------------------------
    # Callbacks
    # ------------------------------------------------------------------

    def _on_approval_approved(self, request):
        """Activate the contact when approved."""
        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'approved',
            'active': True,
        })
        self._safe_message_post(request=request, 
            body=Markup(
                'This contact has been <strong>approved</strong> '
                'and is now active.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
        )

    def _on_approval_rejected(self, request):
        """Keep inactive when rejected."""
        self._safe_message_post(request=request, 
            body=Markup(
                'The approval for this contact has been '
                '<strong>rejected</strong>. Contact remains archived.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
        )
        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'rejected',
            'active': False,
        })

    def _on_approval_cancelled(self, request):
        self.with_context(**self._approval_write_context()).write({
            'dyn_approval_state': 'draft',
            'active': False,
        })
