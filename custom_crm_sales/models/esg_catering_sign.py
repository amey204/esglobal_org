"""Send a catering step's sign-off sheet through Odoo Sign.

The sheet printed from the requirement sheet can go to the client contact
for a digital signature instead of paper. The PDF gets a final signature page
with fixed boxes, so the signature, name and date fields of Odoo Sign land in
the same place every time; the salesperson countersigns. When the request is
fully signed, the signed PDF is filed on that step's documents and the step
is completed if everything else it needs is recorded.
"""

import base64
import io

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .enquiry_prequote import _FLOW

STEP_TITLES = {
    ('requirements', 'event'): 'Event Brief',
    ('requirements', 'industrial'): 'Site Visit and Requirement Sheet',
    ('proposal', 'event'): 'Venue Check and Menu Proposal',
    ('sampling', 'event'): 'Tasting Session Sign-off',
    ('sampling', 'industrial'): 'Food Sampling Sign-off',
}

# Signature page boxes, as fractions of the page (Odoo Sign coordinates).
# Client on the left, caterer on the right; matches report_esg_cat_step.
BOXES = {
    'client': 0.047,
    'caterer': 0.560,
}
ROWS = [  # (item type xmlid, posY, width, height) -- measured on the rendered page
    ('sign.sign_item_type_name', 0.283, 0.395, 0.019),
    ('sign.sign_item_type_signature', 0.327, 0.395, 0.067),
    ('sign.sign_item_type_date', 0.420, 0.233, 0.018),
]

class SignTemplateCatering(models.Model):
    _inherit = 'sign.template'

    esg_cat_lead_id = fields.Many2one('crm.lead', string='Catering Opportunity', index=True, copy=False)
    esg_cat_step = fields.Char(copy=False)


class SignRequestCatering(models.Model):
    _inherit = 'sign.request'

    esg_cat_filed = fields.Boolean(copy=False)

    def write(self, vals):
        res = super().write(vals)
        if 'state' in vals or 'completed_document_attachment_ids' in vals:
            self._esg_cat_file_signed_sheet()
        return res

    def _esg_cat_file_signed_sheet(self):
        for request in self.sudo().filtered(lambda r: r.state == 'signed' and not r.esg_cat_filed
                                            and r.template_id.esg_cat_lead_id
                                            and r.completed_document_attachment_ids):
            lead = request.template_id.esg_cat_lead_id
            step = request.template_id.esg_cat_step
            check = lead.esg_prequote_check_ids.filtered(
                lambda c: c.active and c.stage_event == step).sorted('id')[:1]
            request.esg_cat_filed = True
            if not check:
                continue
            copies = self.env['ir.attachment'].sudo()
            for attachment in request.completed_document_attachment_ids:
                copies |= attachment.copy({'res_model': 'crm.lead', 'res_id': lead.id})
            check.with_context(esg_prequote_flow=_FLOW).write(
                {'attachment_ids': [fields.Command.link(a.id) for a in copies]})
            lead.message_post(
                body=_('The client signed "%s" digitally; the signed sheet is filed on the step.',
                       request.template_id.name),
                attachment_ids=copies.ids, subtype_xmlid='mail.mt_note')
            if check.state == 'pending' and lead.esg_cat_next_event == step:
                try:
                    with self.env.cr.savepoint():
                        check.action_complete()
                except UserError as error:
                    lead.message_post(body=_('Signed sheet filed; the step is not complete yet: %s',
                                             error.args[0]), subtype_xmlid='mail.mt_note')


