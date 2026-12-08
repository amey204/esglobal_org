/** @odoo-module **/

import { registry } from "@web/core/registry";
import { listView } from "@web/views/list/list_view";
import { ListController } from "@web/views/list/list_controller";

/**
 * New opens the full lead form instead of an inline row.
 *
 * The leads list is editable so that Gate 1 can be worked from the list:
 * flip Capacity, pick a Stage, bypass or reject without opening each lead.
 * Creation is the one thing that cannot work that way -- a lead carries
 * required fields that no list column exposes, so an inline row can never
 * satisfy them and Odoo just repeats "Missing required fields" until the
 * row is discarded.
 *
 * The stock controller already does this for a non-editable list: it calls
 * this.props.createRecord(), which switches to the form view. We take that
 * branch unconditionally rather than reimplementing it, so the behaviour
 * stays whatever the web client's own create-in-form does.
 *
 * Editing existing rows in place is untouched; only New is redirected.
 */
export class EsgLeadListController extends ListController {
    async createRecord(params) {
        if (this.props.createRecord) {
            return this.props.createRecord();
        }
        return super.createRecord(params);
    }
}

registry.category("views").add("esg_lead_list", {
    ...listView,
    Controller: EsgLeadListController,
});
