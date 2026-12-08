from odoo import fields, models


class AccountAccount(models.Model):
    _inherit = "account.account"

    e_promise_code = fields.Char(string="E-Promise Code")
    cost_center_ids = fields.Many2many(
        comodel_name="account.analytic.account",
        relation="account_account_cost_center_rel",
        column1="account_id",
        column2="analytic_account_id",
        string="Cost Centers",
        check_company=True,
        help="Analytic accounts to default on journal items that use this account. If multiple cost centers belong to the same analytic plan, their default distribution is split evenly.",
    )
    esg_mandatory_partner = fields.Boolean(
        string="Mandatory Partner",
        help="When enabled, a Journal Entry (not a customer invoice or vendor bill - those "
             "already carry their own partner) cannot be posted while a line on this account "
             "has no partner set.",
    )
