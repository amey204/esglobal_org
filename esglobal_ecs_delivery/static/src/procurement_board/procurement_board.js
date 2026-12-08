/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";

const URGENCY_RANK = { late: 0, today: 1, soon: 2, ok: 3 };
const URGENCY_LABEL = { late: "Late", today: "Order today", soon: "Order soon", ok: "On time" };

export class EcsProcurementBoard extends Component {
    static template = "esglobal_ecs_delivery.ProcurementBoard";
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.state = useState({
            data: null, tab: "item", busy: false, selected: {},
            f: { q: "", kitchen: {}, categ: {}, day: {}, status: {}, life: {}, vendor: {}, order: {} }, open: "",
        });
        onWillStart(() => this.load(false));
    }

    async load(refresh) {
        this.state.busy = true;
        try {
            this.state.data = await this.orm.call("ecs.procurement.forecast.line", "ecs_board_data", [], { refresh });
            this.state.selected = {};
        } finally {
            this.state.busy = false;
        }
    }
    async setDays(ev) {
        await this.orm.call("ecs.procurement.forecast.line", "ecs_board_set_days", [parseInt(ev.target.value)]);
        await this.load(false);
    }
    setTab(tab) {
        this.state.tab = tab;
    }
    setFilter(key, ev) {
        this.state.f[key] = ev.target.value;
    }
    toggleOpen(key) {
        this.state.open = this.state.open === key ? "" : key;
    }
    toggleValue(key, value) {
        const set = this.state.f[key];
        if (set[value]) delete set[value];
        else set[value] = true;
    }
    has(key, value) {
        return !!this.state.f[key][value];
    }
    count(key) {
        return Object.keys(this.state.f[key]).length;
    }
    clearFilters() {
        Object.assign(this.state.f, { q: "", kitchen: {}, categ: {}, day: {}, status: {}, life: {}, vendor: {}, order: {} });
        this.state.open = "";
    }
    get filterDefs() {
        const d = this.state.data;
        const orders = {};
        for (const l of d.lines) orders[l.order_id] = `${l.order} · ${l.client}`;
        const vendors = { 0: "No vendor yet" };
        for (const l of d.lines) if (l.vendor_id) vendors[l.vendor_id] = l.vendor;
        return [
            { key: "status", label: "Status", options: [["open", "To buy now"], ["late", "Order today or late"],
                ["novendor", "No vendor yet"], ["awaiting", "Awaiting planning"], ["requested", "Requested / in purchase"]] },
            { key: "life", label: "Shelf life", options: [["fresh", "Fresh: 3 days or less"], ["short", "Short: 4 to 14 days"],
                ["long", "Long life: over 14 days"], ["early", "Too early to buy yet"], ["unset", "Shelf life not set"]] },
            { key: "categ", label: "Item group", options: d.filters.categs.map((c) => [c, c]) },
            { key: "vendor", label: "Vendor", options: Object.entries(vendors) },
            { key: "order", label: "Order", options: Object.entries(orders) },
            { key: "kitchen", label: "Kitchen", options: d.filters.kitchens.map((k) => ["" + k[0], k[1]]) },
            { key: "day", label: "Needed on", options: d.days.map((x) => [x.key, `${x.wd} ${x.label}`]) },
        ];
    }
    get activeChips() {
        const chips = [];
        for (const def of this.filterDefs) {
            const labels = Object.fromEntries(def.options);
            for (const v of Object.keys(this.state.f[def.key])) {
                chips.push({ key: def.key, value: v, label: `${def.label}: ${labels[v] || v}` });
            }
        }
        return chips;
    }

    // ------------------------------------------------------------ data
    get days() {
        const d = this.state.data;
        const picked = this.state.f.day;
        if (Object.keys(picked).length) {
            return d.days.filter((x) => picked[x.key]);
        }
        if (this.bucketMode !== "day") {
            // Month / contract windows: one column per week (or month) instead of one per day.
            const seen = {};
            const cols = [];
            for (const l of this.lines) {
                const k = this.bucket(l.date);
                if (!seen[k]) {
                    seen[k] = true;
                    cols.push({ key: k, wd: this.bucketMode === "week" ? "Week of" : "Month",
                                label: this.bucketLabel(k), today: false });
                }
            }
            return cols.sort((a, b) => (a.key < b.key ? -1 : 1));
        }
        // Only the days something is needed on (keeps the grid narrow and readable).
        const used = new Set(this.lines.map((l) => l.date));
        const shown = d.days.filter((x) => used.has(x.key));
        return shown.length ? shown : d.days.slice(0, 1);
    }
    get lines() {
        const d = this.state.data;
        const f = this.state.f;
        const q = f.q.trim().toLowerCase();
        const today = d.today;
        const any = (set) => Object.keys(set).length > 0;
        const lifeOk = (l, p) => {
            const sl = p.shelf || 0;
            return (f.life.fresh && sl > 0 && sl <= 3) || (f.life.short && sl > 3 && sl <= 14)
                || (f.life.long && sl > 14) || (f.life.unset && !sl)
                || (f.life.early && l.state === "open" && l.buy_from && l.buy_from > today);
        };
        const statusOk = (l) => (f.status.open && l.state === "open")
            || (f.status.awaiting && l.state === "awaiting") || (f.status.requested && l.state === "requested")
            || (f.status.late && l.state === "open" && l.order_by && l.order_by <= today)
            || (f.status.novendor && l.state === "open" && !l.vendor_id);
        return d.lines.filter((l) => {
            const p = d.products[l.product_id] || {};
            if (any(f.kitchen) && !f.kitchen["" + l.kitchen_id]) return false;
            if (any(f.categ) && !f.categ[p.categ]) return false;
            if (any(f.day) && !f.day[l.date]) return false;
            if (any(f.vendor) && !f.vendor["" + (l.vendor_id || 0)]) return false;
            if (any(f.order) && !f.order["" + l.order_id]) return false;
            if (any(f.status) && !statusOk(l)) return false;
            if (any(f.life) && !lifeOk(l, p)) return false;
            if (q) {
                const hay = `${p.name} ${p.categ} ${l.order} ${l.client} ${l.vendor} ${l.kitchen}`.toLowerCase();
                if (!hay.includes(q)) return false;
            }
            return true;
        });
    }
    summarize(lines) {
        const open = lines.filter((l) => l.state === "open");
        const awaiting = lines.filter((l) => l.state === "awaiting");
        const requested = lines.filter((l) => l.state === "requested");
        const sum = (ls, k) => ls.reduce((a, l) => a + (l[k] || 0), 0);
        let urgency = "";
        for (const l of open) {
            if (!urgency || URGENCY_RANK[l.urgency] < URGENCY_RANK[urgency]) urgency = l.urgency;
        }
        const orderBy = open.map((l) => l.order_by).filter(Boolean).sort()[0] || "";
        const buyFrom = open.map((l) => l.buy_from).filter(Boolean).sort()[0] || "";
        const today = this.state.data.today;
        let status, label;
        if (open.length && buyFrom && buyFrom > today && open.every((l) => l.buy_from && l.buy_from > today)) {
            status = "early";
            label = "Buy from " + this.shortDate(buyFrom);
        } else if (open.length) {
            status = urgency || "ok";
            label = URGENCY_LABEL[status];
        } else if (requested.length) {
            status = "requested";
            label = [...new Set(requested.map((l) => l.stage_label))].join(" / ");
        } else {
            status = "awaiting";
            label = "Awaiting planning";
        }
        return {
            open, awaiting, requested,
            openQty: sum(open, "to_buy"), awaitingQty: sum(awaiting, "to_buy"), requestedQty: sum(requested, "to_buy"),
            value: sum(open, "amount"), totalValue: sum(lines, "amount"), stock: sum(lines, "stock"),
            orderBy, buyFrom, status, label,
            firstDate: lines.map((l) => l.date).sort()[0] || "",
            orders: [...new Set(lines.map((l) => l.order))].join(", "),
            vendors: [...new Set(lines.map((l) => l.vendor).filter(Boolean))].join(", "),
            docs: [...new Set(requested.map((l) => l.doc).filter(Boolean))].join(", "),
            ids: open.map((l) => l.id),
            noVendor: open.filter((l) => !l.vendor_id).length,
            items: new Set(lines.map((l) => l.product_id)).size,
        };
    }
    get bucketMode() {
        const n = (this.state.data && this.state.data.days_n) || 5;
        return n > 62 ? "month" : n > 14 ? "week" : "day";
    }
    bucket(dateStr) {
        if (this.bucketMode === "day") return dateStr;
        if (this.bucketMode === "month") return dateStr.slice(0, 7);
        const d = new Date(dateStr + "T00:00:00Z");
        const monday = new Date(d.getTime() - ((d.getUTCDay() + 6) % 7) * 86400000);
        return monday.toISOString().slice(0, 10);
    }
    bucketLabel(key) {
        const d = new Date((key.length === 7 ? key + "-01" : key) + "T00:00:00Z");
        return key.length === 7
            ? d.toLocaleDateString("en-GB", { month: "short", year: "numeric", timeZone: "UTC" })
            : d.toLocaleDateString("en-GB", { day: "2-digit", month: "short", timeZone: "UTC" });
    }
    itemRow(pid, lines) {
        const d = this.state.data;
        const p = d.products[pid] || {};
        const cells = {};
        for (const l of lines) {
            const ck = this.bucket(l.date);
            const c = (cells[ck] = cells[ck] || { q: 0, k: "awaiting" });
            c.q += l.to_buy;
            if (l.state === "open") c.k = "open";
            else if (l.state === "requested" && c.k !== "open") c.k = "requested";
        }
        return { key: "p" + pid, pid, p, cells, s: this.summarize(lines) };
    }
    sortRows(rows) {
        const rank = (s) => (s.status in URGENCY_RANK ? URGENCY_RANK[s.status] : s.status === "early" ? 4 : s.status === "requested" ? 5 : 6);
        return rows.sort((a, b) => rank(a.s) - rank(b.s) || (a.p ? a.p.name.localeCompare(b.p.name) : 0));
    }
    get itemRows() {
        const by = {};
        for (const l of this.lines) (by[l.product_id] = by[l.product_id] || []).push(l);
        return this.sortRows(Object.entries(by).map(([pid, ls]) => this.itemRow(pid, ls)));
    }
    get groupRows() {
        // One block per item, with each order that needs it underneath: request the whole item or one order's share.
        const d = this.state.data;
        const by = {};
        for (const l of this.lines) (by[l.product_id] = by[l.product_id] || []).push(l);
        return this.sortRows(Object.entries(by).map(([pid, ls]) => {
            const row = this.itemRow(pid, ls);
            const orders = {};
            for (const l of ls) (orders[l.order_id] = orders[l.order_id] || []).push(l);
            row.subs = Object.entries(orders).map(([oid, ol]) => {
                const sub = this.itemRow(pid, ol);
                const meta = d.orders[oid] || {};
                sub.key = row.key + "o" + oid;
                sub.title = `${ol[0].order} · ${ol[0].client}`;
                sub.kind = meta.kind || "";
                sub.kitchen = [...new Set(ol.map((l) => l.kitchen).filter(Boolean))].join(", ");
                return sub;
            }).sort((a, b) => a.title.localeCompare(b.title));
            return row;
        }));
    }
    cards(field, nameOf) {
        const by = {};
        for (const l of this.lines) {
            const k = l[field] || 0;
            (by[k] = by[k] || []).push(l);
        }
        return Object.entries(by).map(([k, ls]) => ({ key: field + k, id: parseInt(k) || false,
            name: nameOf(k, ls), lines: ls, s: this.summarize(ls),
            dates: [...new Set(ls.map((l) => l.date))].sort().map((x) => x.slice(8, 10) + "/" + x.slice(5, 7)).join(", "),
        })).sort((a, b) => a.s.firstDate.localeCompare(b.s.firstDate) || a.name.localeCompare(b.name));
    }
    get orderCards() {
        const meta = this.state.data.orders;
        return this.cards("order_id", (k, ls) => `${ls[0].order} · ${ls[0].client}`).map((c) => ({ ...c, meta: meta[c.id] || {} }));
    }
    get vendorGroups() {
        const by = {};
        for (const l of this.lines) (by[l.vendor_id || 0] = by[l.vendor_id || 0] || []).push(l);
        return Object.entries(by).map(([vid, ls]) => {
            const items = {};
            for (const l of ls) (items[l.product_id] = items[l.product_id] || []).push(l);
            return {
                key: "v" + vid, id: parseInt(vid) || false,
                name: ls[0].vendor || "No vendor yet (choose at RFQ)",
                s: this.summarize(ls),
                items: this.sortRows(Object.entries(items).map(([pid, il]) => this.itemRow(pid, il))),
            };
        }).sort((a, b) => (a.id ? 0 : 1) - (b.id ? 0 : 1) || (b.s.open.length ? 1 : 0) - (a.s.open.length ? 1 : 0)
            || a.name.localeCompare(b.name));
    }
    get vendorCards() {
        return this.cards("vendor_id", (k, ls) => ls[0].vendor || "No vendor yet (choose at RFQ)");
    }
    get kitchenCards() {
        return this.cards("kitchen_id", (k, ls) => ls[0].kitchen || "No kitchen");
    }

    // ------------------------------------------------------------ selection
    isSel(s) {
        return s.ids.length > 0 && s.ids.every((id) => this.state.selected[id]);
    }
    toggle(s) {
        if (!s.ids.length) {
            return this.explain(s);
        }
        const on = !this.isSel(s);
        for (const id of s.ids) {
            if (on) this.state.selected[id] = true;
            else delete this.state.selected[id];
        }
    }
    explain(s) {
        let msg = "Nothing to buy here: covered by stock.";
        if (s.awaiting.length) {
            const orders = [...new Set(s.awaiting.map((l) => l.order))].join(", ");
            msg = `Awaiting planning for ${orders}. Procurement can request it once planning hands the order over (events) or confirms the week (contracts).`;
        } else if (s.requested.length) {
            msg = `Already requested: ${s.docs || s.label}.`;
        }
        this.notification.add(msg, { type: "info" });
    }
    toggleAll() {
        const ids = this.lines.filter((l) => l.state === "open").map((l) => l.id);
        const all = ids.length && ids.every((id) => this.state.selected[id]);
        this.state.selected = {};
        if (!all) for (const id of ids) this.state.selected[id] = true;
        if (!ids.length) this.notification.add("Nothing in this view can be requested yet (awaiting planning or already requested).", { type: "info" });
    }
    get selectedIds() {
        return Object.keys(this.state.selected).map((x) => parseInt(x));
    }
    get selectedValue() {
        const sel = this.state.selected;
        return this.state.data.lines.filter((l) => sel[l.id]).reduce((a, l) => a + l.amount, 0);
    }

    // ------------------------------------------------------------ actions
    async create(ids) {
        if (!ids.length) {
            return;
        }
        this.state.busy = true;
        try {
            const result = await this.orm.call("ecs.procurement.forecast.line", "ecs_board_create", [ids]);
            this.notification.add("Purchase request created. Submit it for approval; vendors are chosen when the RFQs are made.", { type: "success" });
            await this.load(false);
            if (result) this.action.doAction(result, { onClose: () => this.load(false) });
        } finally {
            this.state.busy = false;
        }
    }
    runAction(a) {
        if (a.op === "create") return this.create(a.line_ids);
        if (a.op === "planning") return this.open("ecs.order.planning", a.res_id);
        if (a.op === "week") return this.open("ecs.week.plan", a.res_id);
        if (a.op === "purchase") return this.open("purchase.order", a.res_id);
        if (a.op === "requests") {
            return this.action.doAction({ type: "ir.actions.act_window", name: "Purchase Requests",
                res_model: "ecs.purchase.request", views: [[false, "list"], [false, "form"]], domain: a.domain },
                { onClose: () => this.load(false) });
        }
        if (a.op === "recipes") {
            return this.action.doAction({ type: "ir.actions.act_window", name: "Recipes", res_model: "mrp.bom",
                views: [[false, "list"], [false, "form"]], domain: [["product_id", "in", a.product_ids]] });
        }
    }
    open(model, id) {
        if (id) {
            this.action.doAction({ type: "ir.actions.act_window", res_model: model, res_id: id, views: [[false, "form"]] },
                { onClose: () => this.load(false) });
        }
    }
    async priceHistory(productId) {
        const action = await this.orm.call("ecs.procurement.forecast.line", "ecs_board_price_history", [parseInt(productId)]);
        this.action.doAction(action);
    }
    openRequests() {
        this.action.doAction("esglobal_ecs_delivery.action_ecs_purchase_request");
    }
    openPurchases() {
        this.action.doAction("purchase.purchase_rfq");
    }
    openList() {
        this.action.doAction("esglobal_ecs_delivery.action_ecs_procurement_forecast");
    }
    fmt(n) {
        return n ? n.toLocaleString("en-US", { maximumFractionDigits: 2 }) : "";
    }
    money(n) {
        return (this.state.data.currency || "") + " " + Math.round(n || 0).toLocaleString("en-US");
    }
    shortDate(iso) {
        if (!iso) return "";
        const d = new Date(iso + "T00:00:00");
        return d.toLocaleDateString("en-GB", { weekday: "short", day: "2-digit", month: "short" });
    }
}

registry.category("actions").add("ecs_procurement_board", EcsProcurementBoard);
