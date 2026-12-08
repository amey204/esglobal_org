# -*- coding: utf-8 -*-
"""Signature evidence: who signed what, from where, with what.

Every client signature taken through the portal (quotation, delivery note,
billing sheet) leaves one evidence record: signer name and e-mail, the
document and its amount at that moment, IP address, browser / device, time,
whether an e-mail one-time code was verified first, and a SHA-256 fingerprint
of the signature image and of the signed content. The record cannot be edited.
"""
import hashlib
import random
from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.http import request


def _client_ip():
    if not request:
        return False
    env = request.httprequest.environ
    forwarded = env.get('HTTP_X_FORWARDED_FOR')
    return (forwarded.split(',')[0].strip() if forwarded else None) or request.httprequest.remote_addr


class EsgSignatureEvidence(models.Model):
    _name = 'esg.signature.evidence'
    _description = 'Signature Evidence'
    _order = 'signed_at desc, id desc'
    _rec_name = 'document_name'

    res_model = fields.Char(required=True, readonly=True, index=True)
    res_id = fields.Integer(required=True, readonly=True, index=True)
    document_name = fields.Char(readonly=True)
    company_id = fields.Many2one('res.company', readonly=True, index=True)
    partner_id = fields.Many2one('res.partner', string='Client', readonly=True)
    signer_name = fields.Char(readonly=True)
    signer_email = fields.Char(readonly=True)
    signed_at = fields.Datetime(readonly=True, default=fields.Datetime.now)
    ip_address = fields.Char(string='IP Address', readonly=True)
    user_agent = fields.Char(string='Browser / Device', readonly=True)
    accept_language = fields.Char(string='Language', readonly=True)
    latitude = fields.Float(digits=(10, 7), readonly=True)
    longitude = fields.Float(digits=(10, 7), readonly=True)
    location_accuracy = fields.Float(string='Location Accuracy (m)', readonly=True)
    map_url = fields.Char(compute='_compute_map_url', string='Location Map')
    otp_verified = fields.Boolean(string='E-mail Code Verified', readonly=True)
    ip_city = fields.Char(string='City (IP)', readonly=True)
    ip_region = fields.Char(string='Region (IP)', readonly=True)
    ip_country = fields.Char(string='Country (IP)', readonly=True)

    def _compute_map_url(self):
        for ev in self:
            ev.map_url = ('https://www.google.com/maps?q=%s,%s' % (ev.latitude, ev.longitude)
                          if ev.latitude or ev.longitude else False)
    otp_email = fields.Char(string='Code Sent To', readonly=True)
    channel = fields.Char(readonly=True, help='Portal link, on-site device, paper scan ...')
    amount = fields.Float(readonly=True, help='Document total at the moment of signing.')
    content_hash = fields.Char(string='Content Fingerprint (SHA-256)', readonly=True)
    signature_hash = fields.Char(string='Signature Fingerprint (SHA-256)', readonly=True)

    def write(self, vals):
        raise UserError(_('Signature evidence cannot be changed.'))

    @api.model
    def _esg_record(self, record, name, signature=None, channel='portal', amount=0.0, content='', email=None):
        """Store the evidence for a signature taken now on `record`."""
        record = record.sudo()
        httpreq = request.httprequest if request else None
        otp = self.env['esg.sign.otp'].sudo()._esg_verified_for(record)
        geo = (request.session.get('esg_geo_%s_%s' % (record._name, record.id)) if request else None) or []
        sig = signature.encode() if isinstance(signature, str) else (signature or b'')
        ip = _client_ip()
        where = _ip_location(ip)
        evidence = self.sudo().create({
            'ip_city': where['ip_city'],
            'ip_region': where['ip_region'],
            'ip_country': where['ip_country'],
            'res_model': record._name,
            'res_id': record.id,
            'document_name': record.display_name,
            'company_id': record.company_id.id if 'company_id' in record._fields else False,
            'partner_id': record.partner_id.id if 'partner_id' in record._fields else False,
            'signer_name': name,
            'signer_email': email or (otp.email if otp else False) or (
                record.partner_id.email if 'partner_id' in record._fields else False),
            'ip_address': ip,
            'user_agent': (httpreq.headers.get('User-Agent') or '')[:500] if httpreq else False,
            'accept_language': (httpreq.headers.get('Accept-Language') or '')[:100] if httpreq else False,
            'latitude': geo[0] if len(geo) > 1 else 0.0,
            'longitude': geo[1] if len(geo) > 1 else 0.0,
            'location_accuracy': geo[2] if len(geo) > 2 else 0.0,
            'otp_verified': bool(otp),
            'otp_email': otp.email if otp else False,
            'channel': channel,
            'amount': amount,
            'content_hash': hashlib.sha256(('%s|%s|%s' % (record._name, record.id, content)).encode()).hexdigest(),
            'signature_hash': hashlib.sha256(sig).hexdigest() if sig else False,
        })
        if hasattr(record, 'message_post'):
            record.message_post(body=Markup(
                '<b>%s</b><br/>%s: %s · %s: %s (%s)<br/>%s: %s<br/>%s: %s') % (
                _('Signature evidence recorded'), _('Signed by'), name, _('IP'), evidence.ip_address or '-',
                ', '.join(p for p in (evidence.ip_city, evidence.ip_country) if p) or '-',
                _('Device'), evidence.user_agent or '-',
                _('E-mail code'), _('verified (%s)', evidence.otp_email) if evidence.otp_verified else _('not used')))
        return evidence


