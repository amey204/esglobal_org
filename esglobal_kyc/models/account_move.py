from odoo import api, models


class AccountMove(models.Model):
    _inherit = 'account.move'

    @api.depends('company_id', 'partner_id', 'tax_totals', 'currency_id', 'state',
                 'company_id.account_use_credit_limit',
                 'partner_id.commercial_partner_id.credit_limit')
    def _compute_partner_credit_warning(self):
        # Reuse native warnings, refreshing after KYC updates the native limit.
        return super()._compute_partner_credit_warning()
