/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";

export class EcsPlanningBoard extends Component {
    static template = "esglobal_ecs_delivery.PlanningBoard";
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        const ctx = (this.props.action && this.props.action.context) || {};
        this.state = useState({ view: ctx.ecs_view || "week", anchor: false, partnerId: "", meal: "", data: null, busy: false });
        onWillStart(() => this.load());
    }

    async load() {
        this.state.busy = true;
        try {
            this.state.data = await this.orm.call("ecs.mandate", "ecs_board_data", [], {
                view: this.state.view,
                anchor: this.state.anchor || false,
                partner_id: this.state.partnerId ? parseInt(this.state.partnerId) : false,
                meal: this.state.meal || false,
            });
            this.state.anchor = this.state.data.anchor;
        } finally {
            this.state.busy = false;
        }
    }

    setView(view) {
        this.state.view = view;
        this.load();
    }
    move(where) {
        const d = this.state.data;
        this.state.anchor = where === "prev" ? d.prev : where === "next" ? d.next : d.today;
        this.load();
    }
    openDay(date) {
        this.state.view = "day";
        this.state.anchor = date;
        this.load();
    }
    onClient(ev) {
        this.state.partnerId = ev.target.value;
        this.load();
    }
    onMeal(ev) {
        this.state.meal = ev.target.value;
        this.load();
    }

    openMandate(id) {
        if (!id) {
            return;
        }
        this.action.doAction(
            { type: "ir.actions.act_window", res_model: "ecs.mandate", res_id: id, views: [[false, "form"]], target: "new" },
            { onClose: () => this.load() }
        );
    }
    openRecord(model, id) {
        this.action.doAction({ type: "ir.actions.act_window", res_model: model, res_id: id, views: [[false, "form"]] });
    }
    async openPlan() {
        const action = await this.orm.call("ecs.mandate", "ecs_board_open_plan", [this.state.anchor]);
        this.action.doAction(action);
    }
    async confirmDay(date) {
        const count = await this.orm.call("ecs.mandate", "ecs_board_confirm_day", [date || this.state.anchor], {
            partner_id: this.state.partnerId ? parseInt(this.state.partnerId) : false,
        });
        this.notification.add(`${count} line(s) confirmed at the contract quantity.`, { type: "success" });
        this.load();
    }
    _baseDomain() {
        const d = this.state.data;
        const domain = [["date", ">=", d.start], ["date", "<=", d.end], ["state", "!=", "cancelled"]];
        if (this.state.partnerId) {
            domain.push(["partner_id", "=", parseInt(this.state.partnerId)]);
        }
        if (this.state.meal) {
            domain.push(["meal", "=", this.state.meal]);
        }
        return domain;
    }
    openKpi(kind) {
        const extra = {
            meals: [],
            confirmed: [["state", "!=", "forecast"]],
            waiting: [["state", "in", ["forecast", "confirmed"]], ["cutoff_at", ">", luxon.DateTime.utc().toFormat("yyyy-MM-dd HH:mm:ss")]],
            changed: [["is_changed", "=", true]],
            events: [["meal", "=", "event"]],
        }[kind];
        const names = { meals: "Meals in view", confirmed: "Confirmed", waiting: "Open for client changes",
                        changed: "Changed vs contract", events: "Events" };
        this.action.doAction({
            type: "ir.actions.act_window", name: names[kind], res_model: "ecs.mandate",
            views: [[false, "list"], [false, "pivot"], [false, "form"]],
            domain: [...this._baseDomain(), ...extra],
        }, { onClose: () => this.load() });
    }
    openOrders() {
        this.action.doAction({ type: "ir.actions.act_window", name: "Orders feeding the plan", res_model: "sale.order",
            views: [[false, "list"], [false, "form"]], domain: [["id", "in", this.state.data.orders.map((o) => o.id)]] });
    }
    openList() {
        this.action.doAction("esglobal_ecs_delivery.action_ecs_mandate_list");
    }

    fmt(n) {
        return (n || 0).toLocaleString("en-US");
    }
    signed(n) {
        return (n > 0 ? "+" : "") + this.fmt(n);
    }
}

registry.category("actions").add("ecs_planning_board", EcsPlanningBoard);