class EsgSignOtp(models.Model):
    """One-time code e-mailed to the client before a portal signature."""
    _name = 'esg.sign.otp'
    _description = 'Signing One-time Code'
    _order = 'id desc'

    res_model = fields.Char(required=True, index=True)
    res_id = fields.Integer(required=True, index=True)
    email = fields.Char(required=True)
    code_hash = fields.Char(required=True)
    expires_at = fields.Datetime(required=True)
    verified_at = fields.Datetime()
    session_key = fields.Char(index=True)
    attempts = fields.Integer()

    @staticmethod
    def _hash(code):
        return hashlib.sha256(code.encode()).hexdigest()

    @api.model
    def _session_key(self):
        return request.session.sid if request and request.session else False

    @api.model
    def _esg_send(self, record):
        record = record.sudo()
        email = record.partner_id.email if 'partner_id' in record._fields else False
        if not email:
            raise UserError(_('No e-mail address on file for this client: contact us to sign.'))
        code = '%06d' % random.SystemRandom().randint(0, 999999)
        self.sudo().create({
            'res_model': record._name, 'res_id': record.id, 'email': email, 'code_hash': self._hash(code),
            'expires_at': fields.Datetime.now() + timedelta(minutes=15), 'session_key': self._session_key(),
        })
        company = record.company_id if 'company_id' in record._fields else self.env.company
        self.env['mail.mail'].sudo().create({
            'email_to': email,
            'email_from': company.email_formatted or company.email,
            'subject': _('Your signing code for %s', record.display_name),
            'body_html': Markup('<p>%s</p><p style="font-size:24px;font-weight:bold;letter-spacing:4px">%s</p>'
                                '<p>%s</p>') % (
                _('Use this code to sign %s:', record.display_name), code,
                _('It expires in 15 minutes. If you did not ask for it, ignore this e-mail.')),
            'auto_delete': True,
        }).send()
        masked = email[:2] + '***' + email[email.find('@'):] if '@' in email else email
        return masked

    @api.model
    def _esg_verify(self, record, code):
        otp = self.sudo().search([('res_model', '=', record._name), ('res_id', '=', record.id),
                                  ('session_key', '=', self._session_key()), ('verified_at', '=', False),
                                  ('expires_at', '>', fields.Datetime.now())], limit=1)
        if not otp:
            raise UserError(_('The code has expired. Ask for a new one.'))
        if otp.attempts >= 5:
            raise UserError(_('Too many attempts. Ask for a new code.'))
        if otp.code_hash != self._hash((code or '').strip()):
            otp.attempts += 1
            raise UserError(_('That code is not right.'))
        otp.verified_at = fields.Datetime.now()
        return True

    @api.model
    def _esg_verified_for(self, record):
        if not request:
            return self.browse()
        return self.sudo().search([
            ('res_model', '=', record._name), ('res_id', '=', record.id), ('session_key', '=', self._session_key()),
            ('verified_at', '>=', fields.Datetime.now() - timedelta(minutes=30))], limit=1)


