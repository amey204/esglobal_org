/** @odoo-module **/

import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const TILE_COLORS = {
    pending_my_approval: "primary",
    my_requests_awaiting_approval: "info",
    pending_my_signature: "primary",
    my_documents_awaiting_signatures: "info",
    returned_to_me: "warning",
    overdue: "danger",
    completed: "success",
    rejected: "danger",
};

export class DynApprovalDashboard extends Component {
    static template = "dynamic_approval_workflow.DynApprovalDashboard";
    static props = ["*"];

    colorFor(tile) {
        return TILE_COLORS[tile.key] || "secondary";
    }

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({ tiles: [], loading: true });
        onWillStart(() => this.loadData());
    }

    async loadData() {
        this.state.loading = true;
        try {
            this.state.tiles = await this.orm.call(
                "dynamic.approval.request",
                "get_dyn_dashboard_data",
                []
            );
        } finally {
            this.state.loading = false;
        }
    }

    async openTile(tile) {
        const action = await this.orm.call(
            "dynamic.approval.request",
            "action_open_dyn_dashboard_tile",
            [tile.key]
        );
        await this.action.doAction(action);
    }

    async refresh() {
        await this.loadData();
    }
}

registry
    .category("actions")
    .add("dynamic_approval_workflow.dashboard", DynApprovalDashboard);

// Support existing client actions until the module upgrade updates their tag.
registry.category("actions").add("approval_workflow_generic.dashboard", DynApprovalDashboard);
