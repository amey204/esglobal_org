"""Kitchen requisition and store issue.

The chef asks the store for the ingredients of a day's (or a week's) production. Each line keeps the recipe
basis, what the plan requires (recipe x portions / yield, from the MOs), what the chef requested, what was
approved and what the store issued. Anything above the requirement by more than the company tolerance needs a
reason and the operations manager's approval. The store issues the approved quantity only: an internal transfer
from the kitchen's store to its kitchen floor, and the MOs of those plans then consume from the kitchen floor.
"""
from collections import defaultdict
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

STATES = [('draft', 'Draft'), ('to_approve', 'Waiting Approval'), ('approved', 'Approved'),
          ('issued', 'Issued'), ('cancel', 'Cancelled')]


class ResCompanyRequisition(models.Model):
    _inherit = 'res.company'

    ecs_requisition_tolerance = fields.Float(
        string='Requisition Tolerance %', default=2.0,
        help='A chef may request up to this much above the plan without approval. Above it the line needs a '
             'reason and the operations manager\'s approval.')
    ecs_requisition_scope = fields.Selection(
        [('day', 'Day'), ('week', 'Week')], string='Requisition Covers', default='day',
        help='Default period of a requisition: the production of one day or of a whole week.')


class EcsKitchenFloor(models.Model):
    _inherit = 'ecs.kitchen'

    def _ecs_floor_location(self):
        """The kitchen floor: where issued ingredients wait for production (created on first use)."""
        self.ensure_one()
        warehouse = self.warehouse_id
        if not warehouse:
            raise UserError(_('Set the warehouse (store) of %s first.', self.display_name))
        Location = self.env['stock.location'].sudo()
        floor = Location.search([('location_id', '=', warehouse.view_location_id.id),
                                 ('name', '=', 'Kitchen Floor')], limit=1)
        if not floor:
            floor = Location.create({'name': 'Kitchen Floor', 'location_id': warehouse.view_location_id.id,
                                     'usage': 'internal', 'company_id': warehouse.company_id.id})
        return floor


