/** @odoo-module **/
// Planning screens: record links (/odoo/<model>/<id>), such as the recipe (BOM) arrows in menus, open in a
// popup over the current screen instead of a new page, so the planner can edit and come back.
import { registry } from "@web/core/registry";

const POPUP_MODELS = new Set(["mrp.bom", "esg.catering.dish", "product.product", "product.template",
    "ecs.week.plan", "ecs.week.plan.day", "ecs.order.planning", "ecs.menu.change", "ecs.trip",
    "ecs.delivery.note", "mrp.production", "purchase.order", "sale.order", "crm.lead"]);
const LINK = /^\/odoo\/([a-z0-9_.]+)\/(\d+)\/?$/;

registry.category("services").add("ecs_popup_links", {
    dependencies: ["action"],
    start(env, { action }) {
        document.addEventListener("click", (ev) => {
            if (ev.defaultPrevented || ev.button !== 0 || ev.ctrlKey || ev.metaKey || ev.shiftKey) {
                return;
            }
            const a = ev.target.closest && ev.target.closest("a[href]");
            if (!a || !a.closest(".o_action_manager")) {
                return;
            }
            let path;
            try {
                const url = new URL(a.getAttribute("href"), window.location.origin);
                if (url.origin !== window.location.origin) {
                    return;
                }
                path = url.pathname;
            } catch {
                return;
            }
            const m = LINK.exec(path);
            if (!m || !POPUP_MODELS.has(m[1])) {
                return;
            }
            ev.preventDefault();
            ev.stopPropagation();
            action.doAction({
                type: "ir.actions.act_window",
                res_model: m[1],
                res_id: Number(m[2]),
                views: [[false, "form"]],
                target: "new",
            });
        }, true);
    },
});
