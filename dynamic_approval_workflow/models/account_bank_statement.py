from markupsafe import Markup

from odoo import api, fields, models, _
from odoo.exceptions import UserError


class AccountBankStatement(models.Model):
    _inherit = ['account.bank.statement', 'dynamic.approval.mixin']
    _name = 'account.bank.statement'

    is_dyn_approval_required = fields.Boolean(
        string='Approval Required',
        compute='_compute_is_dyn_approval_required',
    )

    @api.depends('company_id', 'journal_id')
    def _compute_is_dyn_approval_required(self):
        for rec in self:
            config = rec._get_dyn_approval_config()
            rec.is_dyn_approval_required = bool(
                config and config.has_approval and config.line_ids
            )

    # ------------------------------------------------------------------
    # Block validate / confirm until approved
    # ------------------------------------------------------------------

    def button_validate(self):
        """Block statement validation when approval is required
        but not approved."""
        for rec in self:
            if (
                rec.is_dyn_approval_required
                and rec.dyn_approval_state != 'approved'
            ):
                raise UserError(_(
                    'Bank Statement "%(statement)s" requires '
                    'approval before validation.\n\n'
                    'Current approval status: %(status)s.\n'
                    'Please submit for approval first.',
                    statement=rec.name or rec.display_name,
                    status=dict(
                        rec._fields['dyn_approval_state'].selection
                    ).get(rec.dyn_approval_state,
                          rec.dyn_approval_state),
                ))
        parent = super(
            AccountBankStatement,
            self.with_context(skip_dyn_approval_check=True),
        )
        if hasattr(parent, 'button_validate'):
            return parent.button_validate()
        return True

    # ------------------------------------------------------------------
    # Callbacks
    # ------------------------------------------------------------------

    def _on_approval_approved(self, request):
        super()._on_approval_approved(request)
        self._safe_message_post(
            request=request,
            body=Markup(
                'This bank statement has been <strong>fully '
                'approved</strong> and is ready to be validated. '
                'Statement lines can now be reconciled.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
        )

    def _on_approval_rejected(self, request):
        super()._on_approval_rejected(request)
        self._safe_message_post(
            request=request,
            body=Markup(
                'The approval for this bank statement has been '
                '<strong>rejected</strong>. Reconciliation is '
                'blocked until re-approved.'
            ),
            message_type='notification',
            subtype_xmlid='mail.mt_comment',
        )


class AccountBankStatementLine(models.Model):
    _inherit = 'account.bank.statement.line'

    # ------------------------------------------------------------------
    # Related fields from parent statement's approval
    # ------------------------------------------------------------------

    stmt_dyn_approval_state = fields.Selection(
        related='statement_id.dyn_approval_state',
        string='Statement Approval',
        readonly=True,
        store=False,
    )
    stmt_is_dyn_approval_required = fields.Boolean(
        related='statement_id.is_dyn_approval_required',
        string='Statement Approval Required',
        readonly=True,
        store=False,
    )
    stmt_can_submit_dyn_approval = fields.Boolean(
        related='statement_id.can_submit_dyn_approval',
        string='Can Submit Statement',
        readonly=True,
        store=False,
    )
    stmt_can_dyn_approve_current = fields.Boolean(
        related='statement_id.can_dyn_approve_current',
        string='Can Approve Statement',
        readonly=True,
        store=False,
    )

    # ------------------------------------------------------------------
    # Delegate approval actions to parent statement
    # ------------------------------------------------------------------

    def action_stmt_submit_for_approval(self):
        """Submit the parent statement for approval."""
        self.ensure_one()
        stmt = self.statement_id
        if not stmt:
            raise UserError(_('No bank statement linked to this line.'))
        return stmt.action_submit_for_dyn_approval()

    def action_stmt_approve(self):
        """Approve the parent statement."""
        self.ensure_one()
        stmt = self.statement_id
        if not stmt:
            raise UserError(_('No bank statement linked to this line.'))
        return stmt.action_dyn_approve()

    def action_stmt_reject(self):
        """Reject the parent statement."""
        self.ensure_one()
        stmt = self.statement_id
        if not stmt:
            raise UserError(_('No bank statement linked to this line.'))
        return stmt.action_dyn_reject()

    # ------------------------------------------------------------------
    # Block reconciliation
    # ------------------------------------------------------------------

    def action_undo_reconciliation(self):
        """Block undo reconciliation if statement requires approval
        and is not approved."""
        for line in self:
            stmt = line.statement_id
            if (
                stmt
                and stmt.is_dyn_approval_required
                and stmt.dyn_approval_state != 'approved'
            ):
                raise UserError(_(
                    'Cannot undo reconciliation — the bank '
                    'statement "%(statement)s" requires approval.\n\n'
                    'Current approval status: %(status)s.',
                    statement=stmt.name or stmt.display_name,
                    status=dict(
                        stmt._fields['dyn_approval_state'].selection
                    ).get(stmt.dyn_approval_state,
                          stmt.dyn_approval_state),
                ))
        return super().action_undo_reconciliation()

    def reconcile(self, *args, **kwargs):
        """Block reconciliation if parent statement requires
        approval and is not approved."""
        for line in self:
            stmt = line.statement_id
            if (
                stmt
                and stmt.is_dyn_approval_required
                and stmt.dyn_approval_state != 'approved'
            ):
                raise UserError(_(
                    'Cannot reconcile — the bank statement '
                    '"%(statement)s" requires approval before '
                    'reconciliation.\n\n'
                    'Current approval status: %(status)s.\n'
                    'Please submit the statement for approval first.',
                    statement=stmt.name or stmt.display_name,
                    status=dict(
                        stmt._fields['dyn_approval_state'].selection
                    ).get(stmt.dyn_approval_state,
                          stmt.dyn_approval_state),
                ))
        return super().reconcile(*args, **kwargs)
