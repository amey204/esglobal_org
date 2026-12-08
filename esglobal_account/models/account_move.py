# -*- coding: utf-8 -*-
from odoo import _, models
from odoo.exceptions import UserError


class AccountMove(models.Model):
    _inherit = "account.move"

    def _post(self, soft=True):
        for move in self:
            if move.move_type != "entry":
                # Customer invoices, vendor bills and their credit notes already carry their
                # own partner on the header - this check is only for Journal Entries, where a
                # line's partner is free to be left empty today.
                continue
            offending = move.line_ids.filtered(
                lambda line: line.account_id.esg_mandatory_partner and not line.partner_id
            )
            if offending:
                raise UserError(_(
                    "A partner is required before this Journal Entry can be posted - these "
                    "accounts are configured as Mandatory Partner: %s.",
                    ", ".join(dict.fromkeys(offending.mapped("account_id.display_name"))),
                ))
        return super()._post(soft=soft)
