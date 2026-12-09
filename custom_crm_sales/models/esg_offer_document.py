# -*- coding: utf-8 -*-
"""Quotation and sales order documents in each business's own format.

The client issues its proposals on letterhead: a header grid (To / From /
Company / Cc / Site / Pages / Requirements / Region), numbered terms, bank
details, credentials, a contact table and a client acceptance block. The same
document is shown on the customer's quotation link and printed as the PDF, and
the acceptance can be signed digitally through Odoo Sign.
"""
import base64
import io

from odoo import _, api, fields, models
from odoo.exceptions import UserError

# Acceptance page boxes as fractions of the page (Odoo Sign coordinates),
# matching the fixed acceptance table at the top of the document's last page.
ACCEPT_ITEMS = [  # (item type xmlid, posX, posY, width, height)
    ('sign.sign_item_type_name', 0.215, 0.222, 0.270, 0.022),
    ('sign.sign_item_type_text', 0.668, 0.222, 0.270, 0.022),
    ('sign.sign_item_type_signature', 0.215, 0.258, 0.160, 0.060),
    ('sign.sign_item_type_date', 0.385, 0.285, 0.110, 0.022),
]


class ResCompanyOfferDocument(models.Model):
    _inherit = 'res.company'

    esg_offer_tagline = fields.Char(
        string='Letterhead Tagline', help='Printed at the top right, e.g. "Manpower • Staffing • Payroll Management".')
    esg_offer_footer_address = fields.Text(
        string='Letterhead Footer Address', help='Office addresses and contact line printed in the footer.')
    esg_offer_footer_band = fields.Char(
        string='Letterhead Footer Band',
        help='Branches printed in the coloured footer band, separated by |, e.g. "Ras Al Khaimah | Dubai | Abu Dhabi".')
    esg_offer_brand_color = fields.Char(string='Letterhead Colour', default='#c8102e')
    esg_offer_choose_text = fields.Text(
        string='Partner Statement', help='The paragraph after the services list ("By choosing ... as your working partner ...").')
    esg_offer_ifm_text = fields.Text(
        string='IFM Statement', help='Paragraph printed on facility management proposals after the services list.')
    esg_offer_system_note = fields.Char(
        string='System-generated Note',
        default="This is a system generated quotation and doesn't require an authorized signature.")
    esg_ot_normal_percent = fields.Float(
        string='Normal OT (%)', default=125.0,
        help='Overtime on a normal working day as a percentage of the hourly rate (UAE labour law: 125%).')
    esg_ot_holiday_percent = fields.Float(
        string='Night / Holiday OT (%)', default=150.0,
        help='Overtime at night, on the weekly off or a public holiday (UAE labour law: 150%).')
    esg_escalation_percent = fields.Float(
        string='Yearly Escalation (%)', default=0.0,
        help='Default rate increase on each renewal or contract year, printed on proposals.')


