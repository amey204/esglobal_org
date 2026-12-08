import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";
import { AccountReportFilters } from "@account_reports/components/account_report/filters/filters";

patch(AccountReportFilters.prototype, {
    get filterExtraOptionsData() {
        return {
            ...super.filterExtraOptionsData,
            'esg_unfold_groups_only': {
                'name': _t("Unfold Groups Only"),
                'show': this.controller.filters.show_esg_unfold_groups_only,
            },
            'undistributed_pl': {
                'name': _t("Undistributed Profits/Losses"),
                'show': this.controller.filters.show_undistributed_pl,
            },
        };
    },

    async filterClicked(params) {
        const { optionKey, optionValue } = params;
        const selected = optionValue ?? !this.controller.cachedFilterOptions[optionKey];
        if (optionKey === "esg_unfold_groups_only") {
            await this.controller.updateOption("unfolded_lines", []);
            if (selected) {
                await this.controller.updateOption("unfold_all", false);
                await this.controller.updateOption("hierarchy", true);
            }
        } else if ((optionKey === "unfold_all" && selected) ||
                   (optionKey === "hierarchy" && !selected)) {
            if (this.controller.cachedFilterOptions.esg_unfold_groups_only) {
                await this.controller.updateOption("esg_unfold_groups_only", false);
                await this.controller.updateOption("unfolded_lines", []);
            }
        }
        return super.filterClicked(params);
    },
});
