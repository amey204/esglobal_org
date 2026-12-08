from odoo import Command
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.analytic.tests.common import AnalyticCommon
from odoo.tests import tagged


@tagged("post_install", "-at_install", "esglobal_account_cost_centers")
class TestAccountMoveLineCostCenters(AccountTestInvoicingCommon, AnalyticCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        company = cls.env.company
        cls.cost_center_plan = cls.env["account.analytic.plan"].create({
            "name": "ESG Cost Center Test Plan",
        })
        cls.other_plan = cls.env["account.analytic.plan"].create({
            "name": "ESG Other Analytic Test Plan",
        })
        cls.cost_centers = cls.env["account.analytic.account"].create([
            {"name": "ESG Test Cost Center A", "plan_id": cls.cost_center_plan.id, "company_id": company.id},
            {"name": "ESG Test Cost Center B", "plan_id": cls.cost_center_plan.id, "company_id": company.id},
            {"name": "ESG Test Department", "plan_id": cls.other_plan.id, "company_id": company.id},
        ])
        cls.expense_account, cls.other_expense_account, cls.offset_account = cls.env["account.account"].create([
            {"name": "ESG Cost Center Test Expense", "code": "998871", "account_type": "expense"},
            {"name": "ESG Cost Center Test Other Expense", "code": "998872", "account_type": "expense"},
            {"name": "ESG Cost Center Test Offset", "code": "998873", "account_type": "asset_cash"},
        ])
        cls.expense_account.cost_center_ids = [Command.set(cls.cost_centers.ids)]
        cls.other_expense_account.cost_center_ids = [Command.set(cls.cost_centers[2].ids)]
        cls.move = cls.env["account.move"].create({
            "journal_id": cls.company_data["default_journal_misc"].id,
            "date": "2026-01-15",
            "line_ids": [
                Command.create({"name": "Cost center expense", "account_id": cls.expense_account.id, "debit": 100}),
                Command.create({"name": "Offset", "account_id": cls.offset_account.id, "credit": 100}),
            ],
        })
        cls.expense_line = cls.move.line_ids.filtered(lambda line: line.account_id == cls.expense_account)

    def test_account_cost_centers_default_evenly_across_plans(self):
        center_a, center_b, department = self.cost_centers
        self.assertEqual(self.expense_line.analytic_distribution, {
            f"{center_a.id},{department.id}": 50.0,
            f"{center_b.id},{department.id}": 50.0,
        })

    def test_changing_account_replaces_only_account_controlled_plans(self):
        department = self.cost_centers[2]
        self.expense_line.account_id = self.other_expense_account
        self.assertEqual(self.expense_line.analytic_distribution, {str(department.id): 100.0})