class SaleOrderOfferDocument(models.Model):
    _inherit = 'sale.order'

    esg_doc_title = fields.Char(compute='_compute_esg_doc_title')
    esg_invoice_contact_id = fields.Many2one(
        'res.partner', string='Invoice Dispatch Contact',
        domain="[('parent_id', '=', partner_id)]")
    esg_payment_contact_id = fields.Many2one(
        'res.partner', string='Payment Follow-up Contact',
        domain="[('parent_id', '=', partner_id)]")
    esg_escalation_percent = fields.Float(
        string='Yearly Escalation (%)',
        compute='_compute_esg_escalation_percent', store=True, readonly=False,
        help='Rate increase applied on each renewal / contract year. Printed in the terms.')
    esg_ot_normal_percent = fields.Float(
        string='Normal OT (%)', compute='_compute_esg_ot_percents', store=True, readonly=False)
    esg_ot_holiday_percent = fields.Float(
        string='Night / Holiday OT (%)', compute='_compute_esg_ot_percents', store=True, readonly=False)
    esg_esign_request_id = fields.Many2one('sign.request', string='E-signature Request', copy=False, readonly=True)
    esg_esign_state = fields.Char(string='E-signature', compute='_compute_esg_esign_state')
    esg_esign_signed_on = fields.Datetime(string='Signed Digitally On', copy=False, readonly=True)

    @api.depends('company_id')
    def _compute_esg_escalation_percent(self):
        for order in self:
            if not order.esg_escalation_percent:
                order.esg_escalation_percent = order.company_id.esg_escalation_percent

    @api.depends('company_id')
    def _compute_esg_ot_percents(self):
        for order in self:
            if not order.esg_ot_normal_percent:
                order.esg_ot_normal_percent = order.company_id.esg_ot_normal_percent or 125.0
            if not order.esg_ot_holiday_percent:
                order.esg_ot_holiday_percent = order.company_id.esg_ot_holiday_percent or 150.0

    @api.depends('state', 'esg_offer_template', 'esg_service_type_id')
    def _compute_esg_doc_title(self):
        for order in self:
            if order.state == 'sale':
                end = order.esg_service_type_id.esg_end_document_type \
                    if 'esg_end_document_type' in order.esg_service_type_id._fields else False
                order.esg_doc_title = _('SERVICE ORDER') if end == 'service_order' else _('SALES ORDER')
            elif order.esg_offer_template == 'air_import':
                order.esg_doc_title = _('Quotation')
            else:
                order.esg_doc_title = _('COMMERCIAL PROPOSAL')

    def _compute_esg_esign_state(self):
        Lead = self.env['crm.lead']
        for order in self:
            request = order.esg_esign_request_id.sudo()
            order.esg_esign_state = Lead._esg_cat_esign_label(request) if request else False

    # ------------------------------------------------------------------
    # Helpers used by the document templates
    # ------------------------------------------------------------------
    def _esg_doc_services(self):
        """The company's services as (group, [items]) for the ✓ / • layout.

        Lines starting with '-', '•' or '*' are items under the latest group;
        any other line opens a new group.
        """
        self.ensure_one()
        groups = []
        for raw in (self.company_id.esg_offer_services or '').splitlines():
            line = raw.strip()
            if not line:
                continue
            if line[0] in '-•*':
                if not groups:
                    groups.append(['', []])
                groups[-1][1].append(line.lstrip('-•* ').strip())
            else:
                groups.append([line, []])
        # A manpower proposal lists the HR services only; the facility
        # management proposal lists both families, as the client's own do.
        if self.esg_offer_template == 'manpower' and len(groups) > 1:
            groups = groups[:1]
        return groups

    def _esg_doc_logo_uri(self):
        """The company logo as a PNG data URI: the PDF engine cannot draw WebP."""
        self.ensure_one()
        logo = self.company_id.logo
        if not logo:
            return False
        try:
            from PIL import Image
            image = Image.open(io.BytesIO(base64.b64decode(logo)))
            buffer = io.BytesIO()
            image.convert('RGBA').save(buffer, format='PNG')
            return 'data:image/png;base64,' + base64.b64encode(buffer.getvalue()).decode()
        except Exception:  # noqa: BLE001 - an unreadable logo must not block the document
            return False

    def _esg_doc_split(self, text):
        """Split 'Label – text' so the label can be printed bold."""
        for sep in (' – ', ' - ', ': '):
            if sep in text:
                head, tail = text.split(sep, 1)
                if len(head) <= 40:
                    return head, sep.strip() + ' ' + tail
        return '', text

    def _esg_doc_signatory(self):
        self.ensure_one()
        user = self.esg_signatory_id
        company = self.company_id
        name = (user.name if user else '') or company.esg_offer_signatory_name or ''
        title = ''
        if user and user.employee_ids:
            title = user.employee_ids[:1].job_title or ''
        return name, title or company.esg_offer_signatory_title or ''

    def _esg_doc_contact(self):
        """The person the proposal is addressed to."""
        self.ensure_one()
        partner = self.partner_id
        name = self.esg_contact_name or (partner.name if not partner.is_company else '')
        phone = self.esg_phone or partner.phone or partner.commercial_partner_id.phone or ''
        email = self.esg_email_from or partner.email or ''
        return name, phone, email

    def _esg_doc_label(self, field_name):
        """Display value of a selection or many2one field, or the plain value."""
        self.ensure_one()
        if field_name not in self._fields or not self[field_name]:
            return ''
        field = self._fields[field_name]
        if field.type == 'selection':
            return dict(field._description_selection(self.env)).get(self[field_name], '') or ''
        if field.type == 'many2one':
            return self[field_name].display_name or ''
        return str(self[field_name])

    def _esg_doc_manpower_terms(self):
        """Numbered manpower terms in the client's own order."""
        self.ensure_one()
        co = self.company_id
        duration = ''
        if self.esg_duration:
            duration = '%s %s' % (('%g' % self.esg_duration), self._esg_doc_label('esg_duration_unit'))
            if getattr(self, 'esg_duration_extendable', False):
                duration += _(', extendable on mutual consent')
        ot = _('Overtime is charged at %(n)g%% of the hourly rate on working days and %(h)g%% at night, '
               'on the weekly off and on public holidays, as per UAE labour law.',
               n=self.esg_ot_normal_percent or 125, h=self.esg_ot_holiday_percent or 150)
        escalation = _('Rates increase by %g%% on each renewal / contract year.', self.esg_escalation_percent) \
            if self.esg_escalation_percent else ''
        rows = [
            (_('Project Duration'), duration or self._esg_doc_label('esg_contract_period')),
            (_('Location'), self.esg_site_location or self._esg_doc_label('esg_region')),
            (_('Billing Terms'), co.esg_offer_billing_terms or co.esg_offer_billing_hours or ''),
            (_('Price Includes'), co.esg_offer_price_includes or ''),
            (_('Overtime'), ot),
            (_('Ramadan Timing'), co.esg_offer_ramadan_terms or ''),
            (_('Site Safety'), co.esg_offer_site_safety or ''),
            (_('Mobilization Period'), co.esg_offer_mobilization or ''),
            (_('Training'), co.esg_offer_training or ''),
            (_('Supervision'), co.esg_offer_supervision or ''),
            (_('Off-hiring / Termination'), co.esg_offer_termination or ''),
            (_('Rate Escalation'), escalation),
            (_('Tax'), co.esg_offer_tax_terms or ''),
            (_('Payment Terms'), co.esg_offer_payment_terms or (self.payment_term_id.name or '')),
            (_('Demobilization'), co.esg_offer_demobilization or ''),
            (_('Gate Pass'), co.esg_offer_gate_pass or ''),
            (_('Method / Mode of Payment'), co.esg_offer_payment_methods or ''),
        ]
        return [(label, text) for label, text in rows if text]

    def _esg_doc_list_terms(self):
        self.ensure_one()
        co = self.company_id
        if self.esg_offer_template == 'fm':
            text = co.esg_fm_terms
        elif self.esg_offer_template == 'air_import':
            text = co.esg_logistics_terms
        else:
            text = co.esg_general_terms
        terms = [t.strip().lstrip('*').strip() for t in (text or '').splitlines() if t.strip()]
        if self.esg_escalation_percent and self.esg_offer_template != 'air_import' \
                and not any('increase' in t.lower() for t in terms):
            terms.append(_('There will be a %g%% yearly increase on renewal.', self.esg_escalation_percent))
        return terms

    # ------------------------------------------------------------------
    # Digital acceptance through Odoo Sign
    # ------------------------------------------------------------------
    def action_esg_send_for_esign(self):
        """Send the proposal to the client for a digital signature.

        The PDF's last page is the Client Acceptance page; Odoo Sign boxes are
        placed on its fixed table (name, designation, signature, date).
        """
        self.ensure_one()
        self = self.with_context({k: v for k, v in self.env.context.items() if not k.startswith('default_')})
        if self.state not in ('draft', 'sent'):
            raise UserError(_('Only a quotation can be sent for acceptance.'))
        name, _phone, email = self._esg_doc_contact()
        signer = self.partner_id
        if not signer.email:
            raise UserError(_('%s has no email address; the signature request is sent by email.',
                              signer.display_name))
        report = self.env.ref('sale.action_report_saleorder')
        pdf, _type = self.env['ir.actions.report'].sudo().with_context(
            esg_esign=True)._render_qweb_pdf(report, self.ids)
        pages = self.env['crm.lead']._esg_pdf_page_count(pdf)
        title = '%s - %s' % (self.esg_ref_no or self.name, self.partner_id.commercial_partner_id.name)
        attachment = self.env['ir.attachment'].create({
            'name': '%s.pdf' % title, 'type': 'binary', 'datas': base64.b64encode(pdf),
            'mimetype': 'application/pdf',
        })
        template = self.env['sign.template'].create({
            'name': title,
            'model_id': self.env['ir.model']._get_id('sale.order'),
            'document_ids': [fields.Command.create({'attachment_id': attachment.id})],
        })
        document = template.document_ids[:1]
        role = self.env.ref('custom_crm_sales.esg_sign_role_client')
        self.env['sign.item'].create([{
            'document_id': document.id, 'template_id': template.id,
            'type_id': self.env.ref(type_xmlid).id, 'responsible_id': role.id,
            'page': pages, 'posX': x, 'posY': y, 'width': w, 'height': h,
            'required': type_xmlid != 'sign.sign_item_type_text', 'alignment': 'left',
        } for type_xmlid, x, y, w, h in ACCEPT_ITEMS])
        wizard = self.env['sign.send.request'].with_context(
            active_id=template.id, sign_directly_without_mail=False).create({
                'template_id': template.id,
                'reference_doc': 'sale.order,%s' % self.id,
                'subject': _('Please review and sign: %s', title),
                'filename': template.name,
            })
        for line in wizard.signer_ids:
            if line.role_id == role:
                line.partner_id = signer
        self.message_post(body=_('Proposal prepared for digital acceptance by %s.', signer.display_name),
                          subtype_xmlid='mail.mt_note')
        return {
            'type': 'ir.actions.act_window', 'name': _('Send for acceptance: %s', title),
            'res_model': 'sign.send.request', 'res_id': wizard.id,
            'view_mode': 'form', 'target': 'new',
        }


