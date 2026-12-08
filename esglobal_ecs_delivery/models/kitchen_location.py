"""Kitchens chosen on the enquiry, delivery points bound to a kitchen, and kitchen-bound user access.

* Central kitchen: pick ECS central kitchen(s) from the Kitchens master.
* Client-premises / dedicated kitchen: add the client's kitchen location(s), one or several; each is a
  Kitchens master record of that type, for that client.
* Every delivery point is served from one of the deal's kitchens, so its daily mandates, production plan,
  manufacturing orders and the kitchen screen belong to that kitchen.
* Users with Allowed Kitchens set see only those kitchens' plans, mandates, MOs and wastage.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError

# Enquiry "Kitchen" choice -> Kitchens master type.
KITCHEN_TYPE_FOR_MODEL = {'central': 'central', 'onsite': 'client_premises', 'ecs_operated': 'ecs_at_client'}


class CrmLeadKitchens(models.Model):
    _inherit = 'crm.lead'

    ecs_kitchen_type = fields.Char(compute='_compute_ecs_kitchen_type')
    ecs_kitchen_ids = fields.Many2many(
        'ecs.kitchen', 'crm_lead_ecs_kitchen_rel', 'lead_id', 'kitchen_id', string='Kitchens',
        help='Central kitchen: pick from the Kitchens master. Client-premises or dedicated kitchen: add the '
             'kitchen location(s) at the client. Each delivery point is served from one of these.')

    @api.depends('esg_cat_kitchen')
    def _compute_ecs_kitchen_type(self):
        for lead in self:
            lead.ecs_kitchen_type = KITCHEN_TYPE_FOR_MODEL.get(lead.esg_cat_kitchen or '', False)

    @api.onchange('esg_cat_kitchen')
    def _onchange_ecs_kitchen_model(self):
        for lead in self:
            wanted = KITCHEN_TYPE_FOR_MODEL.get(lead.esg_cat_kitchen or '')
            lead.ecs_kitchen_ids = lead.ecs_kitchen_ids.filtered(lambda k: k.kitchen_type == wanted)
            if wanted == 'central' and not lead.ecs_kitchen_ids:
                default = self.env['ecs.kitchen']._ecs_default(lead.company_id or self.env.company)
                if default:
                    lead.ecs_kitchen_ids = default

    @api.onchange('ecs_kitchen_ids')
    def _onchange_ecs_kitchens_sites(self):
        for lead in self:
            first = lead.ecs_kitchen_ids[:1]
            for site in lead.esg_cat_site_ids:
                if not site.ecs_kitchen_id or site.ecs_kitchen_id not in lead.ecs_kitchen_ids:
                    site.ecs_kitchen_id = first

    def _ecs_sync_site_kitchens(self):
        """Delivery points without a kitchen (or with one no longer on the deal) take the deal's first kitchen."""
        for lead in self:
            first = lead.ecs_kitchen_ids[:1]
            if not first:
                continue
            lead.esg_cat_site_ids.filtered(
                lambda s: not s.ecs_kitchen_id or s.ecs_kitchen_id not in lead.ecs_kitchen_ids
            ).write({'ecs_kitchen_id': first.id})

    @api.model_create_multi
    def create(self, vals_list):
        leads = super().create(vals_list)
        leads._ecs_sync_site_kitchens()
        return leads

    def write(self, vals):
        result = super().write(vals)
        if 'ecs_kitchen_ids' in vals or 'esg_cat_site_ids' in vals:
            self._ecs_sync_site_kitchens()
        return result


class SaleOrderKitchens(models.Model):
    _inherit = 'sale.order'

    ecs_kitchen_ids = fields.Many2many(
        'ecs.kitchen', 'sale_order_ecs_kitchen_rel', 'order_id', 'kitchen_id', string='Kitchens', copy=True,
        help='Kitchens serving this order: from the enquiry.')

    @api.model_create_multi
    def create(self, vals_list):
        orders = super().create(vals_list)
        for order in orders.filtered(lambda o: not o.ecs_kitchen_ids and o.opportunity_id.ecs_kitchen_ids):
            order.ecs_kitchen_ids = order.opportunity_id.ecs_kitchen_ids
        return orders

    def action_ecs_prepare_baseline(self):
        """Each delivery point's kitchen, else the order's first kitchen, else the company default."""
        res = super().action_ecs_prepare_baseline()
        for order in self.filtered('ecs_kitchen_ids'):
            first = order.ecs_kitchen_ids[:1]
            sites = {site.name: site.ecs_kitchen_id for site in order.esg_cat_site_ids}
            for baseline in order.ecs_baseline_ids:
                # An event (or an order without delivery points) has no site kitchen: use the order's kitchen.
                kitchen = sites.get(baseline.site_name)
                if not kitchen or kitchen not in order.ecs_kitchen_ids:
                    kitchen = first
                if baseline.kitchen_id != kitchen:
                    baseline.kitchen_id = kitchen
        return res


