from collections import defaultdict
from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .common import ECS_MEALS, ECS_MEAL_ORDER, ecs_meals, ecs_meal_order, ecs_meal_selection

SHEET_STATES = [
    ('draft', 'Draft'),
    ('sent', 'Sent to Client'),
    ('signed', 'Signed by Client'),
    ('approved', 'Finance Approved'),
    ('invoiced', 'Invoiced'),
    ('cancel', 'Cancelled'),
]


def _first_of_month(day):
    return day.replace(day=1)


def _last_of_month(day):
    return (day.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


class EcsBillingSheet(models.Model):
    """The month's signed deliveries, agreed with the client before invoicing."""
    _name = 'ecs.billing.sheet'
    _inherit = ['portal.mixin', 'mail.thread', 'mail.activity.mixin']
    _description = 'Monthly Catering Billing Sheet'
    _order = 'date_from desc, id desc'

    name = fields.Char(default=lambda self: _('New'), readonly=True, copy=False)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    order_id = fields.Many2one(
        'sale.order', string='Order', required=True, index=True,
        domain="[('state', '=', 'sale'), ('company_id', '=', company_id), ('esg_service_type_id.esg_catering_mode', '!=', 'event')]")
    partner_id = fields.Many2one(related='order_id.partner_id', store=True, string='Client')
    currency_id = fields.Many2one(related='order_id.currency_id')
    date_from = fields.Date(required=True, default=lambda self: _first_of_month(fields.Date.context_today(self)))
    date_to = fields.Date(required=True, default=lambda self: _last_of_month(fields.Date.context_today(self)))
    state = fields.Selection(SHEET_STATES, default='draft', required=True, tracking=True, index=True)
    finance_approved_by = fields.Many2one('res.users', readonly=True, copy=False, tracking=True)
    finance_approved_on = fields.Datetime(readonly=True, copy=False)
    line_ids = fields.One2many('ecs.billing.sheet.line', 'sheet_id', string='Lines')
    adjustment_ids = fields.One2many('ecs.delivery.adjustment', 'billing_sheet_id', string='Adjustments')
    amount_untaxed = fields.Monetary(compute='_compute_amount', store=True)
    total_meals = fields.Integer(compute='_compute_amount', store=True)
    open_note_count = fields.Integer(compute='_compute_warnings', string='Unsigned Notes')
    pending_count = fields.Integer(compute='_compute_warnings', string='Pending Adjustments')
    disputed_count = fields.Integer(compute='_compute_warnings', string='Disputed Notes')
    signature = fields.Image(max_width=1024, max_height=1024, copy=False, attachment=True)
    signed_by = fields.Char(copy=False)
    signed_on = fields.Datetime(copy=False, readonly=True)
    signed_copy = fields.Binary(string='Signed Copy', attachment=True, copy=False,
                                help='Scan of the printed billing sheet signed by the client.')
    signed_copy_name = fields.Char(copy=False)
    invoice_id = fields.Many2one('account.move', readonly=True, copy=False)
    portal_link = fields.Char(compute='_compute_portal_link', string='Client Link')

    @api.depends('line_ids.amount', 'line_ids.billable_qty')
    def _compute_amount(self):
        for sheet in self:
            sheet.amount_untaxed = sum(sheet.line_ids.mapped('amount'))
            sheet.total_meals = sum(sheet.line_ids.mapped('billable_qty'))

    def _compute_warnings(self):
        for sheet in self:
            domain = [('order_id', '=', sheet.order_id.id), ('date', '>=', sheet.date_from),
                      ('date', '<=', sheet.date_to)]
            Note = self.env['ecs.delivery.note']
            sheet.open_note_count = Note.search_count(domain + [('state', 'not in', ('signed', 'cancelled'))])
            sheet.disputed_count = Note.search_count(domain + [('client_state', '=', 'disputed')])
            sheet.pending_count = self.env['ecs.delivery.adjustment'].search_count(
                domain + [('state', '=', 'pending')])

    def _compute_access_url(self):
        super()._compute_access_url()
        for sheet in self:
            sheet.access_url = '/my/ecs/sheets/%s' % sheet.id

    def _compute_portal_link(self):
        base = self.env['ir.config_parameter'].sudo().get_param('web.base.url')
        for sheet in self:
            sheet.portal_link = sheet.id and base + sheet.get_portal_url() or False

    @api.constrains('date_from', 'date_to')
    def _check_dates(self):
        for sheet in self:
            if sheet.date_from > sheet.date_to:
                raise UserError(_('The period end must be after its start.'))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('ecs.billing.sheet') or _('New')
        sheets = super().create(vals_list)
        sheets.action_refresh()
        return sheets

    # ------------------------------------------------------------------ figures
    def _ecs_period_data(self):
        """Per day and meal: signed deliveries, approved adjustments, minimum top-up."""
        self.ensure_one()
        domain = [('order_id', '=', self.order_id.id), ('date', '>=', self.date_from), ('date', '<=', self.date_to)]
        notes = self.env['ecs.delivery.note'].search(domain + [('state', '=', 'signed')])
        adjustments = self.env['ecs.delivery.adjustment'].search(domain + [('state', '=', 'approved')])
        mandates = self.env['ecs.mandate'].search(domain + [('state', 'not in', ('cancelled', 'hold'))])
        days = defaultdict(lambda: defaultdict(lambda: {'delivered': 0, 'adjust': 0, 'topup': 0}))
        for note in notes:
            days[note.date][note.meal]['delivered'] += note.delivered_qty
        for adj in adjustments:
            days[adj.date][adj.meal]['adjust'] += adj.qty
        minimum = self.order_id.esg_cat_min_headcount
        if minimum:
            for day, meal in set(mandates.mapped(lambda m: (m.date, m.meal))):
                cell = days[day][meal]
                served = cell['delivered'] + cell['adjust']
                if served < minimum:
                    cell['topup'] = minimum - served
        return days, notes, adjustments, mandates

    def action_refresh(self):
        for sheet in self:
            if sheet.state not in ('draft', 'sent'):
                raise UserError(_('A signed billing sheet cannot be recalculated.'))
            days, notes, adjustments, mandates = sheet._ecs_period_data()
            totals = defaultdict(lambda: {'delivered': 0, 'adjust': 0, 'topup': 0})
            for meals in days.values():
                for meal, cell in meals.items():
                    for key in ('delivered', 'adjust', 'topup'):
                        totals[meal][key] += cell[key]
            sheet.line_ids.unlink()
            vals = []
            for meal in sorted(totals, key=lambda m: ecs_meal_order(self.env).get(m, 99)):
                sale_line = (mandates.filtered(lambda m: m.meal == meal and m.sale_line_id)[:1].sale_line_id
                             or sheet.order_id._ecs_line_for_meal(meal))
                vals.append({
                    'sheet_id': sheet.id,
                    'meal': meal,
                    'sale_line_id': sale_line.id,
                    'delivered_qty': totals[meal]['delivered'],
                    'adjust_qty': totals[meal]['adjust'],
                    'topup_qty': totals[meal]['topup'],
                    'price_unit': sale_line.price_unit,
                })
            # Paid add-ons (juice, buttermilk ...): per head per day, with their meal.
            billable = {meal: t['delivered'] + t['adjust'] + t['topup'] for meal, t in totals.items()}
            for extra in sheet.order_id.esg_cat_extra_ids.filtered(lambda e: e.rate):
                qty = billable.get(extra.meal) if extra.meal else (max(billable.values()) if billable else 0)
                if not qty:
                    continue
                vals.append({
                    'sheet_id': sheet.id,
                    'meal': extra.meal or (max(billable, key=billable.get) if billable else 'lunch'),
                    'extra_id': extra.id,
                    'delivered_qty': qty,
                    'price_unit': extra.rate,
                })
            self.env['ecs.billing.sheet.line'].create(vals)
            sheet.adjustment_ids.write({'billing_sheet_id': False})
            adjustments.write({'billing_sheet_id': sheet.id})
        return True

    def _ecs_daily_rows(self):
        """For the portal and print: one row per day with each meal's billable meals."""
        self.ensure_one()
        days, _notes, _adjustments, _mandates = self._ecs_period_data()
        meals = [code for code, _label in ecs_meals(self.env) if code in {m for d in days.values() for m in d}]
        rows = []
        for day in sorted(days):
            cells = []
            for meal in meals:
                cell = days[day].get(meal, {'delivered': 0, 'adjust': 0, 'topup': 0})
                cells.append(cell['delivered'] + cell['adjust'] + cell['topup'])
            adjust = sum(days[day][m]['adjust'] for m in days[day])
            rows.append({'date': day, 'cells': cells, 'adjust': adjust, 'total': sum(cells)})
        return [dict(ecs_meals(self.env))[m] for m in meals], rows

    def ecs_daily_rows(self):
        """Public alias for report templates, which cannot call private methods."""
        return self._ecs_daily_rows()

    # ------------------------------------------------------------------ workflow
    def action_send(self):
        for sheet in self:
            sheet.action_refresh()
            sheet._portal_ensure_token()
            sheet.state = 'sent'
            sheet.message_post(
                body=Markup(_('Billing sheet %(name)s for %(start)s to %(end)s is ready: %(meals)s meals. '
                              '<a href="%(url)s">Review and sign</a>.')) % {
                    'name': sheet.name, 'start': sheet.date_from, 'end': sheet.date_to,
                    'meals': sheet.total_meals, 'url': sheet.portal_link},
                partner_ids=sheet.order_id.partner_id.ids, subtype_xmlid='mail.mt_comment', message_type='comment')
        return True

    def _ecs_client_sign(self, name, signature):
        self.ensure_one()
        if self.state != 'sent':
            raise UserError(_('This billing sheet is not waiting for a signature.'))
        self.write({'state': 'signed', 'signed_by': name, 'signature': signature,
                    'signed_on': fields.Datetime.now()})
        self.message_post(body=_('Billing sheet signed by %s.', name))

    def action_reset_draft(self):
        self.filtered(lambda s: s.state in ('sent', 'signed', 'cancel')).write(
            {'state': 'draft', 'signature': False, 'signed_by': False, 'signed_on': False})
        return True

    def action_mark_signed_paper(self):
        """The client signed the printed sheet; the scan is the proof."""
        for sheet in self:
            if sheet.state not in ('draft', 'sent'):
                raise UserError(_('%s is already signed.', sheet.name))
            if not sheet.signed_copy or not sheet.signed_by:
                raise UserError(_('Upload the signed copy and enter who signed it.'))
            sheet.action_refresh()
            sheet.write({'state': 'signed', 'signed_on': fields.Datetime.now()})
            sheet.message_post(body=_('Billing sheet signed on paper by %s (scan attached).', sheet.signed_by))
        return True

    def action_finance_approve(self):
        if not (self.env.user.has_group('account.group_account_manager')
                or self.env.user.has_group('esglobal_ecs_delivery.group_ecs_manager')):
            raise UserError(_('Only Finance (accounting managers) can approve billing sheets.'))
        for sheet in self:
            if sheet.state != 'signed':
                raise UserError(_('%s must be signed by the client first.', sheet.name))
            sheet.write({'state': 'approved', 'finance_approved_by': self.env.user.id,
                         'finance_approved_on': fields.Datetime.now()})
            sheet.message_post(body=_('Approved by Finance (%s).', self.env.user.name))
        return True

    def action_finance_reject(self):
        for sheet in self.filtered(lambda s: s.state in ('signed', 'approved')):
            sheet.write({'state': 'draft', 'finance_approved_by': False, 'finance_approved_on': False})
            sheet.message_post(body=_('Returned by Finance for correction (%s).', self.env.user.name))
        return True

    def action_print(self):
        return self.env.ref('esglobal_ecs_delivery.action_report_billing_sheet').report_action(self)

    def action_view_order(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'sale.order', 'res_id': self.order_id.id,
                'views': [(False, 'form')]}

    def action_cancel(self):
        if self.filtered('invoice_id'):
            raise UserError(_('An invoiced billing sheet cannot be cancelled.'))
        self.write({'state': 'cancel'})
        return True

    def action_create_invoice(self):
        for sheet in self:
            if sheet.invoice_id:
                raise UserError(_('%s is already invoiced.', sheet.name))
            if sheet.state not in ('signed', 'approved') and not self.env.context.get('ecs_force_invoice'):
                raise UserError(_('The client has not signed %s yet.', sheet.name))
            if sheet.state == 'signed' and not self.env.context.get('ecs_force_invoice'):
                raise UserError(_('Finance must approve %s before the invoice is created.', sheet.name))
            lines = sheet.line_ids.filtered(lambda l: l.billable_qty > 0)
            unpriced = lines.filtered(lambda l: not l.sale_line_id and not l.extra_id)
            if unpriced:
                raise UserError(_('Link a billed order line (rate) for: %s',
                                  ', '.join(dict(ecs_meals(self.env))[l.meal] for l in unpriced)))
            order = sheet.order_id
            period = '%s – %s' % (sheet.date_from.strftime('%d %b %Y'), sheet.date_to.strftime('%d %b %Y'))
            move = self.env['account.move'].with_company(sheet.company_id).create({
                'move_type': 'out_invoice',
                'company_id': sheet.company_id.id,
                'partner_id': order.partner_invoice_id.id,
                'currency_id': order.currency_id.id,
                'invoice_origin': '%s / %s' % (order.name, sheet.name),
                'ref': sheet.name,
                'invoice_payment_term_id': order.payment_term_id.id,
                'fiscal_position_id': order.fiscal_position_id.id,
                'invoice_user_id': order.user_id.id,
                'invoice_line_ids': [(0, 0, {
                    'product_id': line.sale_line_id.product_id.id or line.extra_id.item_id.product_id.id or False,
                    'name': (_('%(extra)s (add-on), %(period)s', extra=line.extra_id.name, period=period)
                             if line.extra_id else
                             _('%(meal)s meals, %(period)s', meal=dict(ecs_meals(self.env))[line.meal],
                               period=period)),
                    'quantity': line.billable_qty,
                    'price_unit': line.price_unit,
                    'tax_ids': [(6, 0, (line.sale_line_id.tax_ids or
                                        line.extra_id.item_id.product_id.taxes_id.filtered(
                                            lambda t: t.company_id == sheet.company_id)).ids)],
                    'sale_line_ids': [(6, 0, line.sale_line_id.ids)],
                }) for line in lines],
            })
            sheet.write({'invoice_id': move.id, 'state': 'invoiced'})
            sheet.message_post(body=_('Invoice created from the signed billing sheet.'))
        return self.action_view_invoice()

    def action_create_invoice_force(self):
        return self.with_context(ecs_force_invoice=True).action_create_invoice()

    def action_view_invoice(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'account.move', 'view_mode': 'form',
                'res_id': self.invoice_id.id}

    def action_view_notes(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Delivery Notes'), 'res_model': 'ecs.delivery.note',
                'view_mode': 'list,form', 'domain': [('order_id', '=', self.order_id.id),
                                                     ('date', '>=', self.date_from), ('date', '<=', self.date_to)]}


class EcsBillingSheetLine(models.Model):
    _name = 'ecs.billing.sheet.line'
    _description = 'Billing Sheet Line'
    _order = 'sheet_id, id'

    sheet_id = fields.Many2one('ecs.billing.sheet', required=True, ondelete='cascade', index=True)
    currency_id = fields.Many2one(related='sheet_id.currency_id')
    meal = fields.Selection(selection=ecs_meal_selection, required=True)
    extra_id = fields.Many2one('esg.catering.extra', string='Add-on', ondelete='set null')
    sale_line_id = fields.Many2one('sale.order.line', string='Billed On')
    delivered_qty = fields.Integer(string='Signed Deliveries')
    adjust_qty = fields.Integer(string='Approved Adjustments')
    topup_qty = fields.Integer(string='Minimum Top-up',
                               help='Meals billed to reach the contract\'s minimum guaranteed headcount.')
    billable_qty = fields.Integer(compute='_compute_amount', store=True, string='Billable')
    price_unit = fields.Float(string='Rate', digits='Product Price')
    amount = fields.Monetary(compute='_compute_amount', store=True)

    @api.depends('delivered_qty', 'adjust_qty', 'topup_qty', 'price_unit')
    def _compute_amount(self):
        for line in self:
            line.billable_qty = line.delivered_qty + line.adjust_qty + line.topup_qty
            line.amount = line.billable_qty * line.price_unit
