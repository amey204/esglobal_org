/** @odoo-module **/
import { Component, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const COLORS = ["#347fd0", "#eb8950", "#27a879", "#8b70bd", "#d5a341", "#5297a8", "#9ba7b5"];

export class SalesDashboard extends Component {
    static template = "custom_crm_sales.SalesDashboard";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.state = useState({
            loading: true, error: "", data: null,
            filters: { period: "90", salesperson_id: "", service_type: "" },
        });
        this.requestId = 0;
        onWillStart(() => this.load());
        onWillUnmount(() => { this.requestId++; });
    }

    async load() {
        const requestId = ++this.requestId;
        this.state.loading = true;
        this.state.error = "";
        try {
            const data = await this.orm.call("esg.sales.dashboard", "get_dashboard_data", [{ ...this.state.filters }]);
            if (requestId === this.requestId) this.state.data = data;
        } catch (error) {
            if (requestId === this.requestId) {
                this.state.error = error.data?.message || error.message || "Unable to load the dashboard. Please try again.";
            }
        } finally {
            if (requestId === this.requestId) this.state.loading = false;
        }
    }

    setPeriod(period) { this.state.filters.period = period; return this.load(); }
    filter(event) { this.state.filters[event.target.name] = event.target.value; return this.load(); }

    async report(key) {
        try {
            const action = await this.orm.call("esg.sales.dashboard", "action_open_dashboard_report", [key, { ...this.state.filters }]);
            await this.action.doAction(action);
        } catch (error) {
            this.notification?.add(error.data?.message || "Unable to open this report.", { type: "danger" });
        }
    }

    openOrder(id) {
        return this.action.doAction({ type: "ir.actions.act_window", res_model: "sale.order", res_id: id, views: [[false, "form"]] });
    }

    number(value) { return new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 }).format(value || 0); }
    money(value) { return `${this.state.data.symbol} ${new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 }).format(value || 0)}`; }
    fullMoney(value) { return `${this.state.data.currency} ${new Intl.NumberFormat(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(value || 0)}`; }
    updatedAt() {
        const date = new Date(this.state.data.as_of.replace(" ", "T") + "Z");
        return Number.isNaN(date.getTime()) ? "" : new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit" }).format(date);
    }
    get periodLabel() { return { "30": "Last 30 days", "90": "Last 90 days", quarter: "Current quarter", year: "Current year" }[this.state.filters.period]; }
    month(label) {
        if (!/^\d{4}-\d{2}$/.test(label)) return label.replace(/^\d{4}-/, "");
        return new Intl.DateTimeFormat(undefined, { month: "short", timeZone: "UTC" }).format(new Date(label + "-01T00:00:00Z"));
    }
    width(value, rows, key = "value") {
        const max = Math.max(1, ...rows.map(row => Number(row[key]) || 0));
        return `${Math.max(0, Number(value) || 0) / max * 100}%`;
    }
    funnelRate(index) {
        const rows = this.state.data.funnel;
        return index === 0 ? "Start of funnel" : rows[index - 1].value ? `${Math.round(rows[index].value / rows[index - 1].value * 100)}% of previous stage` : "No previous-stage records";
    }
    color(index) { return COLORS[index % COLORS.length]; }
    serviceColor(label) {
        const index = this.state.data.services.findIndex(service => service.name === label);
        return this.color(index < 0 ? COLORS.length - 1 : index);
    }
    scoreWidth(value) {
        const max = Math.max(1, ...this.state.data.scorecard.map(row => row.won + row.lost));
        return `${value / max * 100}%`;
    }

    lineChart(rows, keys, target = 0) {
        const left = 38, right = 486, top = 18, bottom = 186;
        const maximum = Math.max(1, target, ...rows.flatMap(row => keys.map(key => Number(row[key]) || 0)));
        const max = Math.max(4, Math.ceil(maximum / 4) * 4);
        const x = index => rows.length < 2 ? (left + right) / 2 : left + index / (rows.length - 1) * (right - left);
        const y = value => bottom - Math.max(0, Number(value) || 0) / max * (bottom - top);
        return {
            ticks: Array.from({ length: 5 }, (_, index) => ({ value: this.number(max * index / 4), y: y(max * index / 4) })),
            labels: rows.map((row, index) => ({ label: this.month(row.label), x: x(index), show: rows.length <= 8 || index % 2 === 0 || index === rows.length - 1 })),
            lines: keys.map((key, index) => ({
                key, color: this.color(index),
                points: rows.map((row, i) => `${x(i)},${y(row[key])}`).join(" "),
                area: rows.length ? `${left},${bottom} ` + rows.map((row, i) => `${x(i)},${y(row[key])}`).join(" ") + ` ${right},${bottom}` : "",
                dots: rows.map((row, i) => ({ x: x(i), y: y(row[key]), value: row[key], label: row.label })),
            })),
            target: target ? y(target) : null,
        };
    }

    columns(rows, stacked = false) {
        const left = 38, right = 486, top = 18, bottom = 186;
        const total = row => stacked ? row.segments.reduce((sum, item) => sum + Math.max(0, item.value), 0) : row.value;
        const max = Math.max(4, Math.ceil(Math.max(1, ...rows.map(total)) / 4) * 4);
        const slot = (right - left) / Math.max(1, rows.length);
        const barWidth = Math.min(48, slot * .62);
        return {
            ticks: Array.from({ length: 5 }, (_, index) => ({ value: stacked ? new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 }).format(max * index / 4) : this.number(max * index / 4), y: bottom - index / 4 * (bottom - top) })),
            bars: rows.map((row, index) => {
                let used = 0;
                const items = stacked ? row.segments : [{ label: row.label, value: row.value }];
                return {
                    label: this.month(row.label), x: left + slot * (index + .5), value: total(row),
                    segments: items.map(segment => {
                        const height = Math.max(0, segment.value) / max * (bottom - top);
                        used += height;
                        return { ...segment, x: left + slot * (index + .5) - barWidth / 2, y: bottom - used, width: barWidth, height, color: stacked ? this.serviceColor(segment.label) : this.color(0) };
                    }),
                };
            }),
        };
    }
}
registry.category("actions").add("custom_crm_sales.sales_dashboard", SalesDashboard);
