from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

class QuotationManpower(models.Model):
    _name = 'esg.quotation.manpower'
    _description = 'Quotation CRM Manpower Snapshot'
    _order = 'sequence, id'
    _rec_name = 'manpower_category'

    order_id = fields.Many2one('sale.order', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='order_id.company_id', store=True)
    sequence = fields.Integer(default=10)
    manpower_category = fields.Char(string='Position', required=True)
    product_id = fields.Many2one('product.product', string='Product (Trade)', ondelete='set null')
    description = fields.Text()
    product_category_name = fields.Char(string='Product Category')
    quantity = fields.Integer(string='Personnel', default=1, required=True)
    product_uom_id = fields.Many2one('uom.uom', string='Unit of Measure', ondelete='set null')
    hours_per_day = fields.Float(string='Hours / Day')
    minimum_billable_hours = fields.Float(string='Minimum Billed Hours / Day')
    billing_basis = fields.Selection([('hour','Hours'),('day','Days'),('unit','Personnel')], string='Rate Basis')
    qualification = fields.Char()
    experience_years = fields.Float(string='Experience (Years)')
    certifications = fields.Text(string='Documents / Certifications')
    remarks = fields.Char()

    def _check_access(self, operation):
        result = super()._check_access(operation)
        if result or self.env.su or not self:
            return result
        parent_operation = 'read' if operation == 'read' else 'write'
        forbidden = self.sudo().filtered(lambda row: not row.order_id.with_env(self.env).has_access(parent_operation)).with_env(self.env)
        if forbidden:
            return forbidden, lambda: AccessError(_('You cannot access manpower requirements of this quotation.'))
        return None

    def read(self, fields=None, load='_classic_read'):
        self.check_access('read')
        return super().read(fields=fields, load=load)

    @api.model_create_multi
    def create(self, vals_list):
        ids = {vals.get('order_id') or self.env.context.get('default_order_id') for vals in vals_list}
        self.env['sale.order'].browse([record_id for record_id in ids if record_id]).check_access('write')
        self.env['sale.order'].browse([record_id for record_id in ids if record_id])._esg_check_revision_editable()
        return super().create(vals_list)

    def write(self, vals):
        self.order_id._esg_check_revision_editable()
        if vals.get('order_id'):
            self.env['sale.order'].browse(vals['order_id']).check_access('write')
            self.env['sale.order'].browse(vals['order_id'])._esg_check_revision_editable()
        return super().write(vals)

    def unlink(self):
        history_delete = self.env.user.has_group('base.group_system') or (self.env.context.get('esg_revision_history_delete') and self.env.user.has_group('sales_team.group_sale_manager'))
        if not history_delete:
            self.order_id._esg_check_revision_editable()
        return super().unlink()

    @api.constrains('quantity')
    def _check_quantity(self):
        if any(row.quantity <= 0 for row in self):
            raise ValidationError(_('Personnel must be greater than zero.'))
