/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";

export class EcsDeliveryBoard extends Component {
    static template = "esglobal_ecs_delivery.DeliveryBoard";
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.state = useState({ day: false, meal: "", data: null });
        onWillStart(() => this.load());
    }
    async load() {
        this.state.data = await this.orm.call("ecs.delivery.note", "ecs_delivery_board_data", [], {
            day: this.state.day || false, meal: this.state.meal || false,
        });
        this.state.day = this.state.data.date;
    }
    move(where) {
        const d = this.state.data;
        this.state.day = where === "prev" ? d.prev : where === "next" ? d.next : d.today;
        this.load();
    }
    onMeal(ev) {
        this.state.meal = ev.target.value;
        this.load();
    }
    open(id) {
        this.action.doAction(
            { type: "ir.actions.act_window", res_model: "ecs.delivery.note", res_id: id, views: [[false, "form"]] },
            { onClose: () => this.load() }
        );
    }
    openNotes(name, extra) {
        const domain = [["date", "=", this.state.data.date], ["state", "!=", "cancelled"], ...extra];
        if (this.state.meal) {
            domain.push(["meal", "=", this.state.meal]);
        }
        this.action.doAction({
            type: "ir.actions.act_window", name, res_model: "ecs.delivery.note",
            views: [[false, "list"], [false, "kanban"], [false, "form"]], domain,
        }, { onClose: () => this.load() });
    }
    openKpi(kind) {
        const map = {
            notes: ["Deliveries", []],
            accepted: ["Signed deliveries", [["state", "=", "signed"]]],
            alerts: ["Temperature alerts", [["temp_status", "=", "fail"]]],
            awaiting: ["Waiting for client", [["client_state", "in", ["awaiting", "disputed"]]]],
        };
        this.openNotes(...map[kind]);
    }
    openLane(col) {
        this.openNotes(col.label, [["state", "in", col.states]]);
    }
    async step(card) {
        try {
            await this.orm.call("ecs.delivery.note", "ecs_board_step", [card.id, card.next_method]);
        } catch (e) {
            // Missing temperatures etc.: open the note so the driver can fill it in.
            this.open(card.id);
            throw e;
        }
        this.load();
    }
    async createNotes() {
        const ids = this.state.data.unplanned.map((m) => m.id);
        if (!ids.length) {
            return;
        }
        await this.orm.call("ecs.delivery.note", "ecs_board_create_notes", [ids]);
        this.notification.add(`${ids.length} delivery note(s) created.`, { type: "success" });
        this.load();
    }
}

registry.category("actions").add("ecs_delivery_board", EcsDeliveryBoard);