class EcsKitchenRequisition(models.Model):
    _name = 'ecs.kitchen.requisition'
    _description = 'Kitchen Requisition'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'date_from desc, id desc'

    name = fields.Char(default=lambda self: _('New'), readonly=True, copy=False)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    kitchen_id = fields.Many2one('ecs.kitchen', required=True, index=True, tracking=True,
                                 domain="[('company_id', '=', company_id)]")
    scope = fields.Selection([('day', 'Day'), ('week', 'Week')], required=True, string='Covers',
                             default=lambda self: self.env.company.ecs_requisition_scope or 'day')
    date_from = fields.Date(required=True, string='From', default=lambda self: fields.Date.context_today(self) +
                            timedelta(days=1))
    date_to = fields.Date(compute='_compute_date_to', store=True, readonly=False, string='To')
    plan_ids = fields.Many2many('ecs.production.plan', string='Production Plans', readonly=True)
    production_ids = fields.Many2many('mrp.production', string='Manufacturing Orders', readonly=True)
    state = fields.Selection(STATES, default='draft', required=True, tracking=True)
    requested_by = fields.Char(string='Requested By', readonly=True)
    approved_by_id = fields.Many2one('res.users', readonly=True)
    tolerance = fields.Float(related='company_id.ecs_requisition_tolerance', string='Tolerance %')
    line_ids = fields.One2many('ecs.kitchen.requisition.line', 'requisition_id', string='Lines')
    picking_id = fields.Many2one('stock.picking', string='Store Issue', readonly=True, copy=False)
    over_count = fields.Integer(compute='_compute_counts', string='Above Plan')
    value = fields.Monetary(compute='_compute_counts', string='Value to Issue', currency_field='currency_id')
    currency_id = fields.Many2one(related='company_id.currency_id')

    @api.depends('scope', 'date_from')
    def _compute_date_to(self):
        for rec in self:
            if rec.date_from:
                rec.date_to = rec.date_from + timedelta(days=6 if rec.scope == 'week' else 0)

    @api.depends('line_ids.needs_approval', 'line_ids.approved_qty', 'line_ids.requested_qty')
    def _compute_counts(self):
        for rec in self:
            rec.over_count = len(rec.line_ids.filtered('needs_approval'))
            rec.value = sum(l.product_id.standard_price * (l.approved_qty or l.requested_qty) for l in rec.line_ids)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('ecs.kitchen.requisition') or _('New')
        return super().create(vals_list)

    # ------------------------------------------------------------------ loading the plan
    def _ecs_productions(self):
        self.ensure_one()
        plans = self.env['ecs.production.plan'].search([
            ('kitchen_id', '=', self.kitchen_id.id), ('date', '>=', self.date_from), ('date', '<=', self.date_to),
            ('state', 'not in', ('cancel', 'cancelled'))]) if 'kitchen_id' in self.env['ecs.production.plan']._fields \
            else self.env['ecs.production.plan']
        productions = plans.mapped('production_ids')
        if plans and 'ecs_prep_plan_id' in self.env['mrp.production']._fields:
            productions |= self.env['mrp.production'].search([('ecs_prep_plan_id', 'in', plans.ids)])
        productions = productions.filtered(lambda p: p.state not in ('done', 'cancel'))
        return plans, productions

    def action_load_plan(self):
        """Required quantities from the plans' MOs (recipe x portions / yield)."""
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Only a draft requisition can be reloaded.'))
            plans, productions = rec._ecs_productions()
            if not productions:
                raise UserError(_('No open manufacturing orders for %(k)s between %(a)s and %(b)s. Release the '
                                  'production plans first.', k=rec.kitchen_id.display_name, a=rec.date_from,
                                  b=rec.date_to))
            need = defaultdict(float)
            dishes = defaultdict(list)
            for mo in productions:
                for move in mo.move_raw_ids.filtered(lambda m: m.state not in ('done', 'cancel')):
                    qty = move.product_uom._compute_quantity(move.product_uom_qty, move.product_id.uom_id)
                    need[move.product_id] += qty
                    dishes[move.product_id].append('%s %s' % (mo.product_id.name, round(qty, 3)))
            # Sub-recipes prepared by these plans are made on the kitchen floor: only their ingredients are
            # issued, not the sub-recipe itself.
            for prep in productions.filtered(lambda p: 'ecs_prep_plan_id' in p._fields and p.ecs_prep_plan_id):
                made = prep.product_uom_id._compute_quantity(prep.product_qty, prep.product_id.uom_id)
                if prep.product_id in need:
                    need[prep.product_id] = max(need[prep.product_id] - made, 0.0)
                    dishes[prep.product_id].append(_('%s prepared here', round(made, 3)))
            need = {p: q for p, q in need.items() if q > 0.0005}
            old = {l.product_id: l for l in rec.line_ids}
            commands = []
            for product, qty in sorted(need.items(), key=lambda x: x[0].display_name):
                basis = '; '.join(dishes[product])[:250]
                line = old.pop(product, None)
                if line:
                    commands.append(fields.Command.update(line.id, {'required_qty': qty, 'basis': basis}))
                else:
                    commands.append(fields.Command.create({'product_id': product.id, 'required_qty': qty,
                                                           'requested_qty': qty, 'basis': basis}))
            commands += [fields.Command.delete(l.id) for l in old.values()]
            rec.write({'line_ids': commands, 'plan_ids': [fields.Command.set(plans.ids)],
                       'production_ids': [fields.Command.set(productions.ids)]})
        return True

    # ------------------------------------------------------------------ flow
    def action_submit(self):
        for rec in self:
            if not rec.line_ids:
                rec.action_load_plan()
            missing = rec.line_ids.filtered(lambda l: l.needs_approval and not l.reason)
            if missing:
                raise UserError(_('Give the reason for requesting more than the plan: %s',
                                  ', '.join(missing.mapped('product_id.display_name'))))
            if not rec.requested_by:
                rec.requested_by = self.env.user.name
            over = rec.line_ids.filtered('needs_approval')
            for line in rec.line_ids:
                line.approved_qty = line.required_qty if line.needs_approval else line.requested_qty
            if over:
                rec.state = 'to_approve'
                manager = rec.company_id.ecs_ops_manager_id or self.env.ref('base.user_admin')
                rec.activity_schedule('mail.mail_activity_data_todo', user_id=manager.id,
                                      summary=_('Approve extra quantity: %s', rec.name),
                                      note='<br/>'.join('%s: %s more than plan (%s)' % (
                                          l.product_id.display_name, round(l.requested_qty - l.required_qty, 3),
                                          l.reason) for l in over))
            else:
                rec.state = 'approved'
        return True

    def _ecs_check_manager(self):
        if not self.env.user.has_group('esglobal_ecs_delivery.group_ecs_manager'):
            raise UserError(_('Only the Operations Manager approves quantities above the plan.'))

    def action_approve(self):
        self._ecs_check_manager()
        for rec in self.filtered(lambda r: r.state == 'to_approve'):
            for line in rec.line_ids.filtered('needs_approval'):
                line.approved_qty = line.requested_qty
            rec.write({'state': 'approved', 'approved_by_id': self.env.user.id})
            rec.activity_ids.action_feedback(feedback=_('Extra quantity approved'))
        return True

    def action_refuse_extra(self):
        self._ecs_check_manager()
        for rec in self.filtered(lambda r: r.state == 'to_approve'):
            for line in rec.line_ids.filtered('needs_approval'):
                line.approved_qty = line.required_qty
            rec.write({'state': 'approved', 'approved_by_id': self.env.user.id})
            rec.activity_ids.action_feedback(feedback=_('Extra quantity refused: plan quantity issued'))
        return True

    def action_issue(self):
        """Store issues the approved quantities to the kitchen floor; the MOs then consume from there."""
        for rec in self:
            if rec.state != 'approved':
                raise UserError(_('Approve %s before issuing.', rec.name))
            warehouse = rec.kitchen_id.warehouse_id
            floor = rec.kitchen_id._ecs_floor_location()
            lines = rec.line_ids.filtered(lambda l: l.approved_qty > 0)
            if not lines:
                raise UserError(_('Nothing to issue.'))
            picking = self.env['stock.picking'].sudo().create({
                'picking_type_id': warehouse.int_type_id.id, 'location_id': warehouse.lot_stock_id.id,
                'location_dest_id': floor.id, 'origin': rec.name, 'company_id': rec.company_id.id,
                'move_ids': [fields.Command.create({
                    'product_id': l.product_id.id, 'product_uom_qty': l.approved_qty,
                    'product_uom': l.product_id.uom_id.id, 'location_id': warehouse.lot_stock_id.id,
                    'location_dest_id': floor.id, 'company_id': rec.company_id.id,
                    'description_picking': l.product_id.display_name}) for l in lines]})
            picking.action_confirm()
            for move in picking.move_ids:
                move.quantity = move.product_uom_qty
                move.picked = True
            picking.with_context(skip_backorder=True, skip_immediate=True,
                                 skip_sanity_check=True).button_validate()
            for line in lines:
                line.issued_qty = sum(picking.move_ids.filtered(lambda m: m.product_id == line.product_id)
                                      .mapped('quantity'))
            for mo in rec.production_ids.filtered(lambda p: p.state not in ('done', 'cancel')):
                if 'ecs_prep_plan_id' in mo._fields and mo.ecs_prep_plan_id:
                    mo.move_finished_ids.filtered(lambda m: m.state not in ('done', 'cancel')).write(
                        {'location_dest_id': floor.id})
                    mo.location_dest_id = floor
                raw = mo.move_raw_ids.filtered(lambda m: m.state not in ('done', 'cancel'))
                if mo.state in ('confirmed', 'progress') and 'do_unreserve' in dir(mo):
                    mo.do_unreserve()
                raw.write({'location_id': floor.id})
                mo.location_src_id = floor
                if mo.state != 'draft':
                    mo.action_assign()
            rec.write({'state': 'issued', 'picking_id': picking.id})
            rec.message_post(body=_('Issued to the kitchen floor: %s', picking.name))
        return True

    def action_cancel(self):
        self.filtered(lambda r: r.state != 'issued').write({'state': 'cancel'})
        return True

    def action_draft(self):
        self.filtered(lambda r: r.state in ('cancel', 'to_approve', 'approved')).write({'state': 'draft'})
        return True

    @api.model
    def _ecs_from_kitchen(self, plan, lines, who):
        """A requisition sent from the kitchen screen for one production plan (or its week)."""
        scope = plan.company_id.ecs_requisition_scope or 'day'
        start = plan.date - timedelta(days=plan.date.weekday()) if scope == 'week' else plan.date
        rec = self.search([('kitchen_id', '=', plan.kitchen_id.id), ('date_from', '=', start),
                           ('scope', '=', scope), ('state', '=', 'draft')], limit=1)
        if not rec:
            rec = self.create({'company_id': plan.company_id.id, 'kitchen_id': plan.kitchen_id.id,
                               'scope': scope, 'date_from': start})
        rec.action_load_plan()
        asked = {int(l.get('product_id') or 0): l for l in lines or []}
        for line in rec.line_ids:
            got = asked.get(line.product_id.id)
            if got and got.get('qty') not in (None, ''):
                line.write({'requested_qty': float(got['qty']), 'reason': (got.get('reason') or '')[:200]})
        rec.requested_by = who
        rec.action_submit()
        return rec