class ResCompanySignOtp(models.Model):
    _inherit = 'res.company'

    esg_sign_require_otp = fields.Boolean(
        string='E-mail Code Before Portal Signature',
        help='Clients must enter a one-time code e-mailed to them before they can sign a quotation, '
             'delivery note or billing sheet in the portal.')


def _session_tag():
    """Short fingerprint of the browser session (never the session id itself)."""
    if not request or not request.session or not request.session.sid:
        return False
    return hashlib.sha256(request.session.sid.encode()).hexdigest()[:16]


def _ip_location(ip):
    """City / region / country for an IP from the server's GeoIP database."""
    empty = {'ip_city': False, 'ip_region': False, 'ip_country': False, 'ip_latitude': 0.0, 'ip_longitude': 0.0}
    if not ip:
        return empty
    try:
        from odoo.http import GeoIP
        geo = GeoIP(ip)
        city = getattr(getattr(geo, 'city', None), 'name', None)
        country = getattr(geo, 'country_name', None) or getattr(getattr(geo, 'country', None), 'name', None)
        try:
            subdivisions = geo._city_record.subdivisions
            region = subdivisions[0].name if subdivisions else None
        except Exception:  # noqa: BLE001
            region = None
        location = getattr(geo, 'location', None)
        return {
            'ip_city': city or False,
            'ip_region': region or False,
            'ip_country': country or False,
            'ip_latitude': float(getattr(location, 'latitude', 0) or 0),
            'ip_longitude': float(getattr(location, 'longitude', 0) or 0),
        }
    except Exception:  # noqa: BLE001 - GeoIP database missing or private IP
        return empty


