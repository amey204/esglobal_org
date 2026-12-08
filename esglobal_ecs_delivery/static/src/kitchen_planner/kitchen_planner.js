/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";

const FLAG_ICON = {
    changed: "fa-pencil", short: "fa-shopping-cart", advance: "fa-credit-card", capacity: "fa-ban",
    noplan: "fa-clock-o", release: "fa-play", lead: "fa-hourglass-half",
};
const FLAG_NAME = {
    changed: "Numbers changed", short: "Shortages", advance: "Advance pending", capacity: "Over capacity",
    noplan: "No plan yet", release: "Release", lead: "Planning not handed over",
};

export class EcsKitchenPlanner extends Component {
    static template = "esglobal_ecs_delivery.KitchenPlanner";
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.state = useState({ anchor: false, data: null, day: null, busy: false, allAttn: false });
        this.FLAG_ICON = FLAG_ICON;
        this.FLAG_NAME = FLAG_NAME;
        onWillStart(() => this.load());
    }

    async load() {
        this.state.busy = true;
        try {
            this.state.data = await this.orm.call("ecs.kitchen.planner", "ecs_planner_data", [], {
                anchor: this.state.anchor || false,
            });
            this.state.anchor = this.state.data.start;
            if (this.state.day) {
                await this.openDay(this.state.day.kitchen_id, this.state.day.date);
            }
        } finally {
            this.state.busy = false;
        }
    }
    move(where) {
        const d = this.state.data;
        this.state.anchor = where === "prev" ? d.prev : where === "next" ? d.next : d.today;
        this.state.day = null;
        this.load();
    }
    async openDay(kitchenId, date) {
        this.state.day = await this.orm.call("ecs.kitchen.planner", "ecs_planner_day", [kitchenId, date]);
    }
    closeDay() {
        this.state.day = null;
    }
    async run(method, args, message) {
        const result = await this.orm.call("ecs.kitchen.planner", method, args);
        if (message) {
            this.notification.add(message, { type: "success" });
        }
        await this.load();
        return result;
    }
    async prepare() {
        const d = this.state.day;
        await this.run("ecs_planner_prepare", [d.kitchen_id, d.date], "Plan prepared: dishes, raw materials and purchases.");
    }
    async recompute() {
        await this.run("ecs_planner_recompute", [this.state.day.plan_id], "Plan recomputed with the latest numbers.");
    }
    async release() {
        const result = await this.orm.call("ecs.production.plan", "action_release", [[this.state.day.plan_id]]);
        if (result && typeof result === "object") {
            await this.action.doAction(result, { onClose: () => this.load() });
        } else {
            this.notification.add("Released to the kitchen.", { type: "success" });
            await this.load();
        }
    }
    async createMos() {
        await this.orm.call("ecs.production.plan", "action_create_manufacturing_orders", [[this.state.day.plan_id]]);
        this.notification.add("Manufacturing orders created; they are on the kitchen screen.", { type: "success" });
        await this.load();
    }
    attention(item) {
        if (item.planning_id) {
            this.open("ecs.order.planning", item.planning_id);
            return;
        }
        this.openDay(item.kitchen_id, item.date);
    }
    open(model, id) {
        if (id) {
            this.action.doAction({ type: "ir.actions.act_window", res_model: model, res_id: id,
                views: [[false, "form"]], target: model === "ecs.mandate" ? "new" : "current" },
                { onClose: () => this.load() });
        }
    }
    openClientNumbers() {
        this.action.doAction("esglobal_ecs_delivery.action_ecs_planning_board");
    }
    fmt(n) {
        return (n || 0).toLocaleString("en-US");
    }
    signed(n) {
        return n ? (n > 0 ? "+" : "") + this.fmt(n) : "";
    }
}

registry.category("actions").add("ecs_kitchen_planner", EcsKitchenPlanner);
