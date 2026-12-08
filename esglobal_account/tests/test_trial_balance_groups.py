import io
import zipfile

from odoo import Command
from odoo.tests import tagged
from odoo.addons.account_reports.tests.common import TestAccountReportsCommon


@tagged('post_install', '-at_install')
class TestTrialBalanceGroupsOnly(TestAccountReportsCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.report = cls.env.ref('account_reports.trial_balance_report')
        cls.groups = cls.env['account.group'].create([
            {'name': 'ESG Test Root', 'code_prefix_start': '99', 'code_prefix_end': '99', 'company_id': cls.env.company.id},
            {'name': 'ESG Test Debit Group', 'code_prefix_start': '991', 'code_prefix_end': '991', 'company_id': cls.env.company.id},
            {'name': 'ESG Test Credit Group', 'code_prefix_start': '992', 'code_prefix_end': '992', 'company_id': cls.env.company.id},
        ])
        cls.accounts = cls.env['account.account'].create([
            {'name': 'ESG Hidden Debit Account', 'code': '991100', 'account_type': 'expense'},
            {'name': 'ESG Hidden Credit Account', 'code': '992100', 'account_type': 'income'},
        ])
        cls.move = cls.env['account.move'].create({
            'journal_id': cls.company_data['default_journal_misc'].id,
            'date': '2017-06-15',
            'line_ids': [
                Command.create({'account_id': cls.accounts[0].id, 'debit': 120}),
                Command.create({'account_id': cls.accounts[1].id, 'credit': 120}),
            ],
        })
        cls.move.sudo().action_post()

    def options(self, **extra):
        return self._generate_options(self.report, '2017-06-01', '2017-06-30', default_options=extra)

    def test_groups_only_preserves_subtotals_without_accounts(self):
        detailed_options = self.options(hierarchy=True, unfold_all=True)
        detailed = self.report._get_lines(detailed_options)
        options = self.options(esg_unfold_groups_only=True, unfold_all=True, unfolded_lines=['stale'])
        self.assertTrue(options['hierarchy'])
        self.assertFalse(options['unfold_all'])
        self.assertEqual(options['unfolded_lines'], [])
        lines = self.report._get_lines(options)
        self.assertTrue(lines)
        self.assertFalse(any(part[1] == 'account.account' for line in lines for part in self.report._parse_line_id(line['id'])))
        groups = [line for line in lines if self.report._parse_line_id(line['id'])[-1][1] == 'account.group']
        self.assertGreaterEqual(len(groups), 3)
        original = {line['id']: line for line in detailed}
        for line in lines:
            self.assertIn(line['id'], original)
            self.assertEqual([c.get('no_format') for c in line['columns']], [c.get('no_format') for c in original[line['id']]['columns']])
        self.assertTrue(all(line['unfolded'] for line in groups))
        leaves = [line for line in groups if not any(child.get('parent_id') == line['id'] for child in groups)]
        self.assertTrue(leaves)
        self.assertTrue(all(not line['unfoldable'] for line in leaves))

    def test_normal_report_keeps_accounts(self):
        lines = self.report._get_lines(self.options(hierarchy=True, unfold_all=True))
        self.assertTrue(any(self.report._parse_line_id(line['id'])[-1][1] == 'account.account' for line in lines))

    def test_other_reports_ignore_option(self):
        ledger = self.env.ref('account_reports.general_ledger_report')
        options = self._generate_options(ledger, '2017-06-01', '2017-06-30', default_options={'esg_unfold_groups_only': True})
        self.assertFalse(options['esg_unfold_groups_only'])
        self.assertFalse(options['filters']['show_esg_unfold_groups_only'])

    def test_export_view_omits_accounts(self):
        options = self.options(esg_unfold_groups_only=True, export_mode='print')
        lines = self.report._get_lines(options)
        self.assertFalse(any(part[1] == 'account.account' for line in lines for part in self.report._parse_line_id(line['id'])))
        self.assertTrue(any(self.report._parse_line_id(line['id'])[-1][1] == 'account.group' for line in lines))

    def test_existing_profit_filter_preserved(self):
        options = self.options(esg_unfold_groups_only=True, undistributed_pl=True)
        self.assertTrue(options['undistributed_pl'])
        self.assertTrue(options['filters']['show_undistributed_pl'])
        self.assertTrue(options['filters']['show_esg_unfold_groups_only'])

    def test_xlsx_contains_groups_without_account_names(self):
        exported = self.report.export_to_xlsx(self.options(esg_unfold_groups_only=True))
        with zipfile.ZipFile(io.BytesIO(exported['file_content'])) as archive:
            strings = archive.read('xl/sharedStrings.xml').decode()
        self.assertIn('ESG Test Debit Group', strings)
        self.assertIn('ESG Test Credit Group', strings)
        self.assertNotIn('ESG Hidden Debit Account', strings)
        self.assertNotIn('ESG Hidden Credit Account', strings)