class EsgPortalAccess(models.Model):
    """Every time a client document link is opened, downloaded, signed or declined."""
    _name = 'esg.portal.access'
    _description = 'Client Link Activity'
    _order = 'at desc, id desc'
    _rec_name = 'document_name'

    res_model = fields.Char(required=True, readonly=True, index=True)
    res_id = fields.Integer(required=True, readonly=True, index=True)
    sale_order_id = fields.Many2one('sale.order', string='Quotation', readonly=True, index=True, ondelete='cascade')
    document_name = fields.Char(readonly=True)
    company_id = fields.Many2one('res.company', readonly=True, index=True)
    partner_id = fields.Many2one('res.partner', string='Client', readonly=True)
    event = fields.Selection([
        ('opened', 'Opened'),
        ('downloaded', 'Downloaded PDF'),
        ('signed', 'Signed'),
        ('declined', 'Declined'),
        ('changes', 'Asked for Changes'),
        ('submitted', 'Submitted Menu'),
    ], required=True, readonly=True, index=True)
    lead_id = fields.Many2one('crm.lead', string='Enquiry', readonly=True, index=True, ondelete='cascade')
    doc_type = fields.Selection([('quotation', 'Quotation'), ('menu', 'Event Menu'), ('planner', 'Menu Planner'),
                                 ('other', 'Other')], string='Link', compute='_compute_doc_type', store=True)
    at = fields.Datetime(string='Date / Time', readonly=True, default=fields.Datetime.now, index=True)
    viewer = fields.Char(string='Viewed By', readonly=True,
                         help='Public visitor (link only), the portal user, or the internal user previewing it.')
    internal = fields.Boolean(string='Internal Preview', readonly=True,
                              help='Opened by one of our own users, not by the client.')
    ip_address = fields.Char(string='IP Address', readonly=True)
    ip_city = fields.Char(string='City (IP)', readonly=True)
    ip_region = fields.Char(string='Region (IP)', readonly=True)
    ip_country = fields.Char(string='Country (IP)', readonly=True)
    ip_latitude = fields.Float(digits=(10, 7), readonly=True)
    ip_longitude = fields.Float(digits=(10, 7), readonly=True)
    latitude = fields.Float(string='Latitude (Device)', digits=(10, 7), readonly=True)
    longitude = fields.Float(string='Longitude (Device)', digits=(10, 7), readonly=True)
    location_accuracy = fields.Float(string='Device Accuracy (m)', readonly=True)
    location_source = fields.Selection([
        ('device', 'Device GPS / Wi-Fi'), ('ip', 'IP address'), ('none', 'Unknown')],
        compute='_compute_location', string='Location From')
    location = fields.Char(compute='_compute_location')
    map_url = fields.Char(compute='_compute_location', string='Map')
    user_agent = fields.Char(string='Browser / Device', readonly=True)
    device = fields.Char(compute='_compute_device', string='Device')
    accept_language = fields.Char(string='Language', readonly=True)
    referrer = fields.Char(readonly=True)
    session_tag = fields.Char(string='Browser Session', readonly=True, index=True,
                              help='Same value = same browser session.')

    @api.depends('res_model')
    def _compute_doc_type(self):
        kinds = {'sale.order': 'quotation', 'esg.menu.proposal': 'menu', 'esg.menu.cycle.share': 'planner'}
        for log in self:
            log.doc_type = kinds.get(log.res_model, 'other')

    @api.depends('latitude', 'longitude', 'ip_city', 'ip_country', 'ip_latitude', 'ip_longitude')
    def _compute_location(self):
        for log in self:
            place = ', '.join(p for p in (log.ip_city, log.ip_region, log.ip_country) if p)
            if log.latitude or log.longitude:
                log.location_source = 'device'
                log.location = '%.5f, %.5f (±%d m)%s' % (
                    log.latitude, log.longitude, log.location_accuracy or 0, (' · ' + place) if place else '')
                log.map_url = 'https://www.google.com/maps?q=%s,%s' % (log.latitude, log.longitude)
            elif place or log.ip_latitude or log.ip_longitude:
                log.location_source = 'ip'
                log.location = place or '%.3f, %.3f' % (log.ip_latitude, log.ip_longitude)
                log.map_url = ('https://www.google.com/maps?q=%s,%s' % (log.ip_latitude, log.ip_longitude)
                               if log.ip_latitude or log.ip_longitude else False)
            else:
                log.location_source = 'none'
                log.location = False
                log.map_url = False

    @api.depends('user_agent')
    def _compute_device(self):
        for log in self:
            ua = (log.user_agent or '').lower()
            if not ua:
                log.device = False
                continue
            os_name = next((n for k, n in (('iphone', 'iPhone'), ('ipad', 'iPad'), ('android', 'Android'),
                                           ('windows', 'Windows'), ('mac os', 'Mac'), ('linux', 'Linux')) if k in ua), 'Other')
            browser = next((n for k, n in (('edg/', 'Edge'), ('opr/', 'Opera'), ('chrome/', 'Chrome'),
                                           ('firefox/', 'Firefox'), ('safari/', 'Safari')) if k in ua), 'Browser')
            log.device = '%s · %s' % (os_name, browser)

    def write(self, vals):
        if self.env.context.get('esg_device_location') and set(vals) <= {'latitude', 'longitude', 'location_accuracy'}:
            return super().write(vals)
        raise UserError(_('Link activity cannot be changed.'))

    @api.model
    def _esg_log(self, record, event='opened'):
        """Record one access to `record` from the current web request."""
        if not request:
            return self.browse()
        record = record.sudo()
        httpreq = request.httprequest
        user = request.env.user
        tag = _session_tag()
        if event in ('opened', 'downloaded') and tag:
            recent = self.sudo().search([
                ('res_model', '=', record._name), ('res_id', '=', record.id), ('event', '=', event),
                ('session_tag', '=', tag), ('at', '>=', fields.Datetime.now() - timedelta(minutes=2))], limit=1)
            if recent:  # a page refresh, not a new visit
                return recent
        ip = _client_ip()
        geo = request.session.get('esg_geo_%s_%s' % (record._name, record.id)) or []
        vals = {
            'res_model': record._name,
            'res_id': record.id,
            'sale_order_id': record.id if record._name == 'sale.order' else False,
            'lead_id': (record.opportunity_id.id if record._name == 'sale.order' and 'opportunity_id' in record._fields
                        else record.lead_id.id if 'lead_id' in record._fields else False),
            'document_name': record.display_name,
            'company_id': record.company_id.id if 'company_id' in record._fields else False,
            'partner_id': record.partner_id.id if 'partner_id' in record._fields else False,
            'event': event,
            'viewer': _('Link visitor') if user._is_public() else user.name,
            'internal': not user._is_public() and not user.share,
            'ip_address': ip,
            'user_agent': (httpreq.headers.get('User-Agent') or '')[:500],
            'accept_language': (httpreq.headers.get('Accept-Language') or '')[:100],
            'referrer': (httpreq.headers.get('Referer') or '')[:300] or False,
            'session_tag': tag,
            'latitude': geo[0] if len(geo) > 1 and event != 'opened' else 0.0,
            'longitude': geo[1] if len(geo) > 1 and event != 'opened' else 0.0,
            'location_accuracy': geo[2] if len(geo) > 2 and event != 'opened' else 0.0,
        }
        vals.update(_ip_location(ip))
        first_client_open = (event == 'opened' and not vals['internal'] and not self.sudo().search_count([
            ('res_model', '=', record._name), ('res_id', '=', record.id), ('event', '=', 'opened'),
            ('internal', '=', False)], limit=1))
        log = self.sudo().create(vals)
        if first_client_open and hasattr(record, 'message_post'):
            record.message_post(body=Markup('<b>%s</b><br/>%s: %s · %s: %s<br/>%s: %s') % (
                _('Client opened the link for the first time'), _('IP'), log.ip_address or '-',
                _('Location'), log.location or _('not available'), _('Device'), log.device or '-'))
        return log

    @api.model
    def _esg_set_device_location(self, record, lat, lng, acc):
        """The browser shared its position: put it on this session's latest visit."""
        tag = _session_tag()
        if not tag:
            return False
        log = self.sudo().search([
            ('res_model', '=', record._name), ('res_id', '=', record.id), ('session_tag', '=', tag),
            ('at', '>=', fields.Datetime.now() - timedelta(hours=2))], limit=1)
        if log and not (log.latitude or log.longitude):
            log.with_context(esg_device_location=True).write(
                {'latitude': lat, 'longitude': lng, 'location_accuracy': acc})
        return bool(log)


class SaleOrderPortalAccess(models.Model):
    _inherit = 'sale.order'

    esg_portal_access_ids = fields.One2many('esg.portal.access', 'sale_order_id', string='Link Activity')
    esg_portal_open_count = fields.Integer(compute='_compute_esg_portal_open', string='Client Opens')
    esg_portal_last_open = fields.Datetime(compute='_compute_esg_portal_open', string='Last Opened by Client')

    @api.depends('esg_portal_access_ids')
    def _compute_esg_portal_open(self):
        for order in self:
            opens = order.esg_portal_access_ids.filtered(lambda a: a.event == 'opened' and not a.internal)
            order.esg_portal_open_count = len(opens)
            order.esg_portal_last_open = max(opens.mapped('at')) if opens else False
