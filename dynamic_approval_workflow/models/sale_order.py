from markupsafe import Markup



from odoo import api, fields, models, _

from odoo.exceptions import UserError, ValidationError





class SaleOrder(models.Model):

    _inherit = ['sale.order', 'dynamic.approval.mixin']

    _name = 'sale.order'



    is_dyn_approval_required = fields.Boolean(

        string='Approval Required',

        compute='_compute_is_dyn_approval_required',

    )



    @api.model_create_multi

    def create(self, vals_list):

        opportunity_ids = {

            vals.get('opportunity_id', self.env.context.get('default_opportunity_id'))

            for vals in vals_list

        }

        self.env['crm.lead'].browse([record_id for record_id in opportunity_ids if record_id])._check_dyn_quotation_allowed()

        return super().create(vals_list)



    def write(self, vals):

        if vals.get('opportunity_id'):

            self.env['crm.lead'].browse(vals['opportunity_id'])._check_dyn_quotation_allowed()

        return super().write(vals)



    def action_submit_for_dyn_approval(self):

        self._esg_ensure_analytic_accounts()


        validation_fields = [

            (('po_received', 'loi_received'), _("LOI or PO")),

            ('delivery_terms_id', _("Delivery Terms")),

            ('dispatch_conditions_id', _("Dispatch Conditions")),

            ('warranty', _("Warranty")),

            ('transport_id', _("Transport")),

            ('insurance_id', _("Insurance")),

            ('price_basis_id', _("Price Basis")),

            ('ld_clause_id', _("LD Clause")),

            ('dispatch_mode_id', _("Mode of Dispatch")),

            ('packaging_forwarding_id', _("Packaging and Forwarding")),

            ('part_shipment_id', _("Part Shipment Allowed")),

            ('inspection_id', _("Inspection/FAT")),

        ]

        for rec in self:

            if self._name == 'sale.order':

                missing = []

                for field_names, label in validation_fields:

                    if isinstance(field_names, tuple):

                        existing = [

                            field_name

                            for field_name in field_names

                            if field_name in rec._fields

                        ]

                        if existing and not any(

                            rec[field_name] for field_name in existing

                        ):

                            missing.append(label)

                    elif field_names in rec._fields and not rec[field_names]:

                        missing.append(label)



                if missing:

                    raise ValidationError(

                        _("Please fill in the following required fields before confirming:\n\n• %s")

                        % "\n• ".join(missing)

                    )



        return super().action_submit_for_dyn_approval()



    @api.depends('company_id')

    def _compute_is_dyn_approval_required(self):

        for rec in self:

            config = rec._get_dyn_approval_config()

            rec.is_dyn_approval_required = bool(config and config.has_approval and config.line_ids)



    def _get_dyn_approval_config(self, config_type_filter=None):
        """The active approval config for this order.

        Scoped to the ORDER's own company, not ``self.env.company``: ES Global
        users are allowed into every group company at once, so the active
        company in session is routinely not the company the order belongs to,
        and the previous lookup silently applied another company's approval
        rules (or none at all).

        This method is called from computes, so it must stay side-effect free.
        Analytic account creation moved to ``_esg_ensure_analytic_accounts``,
        which runs on submit for approval.
        """
        self.ensure_one()
        company = self.company_id or self.env.company
        domain = [
            ('model_name', '=', self._name),
            ('active', '=', True),
            ('company_id', '=', company.id),
        ]
        if config_type_filter:
            domain.append(('config_type', 'in', config_type_filter))
        configs = self.env['dynamic.approval.config'].search(
            domain, order='record_domain desc, id')
        for config in configs:
            if config._matches_record(self):
                return config
        return self.env['dynamic.approval.config']

    def _esg_ensure_analytic_accounts(self):
        """Give each order its own analytic account and apply it to any line
        that has no distribution yet.

        Idempotent, and never called from a compute: the former version ran
        inside ``_get_dyn_approval_config`` and therefore created a brand-new
        ``account.analytic.account`` every time a quotation form was read.
        """
        Analytic = self.env['account.analytic.account'].sudo()
        plan = self.env['account.analytic.plan'].sudo().search([], limit=1)
        if not plan:
            return
        for order in self:
            lines = order.order_line.filtered(
                lambda line: not line.display_type and not line.analytic_distribution)
            if not lines:
                continue
            analytic = Analytic.search([
                ('name', '=', order.name),
                ('plan_id', '=', plan.id),
                ('company_id', 'in', (False, order.company_id.id)),
            ], limit=1)
            if not analytic:
                analytic = Analytic.create({
                    'name': order.name,
                    'plan_id': plan.id,
                    'company_id': order.company_id.id,
                })
            for line in lines:
                line.analytic_distribution = {str(analytic.id): 100}

    def _check_dyn_approval_done(self, action_label):

        """Raise UserError if approval is required but not yet granted."""

        for order in self:

            if (

                order.is_dyn_approval_required

                and order.dyn_approval_state != 'approved'

            ):

                raise UserError(_(

                    'Sale Order "%(order)s" requires approval before '

                    '%(action)s.\n\nCurrent approval status: %(status)s.\n'

                    'Please submit for approval first.',

                    order=order.name,

                    action=action_label,

                    status=dict(

                        order._fields['dyn_approval_state'].selection

                    ).get(order.dyn_approval_state,

                          order.dyn_approval_state),

                ))



    def action_quotation_send(self):
        self._check_dyn_approval_done(_('sending the quotation'))
        return super().action_quotation_send()

    def action_confirm(self):

        self._check_dyn_approval_done(_('confirmation'))

        self = self.with_context(skip_dyn_approval_check=True)

        return super().action_confirm()



    # ------------------------------------------------------------------

    # Block invoice & delivery creation until approved

    # ------------------------------------------------------------------



    def _create_invoices(self, grouped=False, final=False, date=None):

        """Block invoice creation if approval is not complete."""

        self._check_dyn_approval_done(_('creating invoices'))

        self = self.with_context(skip_dyn_approval_check=True)

        return super()._create_invoices(

            grouped=grouped, final=final, date=date,

        )



    # ------------------------------------------------------------------

    # Lock / Unlock — reset & re-require approval

    # ------------------------------------------------------------------



    def action_unlock(self):

        """Unlock the SO for editing. Resets the approval so that a

        fresh approval cycle is needed before re-confirmation."""

        self = self.with_context(skip_dyn_approval_check=True)

        res = super().action_unlock()

        for order in self:

            if not order.is_dyn_approval_required:

                continue

            # Cancel any pending request

            if (

                order.dyn_approval_request_id

                and order.dyn_approval_request_id.state == 'pending'

            ):

                order.dyn_approval_request_id.action_cancel()

            # Reset approval to draft

            order.with_context(skip_dyn_approval_check=True, tracking_disable=True).write({

                'dyn_approval_state': 'draft',

            })

            order._safe_message_post(

                body=_(

                    'Sale order unlocked — approval has been reset. '

                    'A fresh approval will be required before '

                    're-confirmation.'

                ),

                message_type='notification',

                subtype_xmlid='mail.mt_note',

            )

        return res



    def action_lock(self):

        """Lock the SO. Only allowed when the approval process is

        complete — blocks locking if approval is pending or rejected."""

        for order in self:

            if (

                order.is_dyn_approval_required

                and order.dyn_approval_state != 'approved'

            ):

                raise UserError(_(

                    'Sale Order "%(order)s" cannot be locked until '

                    'the approval process is complete.\n\n'

                    'Current approval status: %(status)s.',

                    order=order.name,

                    status=dict(

                        order._fields['dyn_approval_state'].selection

                    ).get(order.dyn_approval_state,

                          order.dyn_approval_state),

                ))

        self = self.with_context(skip_dyn_approval_check=True)

        return super().action_lock()



    def _on_approval_approved(self, request):

        super()._on_approval_approved(request)

        self._safe_message_post(request=request, 

            body=Markup(

                'This sale order has been <strong>fully approved'

                '</strong> and is ready to be confirmed.'

            ),

            message_type='notification',

            subtype_xmlid='mail.mt_comment',

        )



    def _on_approval_rejected(self, request):

        super()._on_approval_rejected(request)

        self._safe_message_post(request=request, 

            body=Markup(

                'The approval for this sale order has been '

                '<strong>rejected</strong>.'

            ),

            message_type='notification',

            subtype_xmlid='mail.mt_comment',

        )





class SaleOrderLine(models.Model):

    _inherit = 'sale.order.line'



    def _action_launch_stock_rule(self, previous_product_uom_qty=False):

        """Block delivery/procurement creation until the order is approved."""

        self.mapped('order_id')._check_dyn_approval_done(

            _('creating deliveries')

        )

        return super(

            SaleOrderLine,

            self.with_context(skip_dyn_approval_check=True),

        )._action_launch_stock_rule(

            previous_product_uom_qty=previous_product_uom_qty

        )