class SignRequestQuotation(models.Model):
    _inherit = 'sign.request'

    def write(self, vals):
        res = super().write(vals)
        if 'state' in vals or 'completed_document_attachment_ids' in vals:
            self._esg_link_quotation()
        return res

    @api.model_create_multi
    def create(self, vals_list):
        requests = super().create(vals_list)
        requests._esg_link_quotation()
        return requests

    def _esg_link_quotation(self):
        for request in self.sudo():
            ref = request.reference_doc
            if not ref or ref._name != 'sale.order':
                continue
            order = ref
            if order.esg_esign_request_id != request:
                order.esg_esign_request_id = request
            if request.state == 'signed' and not order.esg_esign_signed_on:
                copies = self.env['ir.attachment']
                for attachment in request.completed_document_attachment_ids:
                    copies |= attachment.copy({'res_model': 'sale.order', 'res_id': order.id})
                order.esg_esign_signed_on = fields.Datetime.now()
                signer = request.request_item_ids[:1].partner_id
                if not order.signed_by and signer:
                    order.signed_by = signer.name
                    order.signed_on = fields.Datetime.now()
                order.message_post(
                    body=_('The client accepted and signed the proposal digitally. The signed copy is attached.'),
                    attachment_ids=copies.ids, subtype_xmlid='mail.mt_note')
