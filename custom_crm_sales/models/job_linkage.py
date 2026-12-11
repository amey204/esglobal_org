from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError

_JOB_FLOW = object()
ANCHOR_MASTERS = [
    ('vessel', 'Vessel'), ('building', 'Building / Site'),
    ('crane', 'Crane Asset'), ('elevator', 'Elevator'), ('vehicle', 'Vehicle'),
]
ANCHORS = ANCHOR_MASTERS + [('general', 'General')]

def normalized(value):
    return ' '.join((value or '').split()).casefold()

class JobAnchor(models.Model):
    _name = 'esg.job.anchor'
    _description = 'Job Vessel / Building Master'
    _order = 'kind, name, id'
    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company',required=True,default=lambda s:s.env.company,index=True)
    kind = fields.Selection(ANCHOR_MASTERS,required=True)
    reference = fields.Char(string='IMO / Asset Reference')
    location = fields.Char(string='Port / Site Location')
    use_type = fields.Char(string='Building Use Type')
    _unique_reference = models.Constraint('UNIQUE(company_id, kind, reference)', 'Use a unique anchor reference within this company and anchor type.')

    def write(self, values):
        if {'kind','company_id','reference'} & values.keys():
            for anchor in self:
                if any(k in values and values[k] != (anchor[k].id if k=='company_id' else anchor[k]) for k in ('kind','company_id','reference')) and self.env['esg.service.job'].sudo().search_count([('anchor_id','=',anchor.id)],limit=1):
                    raise UserError(_('A used anchor cannot change company, type or identifying reference. Archive it and create a replacement.'))
        return super().write(values)

class ServiceJob(models.Model):
    _name = 'esg.service.job'
    _description = 'Service Order Job Register'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'id desc'
    _check_company_auto = True
    name = fields.Char(string='Job Number',required=True,readonly=True,copy=False,index=True)
    active = fields.Boolean(default=True,readonly=True,tracking=True)
    company_id = fields.Many2one('res.company',required=True,readonly=True,index=True)
    partner_id = fields.Many2one('res.partner',required=True,readonly=True,ondelete='restrict',string='Commercial Customer')
    user_id = fields.Many2one('res.users',readonly=True,string='Job Owner')
    anchor_kind = fields.Selection(ANCHORS,required=True,readonly=True)
    anchor_id = fields.Many2one('esg.job.anchor',readonly=True,ondelete='restrict',check_company=True)
    voyage_reference = fields.Char(readonly=True,string='Voyage / Port Call')
    site_reference = fields.Char(readonly=True,string='Client Site / Location')
    scope = fields.Text(required=True,readonly=True,string='Agreed Job Scope')
    parent_id = fields.Many2one('esg.service.job',readonly=True,ondelete='restrict',index=True,check_company=True,string='Parent Job')
    child_ids = fields.One2many('esg.service.job','parent_id',readonly=True,string='Sub-jobs')
    child_sequence = fields.Integer(readonly=True,copy=False)
    order_ids = fields.One2many('sale.order','esg_job_id',readonly=True,string='Linked Service Orders')
    external_reference = fields.Char(string='Operational ERP Reference',tracking=True,
        help='Record the reference returned by your external operations system. This module does not send external API requests.')
    _unique_number = models.Constraint('UNIQUE(company_id, name)', 'Job number must be unique in this company.')

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get('esg_job_flow') is not _JOB_FLOW:
            raise UserError(_('Create jobs from a confirmed, customer-accepted Service Order.'))
        return super().create(vals_list)

    def write(self, values):
        if self.env.context.get('esg_job_flow') is not _JOB_FLOW and set(values)-{'external_reference','message_follower_ids','message_partner_ids','activity_ids','message_main_attachment_id'}:
            raise UserError(_('Job identity and linkage are managed by the Service Order workflow.'))
        return super().write(values)

    @api.constrains('parent_id')
    def _check_parent(self):
        if self._has_cycle():
            raise ValidationError(_('A job cannot be its own parent.'))

    def action_archive(self):
        if not self.env.user.has_group('sales_team.group_sale_manager'):
            raise AccessError(_('Only Sales Managers may archive a job.'))
        self.check_access('read')
        if self.child_ids.filtered('active'):
            raise UserError(_('Archive active sub-jobs first.'))
        return self.sudo().with_context(esg_job_flow=_JOB_FLOW).write({'active':False})

    def action_unarchive(self):
        if not self.env.user.has_group('sales_team.group_sale_manager'):
            raise AccessError(_('Only Sales Managers may reactivate a job.'))
        self.check_access('read')
        if self.parent_id and not self.parent_id.active:
            raise UserError(_('Reactivate the parent job first.'))
        return self.sudo().with_context(esg_job_flow=_JOB_FLOW).write({'active':True})

