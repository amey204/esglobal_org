"""Purchase Request: what procurement needs to buy, before any vendor is chosen.

Raised from the Procurement Forecast (or by hand): one line per item and kitchen store, with the quantity,
the date it is needed and the orders it is for. A vendor may be suggested but is not required. The request
is submitted and approved, then the buyer picks the vendor per line and creates the RFQs: one per vendor and
kitchen store. From there it is the standard purchase flow (send RFQ, confirm PO, receive goods / GRN), and
the forecast lines follow each step.
"""
from collections import defaultdict
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .common import local_to_utc, local_today

PR_STATES = [('draft', 'Draft'), ('submitted', 'To Approve'), ('approved', 'Approved'),
             ('rfq', 'RFQ Created'), ('done', 'Done'), ('cancel', 'Cancelled')]


class EcsPurchaseRequest(models.Model):
    _name = 'ecs.purchase.request'
    _description = 'Purchase Request'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'id desc'

    name = fields.Char(default=lambda s: _('New'), readonly=True, copy=False, index=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda s: s.env.company, index=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    requested_by = fields.Many2one('res.users', default=lambda s: s.env.user, string='Requested By', tracking=True)
    approved_by = fields.Many2one('res.users', readonly=True, copy=False, tracking=True)
    state = fields.Selection(PR_STATES, default='draft', required=True, tracking=True, index=True)
    need_date = fields.Date(compute='_compute_totals', store=True, string='First Need')
    order_names = fields.Char(compute='_compute_totals', store=True, string='For Orders')
    amount = fields.Monetary(compute='_compute_totals', store=True, string='Estimated Value')
    line_ids = fields.One2many('ecs.purchase.request.line', 'request_id', string='Items', copy=True)
    purchase_ids = fields.Many2many('purchase.order', compute='_compute_purchases', string='RFQs / POs')
    purchase_count = fields.Integer(compute='_compute_purchases')
    no_vendor = fields.Integer(compute='_compute_totals', store=True, string='Without Vendor')
    note = fields.Text()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('ecs.purchase.request') or _('New')
        return super().create(vals_list)

    @api.depends('line_ids.need_date', 'line_ids.order_names', 'line_ids.amount', 'line_ids.vendor_id')
    def _compute_totals(self):
        for pr in self:
            dates = [d for d in pr.line_ids.mapped('need_date') if d]
            pr.need_date = min(dates) if dates else False
            names = set()
            for line in pr.line_ids:
                names |= set(filter(None, (line.order_names or '').split(', ')))
            pr.order_names = ', '.join(sorted(names)) or False
            pr.amount = sum(pr.line_ids.mapped('amount'))
            pr.no_vendor = len(pr.line_ids.filtered(lambda l: not l.vendor_id and not l.purchase_line_id))

    def _compute_purchases(self):
        for pr in self:
            pr.purchase_ids = pr.line_ids.purchase_line_id.order_id
            pr.purchase_count = len(pr.purchase_ids)

    # ------------------------------------------------------------------ from the forecast
    @api.model
    def _ecs_from_forecast(self, forecast_lines):
        """One request; one line per item and kitchen, quantities summed over days and orders."""
        company = forecast_lines.company_id[:1]
        groups = defaultdict(lambda: self.env['ecs.procurement.forecast.line'])
        for line in forecast_lines:
            groups[(line.product_id, line.kitchen_id)] |= line
        lines_vals = []
        for (product, kitchen), group in groups.items():
            vendors = group.vendor_id
            first = group.sorted('date')[:1]
            lines_vals.append({
                'product_id': product.id, 'kitchen_id': kitchen.id or False,
                'qty': sum(group.mapped('to_buy')), 'need_date': min(group.mapped('date')),
                'order_by': min(d for d in group.mapped('order_by') if d) if any(group.mapped('order_by')) else False,
                'vendor_id': vendors.id if len(vendors) == 1 else False,
                'price': first.price,
                'order_names': ', '.join(sorted(set(group.mapped('order_id.name')))),
                'forecast_line_ids': [(6, 0, group.ids)],
            })
        request = self.create({'company_id': company.id, 'line_ids': [(0, 0, v) for v in lines_vals]})
        request.message_post(body=_('Raised from the procurement forecast (%s line(s)).', len(forecast_lines)))
        return request

    # ------------------------------------------------------------------ workflow
    def action_submit(self):
        for pr in self:
            if not pr.line_ids:
                raise UserError(_('Add at least one item.'))
            pr.state = 'submitted'
            approver = pr.company_id.ecs_proc_user_id or pr.company_id.ecs_ops_manager_id
            if approver and approver != self.env.user:
                pr.activity_schedule('mail.mail_activity_data_todo', user_id=approver.id,
                                     summary=_('Approve %s', pr.name), date_deadline=pr.need_date or False)
        return True

    def action_approve(self):
        if not (self.env.user.has_group('esglobal_ecs_delivery.group_ecs_manager')
                or self.env.user.has_group('purchase.group_purchase_manager')):
            raise UserError(_('Only a procurement or operations manager can approve purchase requests.'))
        for pr in self.filtered(lambda p: p.state in ('draft', 'submitted')):
            pr.write({'state': 'approved', 'approved_by': self.env.uid})
            pr.activity_ids.action_feedback(feedback=_('Approved'))
        return True

    def action_create_rfqs(self):
        """One RFQ per vendor and kitchen store; the vendor is required here, not before."""
        self.ensure_one()
        if self.state not in ('approved', 'rfq'):
            raise UserError(_('Approve the request first.'))
        lines = self.line_ids.filtered(lambda l: not l.purchase_line_id and l.qty > 0)
        if not lines:
            raise UserError(_('Every line already has an RFQ.'))
        missing = lines.filtered(lambda l: not l.vendor_id)
        if missing:
            raise UserError(_('Choose a vendor for: %s (only needed now, to send the RFQ).',
                              ', '.join(missing.mapped('product_id.display_name'))))
        company = self.company_id
        self.env['ecs.production.plan']._ecs_check_warehouse_company(company)
        today = local_today(company)
        orders = self.env['purchase.order']
        for (vendor, kitchen), group in lines.grouped(lambda l: (l.vendor_id, l.kitchen_id)).items():
            vals = {
                'partner_id': vendor.id, 'company_id': company.id,
                'origin': ('%s · %s' % (self.name, self.order_names or ''))[:250],
                'date_planned': local_to_utc(company, max(min(d for d in group.mapped('need_date')) -
                                                          timedelta(days=1), today), 10.0),
                'order_line': [(0, 0, {
                    'product_id': line.product_id.id, 'product_qty': line.qty,
                    'product_uom_id': line.product_id.uom_id.id, 'price_unit': line.price,
                    'date_planned': local_to_utc(company, max(line.need_date - timedelta(days=1), today), 10.0),
                }) for line in group],
            }
            if kitchen and kitchen.warehouse_id.in_type_id:
                vals['picking_type_id'] = kitchen.warehouse_id.in_type_id.id
            order = self.env['purchase.order'].with_company(company).create(vals)
            for line, pol in zip(group, order.order_line):
                line.purchase_line_id = pol
                line.forecast_line_ids.write({'purchase_line_id': pol.id})
            order.message_post(body=_('Created from purchase request %s.', self.name))
            orders |= order
        self.state = 'rfq'
        self.message_post(body=_('RFQs created: %s', ', '.join(orders.mapped('name'))))
        return self.action_view_purchases()

    def action_cancel(self):
        for pr in self:
            if pr.line_ids.purchase_line_id.order_id.filtered(lambda o: o.state in ('purchase', 'done')):
                raise UserError(_('A purchase order of %s is confirmed; cancel it in Purchase first.', pr.name))
            pr.line_ids.forecast_line_ids.write({'request_line_id': False})
            pr.state = 'cancel'
        return True

    def action_draft(self):
        self.filtered(lambda p: p.state == 'cancel').write({'state': 'draft'})
        return True

    def action_view_purchases(self):
        self.ensure_one()
        orders = self.line_ids.purchase_line_id.order_id
        action = {'type': 'ir.actions.act_window', 'name': _('RFQs'), 'res_model': 'purchase.order',
                  'view_mode': 'list,form', 'domain': [('id', 'in', orders.ids)]}
        if len(orders) == 1:
            action.update(view_mode='form', res_id=orders.id, views=[(False, 'form')])
        return action

    def _ecs_sync_done(self):
        for pr in self.filtered(lambda p: p.state == 'rfq'):
            pols = pr.line_ids.purchase_line_id
            if pols and all(p.order_id.state in ('purchase', 'done') and p.qty_received >= p.product_qty
                            for p in pols) and not pr.line_ids.filtered(lambda l: not l.purchase_line_id):
                pr.state = 'done'


class EcsPurchaseRequestLine(models.Model):
    _name = 'ecs.purchase.request.line'
    _description = 'Purchase Request Line'
    _order = 'need_date, id'

    request_id = fields.Many2one('ecs.purchase.request', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='request_id.company_id', store=True)
    currency_id = fields.Many2one(related='request_id.currency_id')
    state = fields.Selection(related='request_id.state')
    product_id = fields.Many2one('product.product', string='Item', required=True,
                                 domain="[('purchase_ok', '=', True)]")
    categ_id = fields.Many2one(related='product_id.categ_id', store=True, string='Group')
    uom_id = fields.Many2one(related='product_id.uom_id', string='Unit')
    qty = fields.Float(string='Quantity', digits='Product Unit', required=True)
    kitchen_id = fields.Many2one('ecs.kitchen', string='Kitchen Store')
    need_date = fields.Date(string='Needed On')
    order_by = fields.Date(string='Order By')
    vendor_id = fields.Many2one('res.partner', string='Vendor', help='Optional until the RFQ is created.')
    price = fields.Float(string='Est. Price', digits='Product Price')
    amount = fields.Monetary(compute='_compute_amount', store=True, string='Est. Value')
    order_names = fields.Char(string='For Orders')
    forecast_line_ids = fields.One2many('ecs.procurement.forecast.line', 'request_line_id', string='Forecast Lines')
    purchase_line_id = fields.Many2one('purchase.order.line', string='RFQ Line', readonly=True, copy=False)
    purchase_id = fields.Many2one(related='purchase_line_id.order_id', string='RFQ / PO')
    purchase_state = fields.Selection(related='purchase_line_id.order_id.state', string='RFQ Status')
    last_price_note = fields.Char(compute='_compute_last_price', string='Last Bought')

    @api.depends('qty', 'price')
    def _compute_amount(self):
        for line in self:
            line.amount = line.qty * line.price

    def _compute_last_price(self):
        for line in self:
            last = self.env['purchase.order.line'].sudo().search([
                ('product_id', '=', line.product_id.id), ('order_id.state', 'in', ('purchase', 'done'))],
                order='date_approve desc, id desc', limit=1) if line.product_id else False
            line.last_price_note = ('%s @ %s · %s' % (last.partner_id.name, '{:,.2f}'.format(last.price_unit),
                                                      (last.date_approve or last.create_date).strftime('%d %b %Y'))
                                    ) if last else _('never bought')

    @api.onchange('vendor_id', 'product_id')
    def _onchange_vendor_price(self):
        for line in self.filtered('product_id'):
            seller = line.product_id.seller_ids.filtered(lambda s: s.partner_id == line.vendor_id)[:1] \
                if line.vendor_id else line.product_id.seller_ids[:1]
            if seller:
                line.price = seller.price
            elif not line.price:
                line.price = line.product_id.standard_price

    def write(self, vals):
        locked = self.filtered(lambda l: l.purchase_line_id)
        if locked and {'qty', 'vendor_id', 'product_id', 'kitchen_id'} & set(vals):
            raise UserError(_('%s already has an RFQ: change it in the RFQ.',
                              ', '.join(locked.mapped('product_id.display_name'))))
        return super().write(vals)


class PurchaseOrderRequestDone(models.Model):
    _inherit = 'purchase.order'

    def _ecs_requests(self):
        return self.env['ecs.purchase.request.line'].sudo().search(
            [('purchase_line_id', 'in', self.order_line.ids)]).request_id

    def button_confirm(self):
        result = super().button_confirm()
        self._ecs_requests()._ecs_sync_done()
        return result
