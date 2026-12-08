from markupsafe import Markup

from odoo import api, fields, models, _


class SignRequest(models.Model):
    _inherit = ['sign.request', 'dynamic.approval.mixin']
    _name = 'sign.request'

    # New intermediate state: the document has been prepared and the
    # wizard's "Send" was clicked, but it is being held back — nothing
    # is emailed to the external signers — until the configured internal
    # dynamic approval is granted. Any existing base-module logic that
    # gates on state == 'sent' (reminders, portal access, expiry,
    # "waiting for me/others" filters, ...) automatically ignores
    # documents in this state, so no other core behavior needs touching.
    state = fields.Selection(
        selection_add=[
            ('pending_dyn_approval', 'Pending Internal Approval'),
        ],
        ondelete={'pending_dyn_approval': 'set default'},
    )
    is_dyn_approval_required = fields.Boolean(
        string='Approval Required',
        compute='_compute_is_dyn_approval_required',
    )
    dyn_signature_status_label = fields.Selection(
        selection=[
            ('not_sent', 'Not Sent'),
            ('sent', 'Sent'),
            ('partially_signed', 'Partially Signed'),
            ('fully_signed', 'Fully Signed'),
            ('declined', 'Declined'),
            ('expired', 'Expired'),
        ],
        string='Signature Status',
        compute='_compute_dyn_signature_status_label',
        help='Status label per the approval dashboard\'s signature '
             'vocabulary, derived from this document\'s native state.',
    )

    @api.depends('communication_company_id')
    def _compute_is_dyn_approval_required(self):
        for rec in self:
            config = rec._get_dyn_approval_config()
            rec.is_dyn_approval_required = bool(
                config and config.has_approval and config.line_ids
            )

    @api.depends('state', 'start_sign', 'nb_wait', 'nb_total')
    def _compute_dyn_signature_status_label(self):
        for rec in self:
            if rec.state == 'pending_dyn_approval':
                rec.dyn_signature_status_label = 'not_sent'
            elif rec.state == 'signed':
                rec.dyn_signature_status_label = 'fully_signed'
            elif rec.state == 'canceled':
                rec.dyn_signature_status_label = 'declined'
            elif rec.state == 'expired':
                rec.dyn_signature_status_label = 'expired'
            elif rec.state in ('sent', 'shared'):
                rec.dyn_signature_status_label = (
                    'partially_signed' if rec.start_sign else 'sent'
                )
            else:
                rec.dyn_signature_status_label = False

    def _approval_auto_trigger(self):
        """sign.request has no draft state to submit from — approval is
        requested automatically the moment the document is created
        (i.e. when the user clicks "Send" in the send wizard)."""
        return True

    # ------------------------------------------------------------------
    # Hold outgoing signature emails until approved
    # ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        approval_may_apply = (
            not self.env.context.get('skip_dyn_approval_check')
            and self._dyn_approval_is_configured()
        )

        creator = self
        if approval_may_apply:
            # no_sign_mail prevents the base create() from emailing
            # signers straight away; state is forced to the holding
            # state so the document is visibly "pending" instead of
            # silently sitting in 'sent' with no mail ever sent.
            creator = self.with_context(no_sign_mail=True)
            for vals in vals_list:
                vals.setdefault('state', 'pending_dyn_approval')

        records = super(SignRequest, creator).create(vals_list)

        if approval_may_apply:
            # The mixin's own create() (further up this super chain)
            # already auto-triggered a dynamic.approval.request for any
            # record whose config actually matched. Records held back
            # above but with no matching config never got one — release
            # those immediately so they aren't stuck in limbo.
            release_recs = self.env['sign.request']
            for rec in records.filtered(
                lambda r: r.state == 'pending_dyn_approval'
            ):
                config = rec._get_dyn_approval_config()
                if not (config and config.has_approval and config.line_ids):
                    release_recs |= rec
            if release_recs:
                release_recs.with_context(
                    skip_dyn_approval_check=True,
                ).write({'state': 'sent'})

            # send_signature_accesses() only acts on records currently
            # in state == 'sent', so calling it on the whole batch is a
            # safe no-op for anything still on hold (or in another
            # state such as 'shared') and correctly (re)sends for
            # anything just released above or created with mail
            # withheld by the no_sign_mail context.
            records.send_signature_accesses()

        return records

    def write(self, vals):
        res = super().write(vals)
        if 'state' in vals:
            self._dyn_invalidate_linked_approval_status()
        return res

    def _dyn_invalidate_linked_approval_status(self):
        """Force the dynamic.approval.request(s) linked via
        reference_doc to recompute signature_status / overall_status
        on next read. Those are stored computed fields derived from a
        plain search() rather than a real relational field, so the
        ORM has no automatic way to know they must be refreshed when
        *this* document's state changes — this closes that gap."""
        domain = False
        for rec in self:
            if not rec.reference_doc:
                continue
            pair = [
                '&',
                ('res_model', '=', rec.reference_doc._name),
                ('res_id', '=', rec.reference_doc.id),
            ]
            domain = pair if not domain else ['|'] + domain + pair
        if not domain:
            return
        linked = self.env['dynamic.approval.request'].sudo().search(domain)
        if linked:
            linked.invalidate_recordset(
                ['sign_request_ids', 'signature_status',
                 'signature_progress', 'overall_status'],
            )

    # ------------------------------------------------------------------
    # Callbacks
    # ------------------------------------------------------------------

    def _on_approval_approved(self, request):
        super()._on_approval_approved(request)
        for rec in self:
            if rec.state == 'pending_dyn_approval':
                rec.with_context(skip_dyn_approval_check=True).write(
                    {'state': 'sent'})
        self.send_signature_accesses()
        self._safe_message_post(
            request=request,
            body=Markup(
                'This sign request has been <strong>approved'
                '</strong> and is now being sent to the signers.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
        )

    def _on_approval_rejected(self, request):
        super()._on_approval_rejected(request)
        self._safe_message_post(
            request=request,
            body=Markup(
                'The approval for this sign request has been '
                '<strong>rejected</strong>. The document has not been '
                'sent to the signers and the request has been '
                '<strong>cancelled</strong>.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
        )
        self.filtered(
            lambda r: r.state == 'pending_dyn_approval'
        ).cancel()

    def _on_approval_cancelled(self, request):
        super()._on_approval_cancelled(request)