class SaleJobLinkage(models.Model):
    _inherit = 'sale.order'
    esg_client_confirmation_ids = fields.Many2many('ir.attachment','esg_order_client_confirmation_rel','order_id','attachment_id',string='Client PO / Signed Confirmation',copy=False,
        help='Upload the customer PO or signed acceptance belonging to this order. Native online signature is also accepted.')
    esg_job_anchor_kind = fields.Selection(ANCHORS,string='Job Anchor',copy=False)
    esg_job_anchor_id = fields.Many2one('esg.job.anchor',string='Vessel / Building',copy=False,check_company=True,
        domain="[('kind','=',esg_job_anchor_kind),('company_id','=',company_id)]")
    esg_job_voyage = fields.Char(string='Voyage / Port Call',copy=False)
    esg_job_site = fields.Char(string='Client Site / Location',copy=False)
    esg_job_scope = fields.Text(string='Job Scope',copy=False)
    esg_job_linkage = fields.Selection([('new','New Job'),('existing','Add to Existing Job'),('subjob','Sub-job under Parent')],string='Job Linkage',copy=False)
    esg_existing_job_id = fields.Many2one('esg.service.job',string='Existing / Parent Job',copy=False,check_company=True,
        domain="[('company_id','=',company_id),('partner_id','=',esg_job_customer_id),('anchor_kind','=',esg_job_anchor_kind)]")
    esg_job_customer_id = fields.Many2one('res.partner',related='partner_id.commercial_partner_id')
    esg_job_id = fields.Many2one('esg.service.job',string='Job Number',readonly=True,copy=False,ondelete='restrict',check_company=True,index=True)
    esg_job_linked_on = fields.Datetime(readonly=True,copy=False,string='Linked On')
    esg_job_linked_by_id = fields.Many2one('res.users',readonly=True,copy=False,string='Linked By')
    esg_job_acceptance = fields.Selection([('missing','Awaiting Customer Acceptance'),('signature','Customer Signed Online'),('document','Client PO / Signed Confirmation Attached')],compute='_compute_job_release',string='Customer Acceptance')
    esg_operations_released = fields.Boolean(compute='_compute_job_release',string='Released to Operations')

    @api.depends('state','signature','signed_by','signed_on','esg_client_confirmation_ids','esg_job_id','esg_job_id.active','esg_revision_superseded','dyn_approval_state','dyn_approval_request_id')
    def _compute_job_release(self):
        for order in self:
            order.esg_job_acceptance = ('signature' if order.signature and order.signed_by and order.signed_on else 'document' if order.esg_client_confirmation_ids else 'missing')
            order.esg_operations_released = bool(order.state=='sale' and order.esg_job_id and order.esg_job_id.active and order.esg_job_acceptance!='missing' and not order.esg_revision_superseded and order._esg_portal_approval_ready())

    def _esg_job_linkage_expected(self):
        """Whether this order's Service Type expects a Job Anchor & Linkage step at all.
        Service Types configured with End Document "Sales Order Only" (e.g. Ship
        Spares) end at the Sales Order and are not nudged toward a Service Job.
        Stevedoring is NOT one of them, whatever this comment used to say: the
        client's process flow makes job linkage mandatory for it and hangs a
        Stevedoring job under the vessel's voyage.
        """
        self.ensure_one()
        service_type = self.esg_service_type_id if 'esg_service_type_id' in self._fields else False
        return not service_type or service_type.esg_end_document_type != 'sales_order'

    @api.onchange('esg_job_anchor_kind')
    def _onchange_job_anchor(self):
        self.esg_job_anchor_id=False
        self.esg_existing_job_id=False
        if not self.esg_job_scope and self.esg_scope:self.esg_job_scope=self.esg_scope
        if self.esg_job_anchor_kind!='vessel':self.esg_job_voyage=False

    @api.constrains('esg_client_confirmation_ids')
    def _check_confirmation_attachments(self):
        for order in self:
            for attachment in order.esg_client_confirmation_ids:
                attachment.check_access('read')
                if attachment.res_model!='sale.order' or attachment.res_id!=order.id or attachment.type!='binary' or not attachment.file_size:
                    raise ValidationError(_('Customer confirmation must be a nonempty file attached to this sale order.'))

    def _esg_check_job_ready(self):
        self.ensure_one()
        self.check_access('write')
        if self.state!='sale' or self.esg_revision_superseded:
            raise UserError(_('Confirm the current Service Order before linking a job.'))
        if not self._esg_portal_approval_ready():
            raise UserError(_('Complete the existing quotation approval before releasing the job.'))
        if self.esg_job_acceptance=='missing':
            raise UserError(_('Obtain the native customer signature or attach the client PO / signed confirmation before linking a job.'))
        self._check_confirmation_attachments()
        # The job gate must use the CONFIRMATION check, not the quotation one.
        # The quotation check deliberately lets a Gate 1 KYC bypass through, so
        # borrowing it here would let a bypassed deal reach a job. Reaching this
        # point already requires state == 'sale', which action_confirm gates on
        # KYC, but the job register is the handover to operations and asserts it
        # for itself rather than inheriting a deliberately lenient check.
        checker=getattr(self,'_esg_kyc_check_confirmation',None)
        if checker:checker()
        if self.opportunity_id:
            self.opportunity_id._esg_assert_prequote_ready()
        if not self.esg_job_anchor_kind or not self.esg_job_linkage:
            raise UserError(_('Select a Job Anchor and Job Linkage.'))
        # A service line fixes its anchor (Agency -> vessel); only 'per_job'
        # lines, or lines with none set, leave the choice to the user.
        line_kind=self.esg_service_line.esg_job_anchor_kind if 'esg_service_line' in self._fields and self.esg_service_line else False
        if line_kind and line_kind!='per_job' and self.esg_job_anchor_kind!=line_kind:
            raise UserError(_('%(line)s jobs are anchored to: %(expected)s. Change the Job Anchor from %(chosen)s.',
                line=self.esg_service_line.display_name,expected=dict(ANCHORS).get(line_kind,line_kind),
                chosen=dict(ANCHORS).get(self.esg_job_anchor_kind,self.esg_job_anchor_kind)))
        if self.esg_job_anchor_kind in dict(ANCHOR_MASTERS):
            anchor=self.esg_job_anchor_id
            if not anchor or not anchor.active or anchor.company_id!=self.company_id or anchor.kind!=self.esg_job_anchor_kind:
                raise UserError(_('Select an active vessel/building master for this company and anchor type.'))
        if self.esg_job_anchor_kind=='vessel' and not (self.esg_job_voyage or '').strip():
            raise UserError(_('Enter the voyage / port call for the vessel job.'))
        if self.esg_job_anchor_kind=='general' and not (self.esg_job_site or '').strip():
            raise UserError(_('Enter the client site / location for the general job.'))
        if self.esg_scope:
            if self.esg_job_scope and normalized(self.esg_job_scope)!=normalized(self.esg_scope):
                raise UserError(_('Job Scope must match the agreed enquiry scope captured on this quotation. For changed scope, use an appropriately approved new quotation/order.'))
            if not self.esg_job_scope:self.esg_job_scope=self.esg_scope
        if not (self.esg_job_scope or '').strip():
            raise UserError(_('Enter the agreed Job Scope.'))

    def _esg_job_identity(self):
        self.ensure_one()
        return (self.company_id.id,self.partner_id.commercial_partner_id.id,self.esg_job_anchor_kind,
            self.esg_job_anchor_id.id if self.esg_job_anchor_kind!='general' else False,
            normalized(self.esg_job_voyage) if self.esg_job_anchor_kind=='vessel' else '',
            normalized(self.esg_job_site) if self.esg_job_anchor_kind=='general' else '')

    def _esg_existing_job_with_same_identity(self):
        """An active job already covering this customer, anchor and voyage/site.

        Nothing stopped a second order choosing "New Job" for a port call that
        already has one, which splits one vessel call across two job numbers.
        The identity tuple is the same one used to validate an existing or
        parent job, so what is refused here is exactly what would have matched
        there -- the operator is told which job to attach to instead.
        """
        self.ensure_one()
        identity=self._esg_job_identity()
        candidates=self.env['esg.service.job'].sudo().search([
            ('active','=',True),('company_id','=',self.company_id.id),
            ('partner_id','=',self.partner_id.commercial_partner_id.id),
            ('anchor_kind','=',self.esg_job_anchor_kind),
            ('parent_id','=',False)])
        for job in candidates:
            actual=(job.company_id.id,job.partner_id.id,job.anchor_kind,
                job.anchor_id.id or False,
                normalized(job.voyage_reference) if job.anchor_kind=='vessel' else '',
                normalized(job.site_reference) if job.anchor_kind=='general' else '')
            if actual==identity:
                return job
        return self.env['esg.service.job'].browse()

    def action_esg_link_job(self):
        self.ensure_one()
        if not self.env.user.has_group('sales_team.group_sale_salesman'):
            raise AccessError(_('Only internal Sales users may link service jobs.'))
        self.check_access('write')
        self.env.cr.execute('SELECT id FROM sale_order WHERE id=%s FOR UPDATE',[self.id])
        self.invalidate_recordset()
        self._esg_check_job_ready()
        if self.esg_job_id:return self.action_esg_open_job()
        parent=self.esg_existing_job_id
        if self.esg_job_linkage in ('existing','subjob'):
            if not parent:raise UserError(_('Select the existing or parent job.'))
            parent.check_access('read')
            self.env.cr.execute('SELECT id FROM esg_service_job WHERE id=%s FOR UPDATE',[parent.id])
            parent.invalidate_recordset()
            actual=(parent.company_id.id,parent.partner_id.id,parent.anchor_kind,parent.anchor_id.id or False,
                normalized(parent.voyage_reference) if parent.anchor_kind=='vessel' else '',
                normalized(parent.site_reference) if parent.anchor_kind=='general' else '')
            if not parent.active or actual!=self._esg_job_identity():
                raise UserError(_('The job must be active and match the same company, commercial customer, anchor and voyage/site.'))
            if self.esg_job_linkage=='existing' and normalized(parent.scope)!=normalized(self.esg_job_scope):
                raise UserError(_('Adding to an existing job requires the same agreed scope. Use a sub-job for new scope.'))
        if self.esg_job_linkage=='new':
            twin=self._esg_existing_job_with_same_identity()
            if twin:
                raise UserError(_(
                    'Job %(job)s already covers this customer, %(anchor)s and '
                    '%(call)s. Creating a second job would split one port call '
                    'across two job numbers, and operations would see them as '
                    'unrelated work.\n'
                    'Choose "Add to Existing Job" for the same agreed scope, or '
                    '"Sub-job under Parent" for scope this job does not cover, '
                    'and select %(job)s.',
                    job=twin.name,
                    anchor=self.esg_job_anchor_id.display_name or dict(ANCHORS)[self.esg_job_anchor_kind],
                    call=self.esg_job_voyage or self.esg_job_site or _('this location')))
        if self.esg_job_linkage=='existing':job=parent
        else:
            if self.esg_job_linkage=='subjob':
                number=parent.child_sequence+1
                parent.sudo().with_context(esg_job_flow=_JOB_FLOW).write({'child_sequence':number})
                name='%s-%02d'%(parent.name,number)
            else:
                name=self.env['ir.sequence'].with_company(self.company_id).next_by_code('esg.service.job')
                if not name:raise UserError(_('Configure the Service Job number sequence.'))
                name=self.company_id._esg_prefix_document_number(name)
            job=self.env['esg.service.job'].sudo().with_context(esg_job_flow=_JOB_FLOW).create({
                'name':name,'company_id':self.company_id.id,'partner_id':self.partner_id.commercial_partner_id.id,
                'user_id':self.user_id.id or self.env.uid,'anchor_kind':self.esg_job_anchor_kind,
                'anchor_id':self.esg_job_anchor_id.id if self.esg_job_anchor_kind!='general' else False,
                'voyage_reference':self.esg_job_voyage if self.esg_job_anchor_kind=='vessel' else False,
                'site_reference':self.esg_job_site if self.esg_job_anchor_kind=='general' else False,
                'scope':self.esg_job_scope,'parent_id':parent.id if self.esg_job_linkage=='subjob' else False})
        self.with_context(esg_job_flow=_JOB_FLOW).write({'esg_job_id':job.id,'esg_job_linked_on':fields.Datetime.now(),'esg_job_linked_by_id':self.env.uid})
        self.message_post(body=_('Service Order linked to job %(job)s (%(linkage)s). Ready for operational handoff; no external API request has been sent.',job=job.name,linkage=dict(self._fields['esg_job_linkage'].selection)[self.esg_job_linkage]),subtype_xmlid='mail.mt_note',notify_skip_followers=True)
        job.sudo().message_post(body=_('Service Order %(order)s linked by %(user)s.',order=self.name,user=self.env.user.name),subtype_xmlid='mail.mt_note',notify_skip_followers=True)
        tasks=self.activity_ids.filtered(lambda a:a.activity_type_id==self.env.ref('custom_crm_sales.activity_job_linkage'))
        tasks.with_context(mail_activity_quick_update=True).action_feedback(feedback=_('Job linked: %s',job.name))
        return self.action_esg_open_job()

    def action_esg_open_job(self):
        self.ensure_one()
        self.check_access('read')
        if not self.esg_job_id:raise UserError(_('No job is linked yet.'))
        self.esg_job_id.check_access('read')
        return {'type':'ir.actions.act_window','name':_('Service Job'),'res_model':'esg.service.job','res_id':self.esg_job_id.id,'view_mode':'form'}

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get('esg_job_flow') is not _JOB_FLOW and (any({'esg_job_id','esg_job_linked_on','esg_job_linked_by_id'} & set(v) for v in vals_list) or any(self.env.context.get('default_'+f) for f in ('esg_job_id','esg_job_linked_on','esg_job_linked_by_id'))):
            raise UserError(_('Job links can only be assigned by the Service Order workflow.'))
        return super().create(vals_list)

    def write(self, values):
        protected={'esg_job_id','esg_job_linked_on','esg_job_linked_by_id'}
        if protected & values.keys() and self.env.context.get('esg_job_flow') is not _JOB_FLOW:
            raise UserError(_('Job links can only be assigned by the Service Order workflow.'))
        identity={'partner_id','company_id','opportunity_id','esg_scope','esg_job_anchor_kind','esg_job_anchor_id','esg_job_voyage','esg_job_site','esg_job_scope','esg_job_linkage','esg_existing_job_id','signature','signed_by','signed_on','esg_client_confirmation_ids'}
        if identity & values.keys() and self.filtered('esg_job_id') and self.env.context.get('esg_job_flow') is not _JOB_FLOW:
            raise UserError(_('Job-linked customer, acceptance and anchor details are retained for audit. Cancel the order and create a new order for changed scope.'))
        return super().write(values)

    def action_confirm(self):
        result=super().action_confirm()
        activity_type=self.env.ref('custom_crm_sales.activity_job_linkage')
        for order in self.filtered(lambda o:o.state=='sale' and not o.esg_job_id and o._esg_job_linkage_expected()):
            user=order.user_id
            if user and user.active and not user.share and order.company_id in user.company_ids and not order.activity_ids.filtered(lambda a:a.activity_type_id==activity_type):
                order.sudo().with_context(mail_activity_quick_update=True).activity_schedule(activity_type_id=activity_type.id,user_id=user.id,date_deadline=fields.Date.context_today(order),summary=_('Choose job anchor and linkage'),note=_('Obtain customer acceptance, then link the confirmed Service Order to a new, existing or sub-job before releasing to operations.'))
                message=order.sudo().message_post(body=_('Service Order confirmed. %(user)s must complete the Job Anchor & Linkage step before operational release.',user=user.name),subtype_xmlid='mail.mt_note',notify_skip_followers=True)
                order.sudo()._notify_thread_by_inbox(message,[{'id':user.partner_id.id,'uid':user.id,'notif':'inbox'}])
        return result

    def _action_cancel(self):
        result=super()._action_cancel()
        kind=self.env.ref('custom_crm_sales.activity_job_linkage')
        self.activity_ids.filtered(lambda a:a.activity_type_id==kind).action_archive()
        for order in self.filtered('esg_job_id'):
            order.message_post(body=_('Service Order cancelled. Job %(job)s is retained for audit; this order is no longer released to operations.',job=order.esg_job_id.name),subtype_xmlid='mail.mt_note',notify_skip_followers=True)
        return result

    def unlink(self):
        if self.filtered('esg_job_id'):
            raise UserError(_('Job-linked Service Orders must be retained for audit. Cancel the order instead of deleting it.'))
        return super().unlink()

    def action_draft(self):
        if self.filtered('esg_job_id'):
            raise UserError(_('A job-linked Service Order cannot be reset to a different quotation. Keep its audit link and create a new order.'))
        return super().action_draft()