class EcsKitchenRequisitionLine(models.Model):
    _name = 'ecs.kitchen.requisition.line'
    _description = 'Kitchen Requisition Line'
    _order = 'id'

    requisition_id = fields.Many2one('ecs.kitchen.requisition', required=True, ondelete='cascade', index=True)
    state = fields.Selection(related='requisition_id.state')
    product_id = fields.Many2one('product.product', required=True, string='Item')
    uom_id = fields.Many2one(related='product_id.uom_id', string='Unit')
    basis = fields.Char(string='Recipe Basis', readonly=True, help='Dish and quantity each MO needs.')
    required_qty = fields.Float(string='Required', readonly=True, digits='Product Unit',
                                help='Recipe x portions / yield, from the manufacturing orders.')
    requested_qty = fields.Float(string='Requested', digits='Product Unit')
    over_pct = fields.Float(compute='_compute_over', string='Above Plan %', digits=(5, 1))
    needs_approval = fields.Boolean(compute='_compute_over', store=True)
    reason = fields.Char(string='Reason for Extra')
    approved_qty = fields.Float(string='Approved', digits='Product Unit')
    issued_qty = fields.Float(string='Issued', readonly=True, digits='Product Unit')

    @api.depends('required_qty', 'requested_qty', 'requisition_id.company_id.ecs_requisition_tolerance')
    def _compute_over(self):
        for line in self:
            tol = line.requisition_id.company_id.ecs_requisition_tolerance or 0.0
            over = (line.requested_qty - line.required_qty) / line.required_qty * 100.0 if line.required_qty \
                else (100.0 if line.requested_qty else 0.0)
            line.over_pct = over
            line.needs_approval = over > tol + 1e-6
