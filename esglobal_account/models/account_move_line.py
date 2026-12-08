# -*- coding: utf-8 -*-
from itertools import product

from odoo import api, models


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    @api.depends("account_id", "partner_id", "product_id")
    def _compute_analytic_distribution(self):
        # Keep Odoo's native analytic distribution model behavior (partner,
        # product, account prefix, company, and plan defaults).
        super()._compute_analytic_distribution()
        for line in self:
            if line.account_id.cost_center_ids:
                line._esg_apply_cost_center_distribution()

    @api.model
    def _esg_build_cost_center_distribution(self, cost_centers):
        """Build valid analytic distribution keys from configured cost centers.

        Each configured analytic plan receives 100%. Multiple cost centers in
        one plan share that plan evenly; selections across plans are combined
        into the cartesian set of valid analytic distribution keys.
        """
        centers_by_plan = {}
        for center in cost_centers:
            centers_by_plan.setdefault(center.root_plan_id.id, []).append(center)

        ordered_groups = [
            sorted(centers, key=lambda center: center.id)
            for _plan_id, centers in sorted(centers_by_plan.items())
        ]
        if not ordered_groups:
            return {}, self.env["account.analytic.plan"]

        distribution = {}
        percentage = 100.0
        for centers in ordered_groups:
            percentage /= len(centers)
        for combination in product(*ordered_groups):
            account_ids = sorted(center.id for center in combination)
            distribution[",".join(map(str, account_ids))] = percentage

        root_plans = cost_centers.root_plan_id
        return distribution, root_plans

    def _esg_apply_cost_center_distribution(self, previous_cost_centers=None, current_cost_centers=None):
        """Replace only plans controlled by the account's Cost Centers field."""
        for line in self:
            old_centers = previous_cost_centers or self.env["account.analytic.account"]
            new_centers = (
                current_cost_centers
                if current_cost_centers is not None
                else line.account_id.cost_center_ids
            )
            touched_plans = (old_centers | new_centers).root_plan_id
            if not touched_plans:
                continue

            distribution, _mapped_plans = line._esg_build_cost_center_distribution(new_centers)
            distribution["__update__"] = touched_plans.mapped(lambda plan: plan._column_name())
            line.analytic_distribution = line._merge_distribution(
                old_distribution=dict(line.analytic_distribution or {}),
                new_distribution=distribution,
            )

    @api.onchange("account_id")
    def _inverse_account_id(self):
        previous_cost_centers = [line._origin.account_id.cost_center_ids for line in self]
        # Clear values supplied by the previous account before Odoo applies
        # its native distribution defaults for the newly selected account.
        for line, previous_centers in zip(self, previous_cost_centers):
            if previous_centers:
                line._esg_apply_cost_center_distribution(
                    previous_cost_centers=previous_centers,
                    current_cost_centers=self.env["account.analytic.account"],
                )
        result = super()._inverse_account_id()
        for line, previous_centers in zip(self, previous_cost_centers):
            if line.account_id.cost_center_ids:
                line._esg_apply_cost_center_distribution(
                    previous_cost_centers=previous_centers,
                )
        return result

    def write(self, vals):
        if "account_id" in vals and "analytic_distribution" not in vals and not self.env.context.get("esg_skip_cost_center_reset"):
            empty_centers = self.env["account.analytic.account"]
            for line in self:
                if line.account_id.id != vals["account_id"] and line.account_id.cost_center_ids:
                    # Do this before changing the account so the native compute
                    # can apply any matching distribution model for the new one.
                    line.with_context(esg_skip_cost_center_reset=True)._esg_apply_cost_center_distribution(
                        previous_cost_centers=line.account_id.cost_center_ids,
                        current_cost_centers=empty_centers,
                    )
        return super().write(vals)