class LeadJobs(models.Model):
    _inherit = 'crm.lead'
    esg_job_ids = fields.Many2many('esg.service.job',compute='_compute_job_ids',string='Service Jobs')
    esg_job_count = fields.Integer(compute='_compute_job_ids')

    @api.depends('order_ids.esg_job_id')
    def _compute_job_ids(self):
        for lead in self:
            jobs=lead.order_ids.filtered(lambda o:o.state=='sale').esg_job_id
            lead.esg_job_ids=jobs
            lead.esg_job_count=len(jobs)

    def action_esg_open_jobs(self):
        self.ensure_one();self.check_access('read')
        return {'type':'ir.actions.act_window','name':_('Service Jobs'),'res_model':'esg.service.job','view_mode':'list,form','domain':[('id','in',self.esg_job_ids.ids)]}


class JobConfirmationAttachment(models.Model):
    _inherit = 'ir.attachment'

    def _esg_check_job_evidence_retained(self):
        if self and self.env['sale.order'].sudo().search_count([('esg_job_id','!=',False),('esg_client_confirmation_ids','in',self.ids)],limit=1):
            raise UserError(_('This file is customer acceptance evidence for a job-linked Service Order and must be retained.'))

    def unlink(self):
        self._esg_check_job_evidence_retained()
        return super().unlink()

    def write(self, values):
        if {'res_model','res_id','type','url','datas','raw','db_datas','store_fname'} & values.keys():
            self._esg_check_job_evidence_retained()
        return super().write(values)
