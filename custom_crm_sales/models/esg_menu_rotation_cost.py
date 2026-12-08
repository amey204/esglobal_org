# -*- coding: utf-8 -*-
"""Industrial catering: cost the menu rotation on the BOQ.

Recipes (BoMs) are made once per dish. The rotation says which dishes are served
on which day; the food cost of one head for one meal is the average, over the
rotation days, of what production will cook that day (same rule as the daily
production plan: every dish of the day at its share of the headcount, a client
version of a dish for its share, the standard dish for the rest).

The average replaces the "Raw food" placeholder of each meal's BOQ line, so the
quotation is priced on the menu the client actually agreed.
"""
import logging

from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

ROTATION_BASIS = 'Menu rotation: average recipe cost per head'


class ProductTemplateMealType(models.Model):
    _inherit = 'product.template'

    esg_meal_type_id = fields.Many2one(
        'esg.catering.meal.type', string='Catering Meal',
        help='Industrial catering: the meal this service bills (Breakfast, Lunch ...). '
             'Its BOQ line takes the food cost of that meal from the menu rotation.')


class CrmLeadRotationCost(models.Model):
    _inherit = 'crm.lead'

    esg_rotation_cost_html = fields.Html(string='Menu Rotation Cost', readonly=True, copy=False, sanitize=False)
    esg_rotation_costed_at = fields.Datetime(string='Rotation Costed On', readonly=True, copy=False)

    # ------------------------------------------------------------------ figures
    def _esg_rotation_days(self):
        cycle = self.esg_cat_cycle_id
        if cycle and cycle.mode == 'weeks' and cycle.length:
            return cycle.length * 7
        if cycle and cycle.length:
            return cycle.length
        return max(self.esg_cat_menu_line_ids.mapped('day') or [7])

    @api.model
    def _esg_line_cost(self, line, cache):
        """Food cost of one head for this menu line (share of the headcount, client version)."""
        def cost_of(dish):
            if dish.id not in cache:
                cache[dish.id] = dish._esg_cost_product()[1] or 0.0
            return cache[dish.id]

        share = line.serving_share or 1.0
        version = line.recipe_dish_id
        tailored = (line.recipe_share or 0.0) if version else 0.0
        return share * (cost_of(version) * tailored if version else 0.0) + share * (1.0 - tailored) * cost_of(line.dish_id)

    def _esg_rotation_figures(self):
        """{meal code: {avg, min, max, days, dishes, no_recipe}} for the lead's rotation."""
        self.ensure_one()
        lead = self.with_company(self.company_id or self.env.company)
        max_day = lead._esg_rotation_days()
        lines = lead.esg_cat_menu_line_ids.filtered(
            lambda l: l.dish_id and l.feedback != 'rejected' and 1 <= l.day <= max_day)
        cache, result = {}, {}
        seq = {m.code: m.sequence for m in self.env['esg.catering.meal.type'].with_context(active_test=False).search([])}
        for meal in sorted(set(lines.mapped('meal')), key=lambda c: (seq.get(c, 99), c)):
            meal_lines = lines.filtered(lambda l: l.meal == meal)
            per_day = {}
            for line in meal_lines:
                per_day[line.day] = per_day.get(line.day, 0.0) + lead._esg_line_cost(line, cache)
            dishes = meal_lines.dish_id | meal_lines.recipe_dish_id
            costs = list(per_day.values())
            result[meal] = {
                'avg': sum(costs) / len(costs) if costs else 0.0,
                'min': min(costs) if costs else 0.0,
                'max': max(costs) if costs else 0.0,
                'days': len(costs),
                'dishes': len(meal_lines.dish_id),
                'no_recipe': dishes.filtered(lambda d: not cache.get(d.id)).mapped('name'),
            }
        return result

    def _esg_meal_requirement(self, code):
        """The meal's service line on the enquiry: product linked to the meal type, else by name."""
        meal = self.env['esg.catering.meal.type'].with_context(active_test=False).search([('code', '=', code)], limit=1)
        reqs = self.esg_service_requirement_ids
        found = reqs.filtered(lambda r: r.product_id.product_tmpl_id.esg_meal_type_id == meal)[:1] if meal else reqs.browse()
        if not found and meal:
            name = (meal.name or '').lower()
            found = reqs.filtered(lambda r: name and (name in (r.product_id.name or '').lower()
                                                      or (r.name or '').lower().startswith(name)))[:1]
        return meal, found

    # ------------------------------------------------------------------ action
    def action_esg_cost_rotation(self):
        for lead in self:
            if lead.esg_cat_mode == 'event':
                raise UserError(_('Event menus are costed from the digital menu. This is for industrial catering.'))
            if not lead.esg_cat_menu_line_ids.filtered('dish_id'):
                raise UserError(_('Plan the menu rotation first (Plan a Day, Copy a Week or the Client Menu Planner).'))
            lead.with_context(esg_rotation_manual=True)._esg_rotation_to_boq()
        return True

    def _esg_rotation_to_boq(self):
        Component = self.env['esg.boq.component.line'].sudo()
        unit = self.env.ref('uom.product_uom_unit')
        for lead in self.sudo():
            figures = lead._esg_rotation_figures()
            weeks = lead.esg_cat_cycle_id.length if lead.esg_cat_cycle_id.mode == 'weeks' else 0
            rows, posted, frozen = [], [], False
            for code, fig in figures.items():
                meal, requirement = lead._esg_meal_requirement(code)
                label = meal.name or code.title()
                boq = requirement.esg_boq_line_id if requirement else self.env['esg.boq.line']
                status = _('no service line for this meal')
                old_cost = False
                current = boq.component_line_ids.filtered(lambda c: (c.cost_basis or '') == ROTATION_BASIS)[:1] \
                    or boq.component_line_ids.filtered(lambda c: (c.description or '').lower().startswith('raw food'))[:1] \
                    if boq else False
                shown = boq
                if boq and lead.esg_rate_fixed:
                    status = _('Rate frozen: BOQ food cost is %.2f. Unfreeze for revision, then cost again to apply.',
                               current.unit_cost if current else 0.0)
                    boq = self.env['esg.boq.line']
                    frozen = True
                elif boq:
                    description = _('Food - menu rotation average per head (%(d)s days: lowest %(lo).2f, highest %(hi).2f)',
                                    d=fig['days'], lo=fig['min'], hi=fig['max'])
                    target = current
                    vals = {'description': description, 'cost_basis': ROTATION_BASIS,
                            'quantity': 1.0, 'unit_cost': round(fig['avg'], 4)}
                    if target:
                        old_cost = target.unit_cost
                        target.write(vals)
                    else:
                        Component.create(dict(vals, boq_line_id=boq.id, lead_id=lead.id, sequence=1,
                                              product_uom_id=unit.id, source_type='internal'))
                    boq.invalidate_recordset()
                    shown = boq
                    status = _('BOQ updated') if old_cost is False or abs(old_cost - fig['avg']) < 0.005 else \
                        _('BOQ updated (was %.2f)', old_cost)
                    posted.append('%s %.2f' % (label, fig['avg']))
                rows.append(Markup(
                    '<tr><td>%s</td><td class="text-end">%s</td><td class="text-end">%s</td>'
                    '<td class="text-end"><b>%.2f</b></td><td class="text-end">%.2f</td><td class="text-end">%.2f</td>'
                    '<td class="text-end">%s</td><td>%s%s</td></tr>') % (
                    label, fig['days'], fig['dishes'], fig['avg'], fig['min'], fig['max'],
                    ('%.2f' % shown.unit_price) if shown else '-', status,
                    Markup('<br/><span class="text-danger">%s</span>') % _('No recipe cost: %s', ', '.join(fig['no_recipe']))
                    if fig['no_recipe'] else ''))
            currency = escape((lead.company_id or self.env.company).currency_id.name or '')
            html = Markup(
                '<div class="small text-muted mb-1">%s</div>'
                '<table class="table table-sm o_esg_rotation_cost"><thead><tr><th>%s</th><th class="text-end">%s</th>'
                '<th class="text-end">%s</th><th class="text-end">%s</th><th class="text-end">%s</th>'
                '<th class="text-end">%s</th><th class="text-end">%s</th><th>%s</th></tr></thead><tbody>%s</tbody></table>') % (
                _('Food cost of one head for one meal, averaged over the %(w)s rotation; %(c)s. '
                  'Recipes are made once per dish; the daily production plan uses the same rule.',
                  w=_('%s-week', weeks) if weeks else _('menu'), c=currency),
                _('Meal'), _('Days planned'), _('Dishes'), _('Average / head'), _('Lowest day'), _('Highest day'),
                _('BOQ price / meal'), _('Status'), Markup('').join(rows))
            lead.write({'esg_rotation_cost_html': html, 'esg_rotation_costed_at': fields.Datetime.now()})
            if frozen and self.env.context.get('esg_rotation_manual'):
                lead.message_post(body=_('Menu rotation costed for review only: the rate is frozen, the BOQ was not changed.'))
            if posted:
                lead.message_post(body=_('Menu rotation costed on the BOQ (food cost per head): %s.', ', '.join(posted)))
        return True


class EsgMenuCycleShareCost(models.Model):
    _inherit = 'esg.menu.cycle.share'

    def _esg_client_save(self, *args, **kwargs):
        result = super()._esg_client_save(*args, **kwargs)
        for share in self:
            try:
                with self.env.cr.savepoint():
                    share.lead_id.sudo()._esg_rotation_to_boq()
            except Exception:  # noqa: BLE001 - costing must never lose the client's menu
                _logger.exception('Menu rotation costing failed for %s', share.lead_id.display_name)
        return result