class ResUsersKitchens(models.Model):
    _inherit = 'res.users'

    ecs_kitchen_ids = fields.Many2many(
        'ecs.kitchen', 'res_users_ecs_kitchen_rel', 'user_id', 'kitchen_id', string='Allowed Kitchens',
        help='Kitchen / driver users: only these kitchens\' production plans, mandates, manufacturing orders '
             'and wastage. Empty = every kitchen of their companies. Operations managers always see all.')

    @property
    def SELF_READABLE_FIELDS(self):
        return super().SELF_READABLE_FIELDS + ['ecs_kitchen_ids']


class EcsProductionPlanKitchenStore(models.Model):
    _inherit = 'ecs.production.plan'

    def action_create_manufacturing_orders(self):
        """Cook from the plan's own kitchen store: a client kitchen without a store would use the central one."""
        for plan in self:
            if plan.kitchen_id and not plan.kitchen_id.warehouse_id:
                raise UserError(_('Kitchen %s has no Warehouse / Store. Set it on the kitchen so ingredients are '
                                  'taken from, and cooked food put into, that kitchen\'s stock.',
                                  plan.kitchen_id.display_name))
        return super().action_create_manufacturing_orders()


class EcsDeliveryNoteFoodReady(models.Model):
    _inherit = 'ecs.delivery.note'

    ecs_food_ready = fields.Boolean(string='Food Ready', readonly=True, copy=False, index=True,
                                    help='Every dish of this meal is booked as cooked in the kitchen: '
                                         'the note can go on a trip.')
    ecs_ready_at = fields.Datetime(string='Ready At', readonly=True, copy=False)
    ecs_kitchen_id = fields.Many2one(related='mandate_id.kitchen_id', store=True, string='Kitchen')


class EcsProductionPlanFoodReady(models.Model):
    _inherit = 'ecs.production.plan'

    def _ecs_refresh_food_ready(self):
        """A meal whose dishes are all cooked: its delivery notes are created (if needed) and marked ready."""
        Note = self.env['ecs.delivery.note']
        for plan in self:
            for meal in set(plan.line_ids.mapped('meal')):
                lines = plan.line_ids.filtered(lambda l: l.meal == meal and l.production_id)
                if not lines or any(l.production_id.state != 'done' for l in lines.filtered(
                        lambda l: l.production_id.state != 'cancel')):
                    continue
                mandates = plan.mandate_ids.filtered(lambda m: m.meal == meal and m.state in ('confirmed', 'planned'))
                todo = mandates.filtered(lambda m: not m.delivery_note_id)
                if todo:
                    try:
                        with self.env.cr.savepoint():
                            todo.action_create_delivery_notes()
                    except UserError:
                        pass
                notes = mandates.mapped('delivery_note_id').filtered(lambda n: not n.ecs_food_ready)
                if notes:
                    notes.write({'ecs_food_ready': True, 'ecs_ready_at': fields.Datetime.now()})
                    label = dict(plan.line_ids._fields['meal']._description_selection(self.env)).get(meal, meal)
                    plan.message_post(body=_('%(meal)s is cooked: %(n)s delivery note(s) ready for transport.',
                                             meal=label, n=len(notes)))
        return True


class MrpProductionFoodReady(models.Model):
    _inherit = 'mrp.production'

    def button_mark_done(self):
        result = super().button_mark_done()
        done = self.filtered(lambda p: p.state == 'done')
        if done:
            plans = self.env['ecs.production.plan'].sudo().search([('production_ids', 'in', done.ids)])
            plans._ecs_refresh_food_ready()
        return result


class EcsTripDriverNotes(models.Model):
    _inherit = 'ecs.trip'

    @api.model_create_multi
    def create(self, vals_list):
        trips = super().create(vals_list)
        trips._ecs_driver_to_notes()
        return trips

    def write(self, vals):
        result = super().write(vals)
        if 'driver_id' in vals or 'stop_ids' in vals:
            self._ecs_driver_to_notes()
        return result

    def _ecs_driver_to_notes(self):
        """The trip's driver drives its delivery notes that have not left yet, so they see them."""
        for trip in self.filtered('driver_id'):
            notes = (trip.stop_ids.mapped('delivery_note_ids') | trip.stop_ids.mapped('delivery_note_id')).filtered(
                lambda n: n.state in ('draft', 'packed') and n.driver_id != trip.driver_id)
            if notes:
                notes.sudo().write({'driver_id': trip.driver_id.id})
