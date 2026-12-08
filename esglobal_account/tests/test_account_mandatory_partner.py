from odoo import Command
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.exceptions import UserError
from odoo.tests import tagged


@tagged("post_install", "-at_install", "esglobal_account_mandatory_partner")
class TestAccountMandatoryPartner(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # account.move posting goes through dynamic_approval_workflow's own action_post
        # override, which runs an unsudo'd search() on dynamic.approval.config - a model
        # whose read ACL is restricted to the approval groups. Not this feature's concern,
        # but the test's own accounting user needs that group just to call action_post()
        # at all (same real-world requirement noted for Submit for Approval elsewhere).
        cls.env.user.sudo().group_ids = [Command.link(
            cls.env.ref("dynamic_approval_workflow.group_approval_user").id
        )]
        cls.guarded_account, cls.offset_account = cls.env["account.account"].create([
            {"name": "ESG Mandatory Partner Test Account", "code": "998881",
             "account_type": "asset_current", "esg_mandatory_partner": True},
            {"name": "ESG Mandatory Partner Test Offset", "code": "998882", "account_type": "asset_cash"},
        ])
        cls.partner = cls.env["res.partner"].create({"name": "Mandatory partner test customer"})

    def entry(self, partner_id=False):
        return self.env["account.move"].create({
            "journal_id": self.company_data["default_journal_misc"].id,
            "date": "2026-01-15",
            "line_ids": [
                Command.create({
                    "name": "Guarded line", "account_id": self.guarded_account.id,
                    "debit": 100, "partner_id": partner_id,
                }),
                Command.create({"name": "Offset", "account_id": self.offset_account.id, "credit": 100}),
            ],
        })

    def test_posting_journal_entry_without_partner_on_guarded_account_is_blocked(self):
        move = self.entry()
        with self.assertRaises(UserError):
            move.action_post()
        self.assertEqual(move.state, "draft")

    def test_posting_journal_entry_with_partner_on_guarded_account_succeeds(self):
        move = self.entry(partner_id=self.partner.id)
        move.action_post()
        self.assertEqual(move.state, "posted")

    def test_account_without_the_flag_does_not_block(self):
        self.guarded_account.esg_mandatory_partner = False
        move = self.entry()
        move.action_post()
        self.assertEqual(move.state, "posted")

    def test_invoice_on_guarded_account_is_not_blocked(self):
        invoice = self.env["account.move"].create({
            "move_type": "out_invoice",
            "partner_id": self.partner.id,
            "invoice_date": "2026-01-15",
            "invoice_line_ids": [Command.create({
                "name": "Service", "quantity": 1, "price_unit": 100,
                "account_id": self.guarded_account.id,
            })],
        })
        invoice.action_post()
        self.assertEqual(invoice.state, "posted")