class LeadCateringSign(models.Model):
    _inherit = 'crm.lead'

    # Where each step's e-signature stands, shown beside the step.
    esg_cat_esign_requirements = fields.Char(compute='_compute_esg_cat_esign_status')
    esg_cat_esign_proposal = fields.Char(compute='_compute_esg_cat_esign_status')
    esg_cat_esign_sampling = fields.Char(compute='_compute_esg_cat_esign_status')

    def _compute_esg_cat_esign_status(self):
        Request = self.env['sign.request'].sudo()
        for lead in self:
            for step in ('requirements', 'proposal', 'sampling'):
                request = Request.search([
                    ('template_id.esg_cat_lead_id', '=', lead.id),
                    ('template_id.esg_cat_step', '=', step)], order='id desc', limit=1) if lead.id else Request
                lead['esg_cat_esign_' + step] = lead._esg_cat_esign_label(request)

    @api.model
    def _esg_cat_esign_label(self, request):
        if not request:
            return False
        if request.state == 'signed':
            when = request.write_date and fields.Date.to_string(request.write_date.date())
            return _('Signed digitally%s', (' on %s' % when) if when else '')
        if request.state == 'sent':
            items = request.request_item_ids
            done = items.filtered(lambda item: item.state == 'completed')
            if not done:
                return _('Email sent · pending signature')
            waiting = (items - done).mapped('partner_id.name')
            return _('Signed by %(done)s · pending %(waiting)s',
                     done=', '.join(done.mapped('partner_id.name')), waiting=', '.join(waiting))
        return {
            'pending_dyn_approval': _('Awaiting internal approval'),
            'shared': _('Shared · pending signature'),
            'canceled': _('Signature request cancelled'),
            'expired': _('Signature request expired'),
        }.get(request.state, request.state)

    def action_esg_cat_esign_step(self):
        self.ensure_one()
        # The opportunity form passes default_type='opportunity' and the like;
        # they must not leak into the attachment, template and wizard records.
        self = self.with_context({key: value for key, value in self.env.context.items()
                                  if not key.startswith('default_')})
        step = self.env.context.get('esg_step') or self.esg_cat_next_event
        if not step:
            raise UserError(_('Every step is already complete.'))
        client = self.partner_id
        if not client:
            raise UserError(_('Set the customer contact first: the sheet is sent to them for signature.'))
        if not client.email:
            raise UserError(_('%s has no email address; the signature request is sent by email.', client.display_name))
        title = STEP_TITLES.get((step, self.esg_cat_mode or 'industrial'), _('Sign-off Sheet'))
        report = self.env.ref('custom_crm_sales.action_report_esg_cat_step')
        pdf, _type = self.env['ir.actions.report'].sudo().with_context(
            esg_cat_step=step, esg_cat_esign=True)._render_qweb_pdf(report, self.ids)
        pages = self._esg_pdf_page_count(pdf)
        attachment = self.env['ir.attachment'].create({
            'name': '%s - %s.pdf' % (title, self.name),
            'type': 'binary',
            'datas': base64.b64encode(pdf),
            'mimetype': 'application/pdf',
        })
        # The step's message, from its email template, fills both the Sign
        # template (its Communication tab) and the send dialog.
        subject, body = _('Please sign: %s - %s', title, self.name), False
        mail = self.env.ref('custom_crm_sales.mail_template_esg_cat_esign_%s' % step, raise_if_not_found=False)
        if mail:
            subject = mail._render_field('subject', self.ids)[self.id] or subject
            body = mail._render_field('body_html', self.ids)[self.id]
        template = self.env['sign.template'].create({
            'name': '%s - %s' % (title, self.name),
            'message': body,
            'model_id': self.env['ir.model']._get_id('crm.lead'),
            'esg_cat_lead_id': self.id,
            'esg_cat_step': step,
            'document_ids': [fields.Command.create({'attachment_id': attachment.id})],
        })
        document = template.document_ids[:1]
        roles = {
            'client': self.env.ref('custom_crm_sales.esg_sign_role_client'),
            'caterer': self.env.ref('custom_crm_sales.esg_sign_role_caterer'),
        }
        items = []
        for side, pos_x in BOXES.items():
            for type_xmlid, pos_y, width, height in ROWS:
                items.append({
                    'document_id': document.id,
                    'template_id': template.id,
                    'type_id': self.env.ref(type_xmlid).id,
                    'responsible_id': roles[side].id,
                    'page': pages,
                    'posX': pos_x, 'posY': pos_y, 'width': width, 'height': height,
                    'required': True,
                    'alignment': 'left',
                })
        self.env['sign.item'].create(items)
        wizard = self.env['sign.send.request'].with_context(
            active_id=template.id, sign_directly_without_mail=False).create({
                'template_id': template.id,
                'reference_doc': 'crm.lead,%s' % self.id,
                'subject': subject,
                'body': body,
                'filename': template.name,
            })
        for signer in wizard.signer_ids:
            if signer.role_id == roles['client']:
                signer.partner_id = client
            elif signer.role_id == roles['caterer']:
                signer.partner_id = (self.user_id or self.env.user).partner_id
        return {
            'type': 'ir.actions.act_window',
            'name': _('Send for signature: %s', title),
            'res_model': 'sign.send.request',
            'res_id': wizard.id,
            'view_mode': 'form',
            'target': 'new',
        }

    @api.model
    def _esg_pdf_page_count(self, pdf):
        try:
            from odoo.tools.pdf import PdfFileReader
            return PdfFileReader(io.BytesIO(pdf), strict=False).getNumPages()
        except Exception:  # noqa: BLE001 - fall back to counting page objects
            return max(pdf.count(b'/Type /Page') - pdf.count(b'/Type /Pages'), 1)
