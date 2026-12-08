/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { FormController } from "@web/views/form/form_controller";
import { ListController } from "@web/views/list/list_controller";
import { KanbanController } from "@web/views/kanban/kanban_controller";

for (const Controller of [FormController, ListController, KanbanController]) {
    patch(Controller.prototype, {
        getStaticActionMenuItems() {
            const items = { ...super.getStaticActionMenuItems() };
            const arch = this.props.archInfo.xmlDoc;
            if (arch.getAttribute("data-access-rights-hide-archive") === "1") {
                delete items.archive;
                delete items.unarchive;
            }
            if (arch.getAttribute("data-access-rights-hide-export") === "1") {
                delete items.export;
            }
            return items;
        },
    });
}
