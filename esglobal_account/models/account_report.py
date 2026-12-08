from odoo import fields, models


class AccountReport(models.Model):
    _inherit = "account.report"

    filter_undistributed_pl = fields.Boolean(
        string="Undistributed Profits/Losses",
        compute=lambda x: x._compute_report_option_filter("filter_undistributed_pl", False),
        precompute=True, readonly=False, store=True, depends=["root_report_id", "section_main_report_ids"],
    )

    def _init_options_undistributed_pl(self, options, previous_options):
        if self.filter_undistributed_pl:
            options["undistributed_pl"] = previous_options.get("undistributed_pl", False)
        else:
            options["undistributed_pl"] = False

    def _init_options_filters(self, options, previous_options):
        super()._init_options_filters(options, previous_options)
        options["filters"]["show_undistributed_pl"] = self.filter_undistributed_pl
        options["filters"]["show_esg_unfold_groups_only"] = (
            self._esg_supports_groups_only() and options.get("display_hierarchy_filter", False)
        )

    def _esg_supports_groups_only(self):
        trial_balance = self.env.ref("account_reports.trial_balance_report")
        return self == trial_balance or self.root_report_id == trial_balance

    def _init_options_hierarchy(self, options, previous_options):
        super()._init_options_hierarchy(options, previous_options)
        options["esg_unfold_groups_only"] = bool(
            self._esg_supports_groups_only()
            and options.get("display_hierarchy_filter")
            and previous_options.get("esg_unfold_groups_only")
        )
        if options["esg_unfold_groups_only"]:
            options.update(hierarchy=True, unfold_all=False, unfolded_lines=[])

    def _create_hierarchy(self, lines, options):
        lines = super()._create_hierarchy(lines, options)
        if not (options.get("esg_unfold_groups_only") and self._esg_supports_groups_only()):
            return lines

        # Let Odoo compute every group subtotal from the complete account lines
        # first, then omit accounts and their descendants from the presentation.
        lines = [line for line in lines if not any(
            model == "account.account" for _markup, model, _record_id in self._parse_line_id(line["id"])
        )]
        parent_ids = {line.get("parent_id") for line in lines}
        for line in lines:
            if self._parse_line_id(line["id"])[-1][1] == "account.group":
                line["unfolded"] = True
                line["unfoldable"] = line["id"] in parent_ids
        return lines

    def _get_unallocated_earnings_lines(self, options, date_scope, auditable=False):
        # Only reports opting in to the filter can hide the line; every other report
        # (e.g. the General Ledger) keeps rendering it unconditionally.
        if self.filter_undistributed_pl and not options.get("undistributed_pl"):
            return []
        return super()._get_unallocated_earnings_lines(options, date_scope, auditable=auditable)
