from odoo import _, http
from odoo.http import request
from odoo.exceptions import AccessError, MissingError, UserError, ValidationError
from odoo.addons.sale.controllers.portal import CustomerPortal, PaymentPortal


def _lock_revision(order):
    root = order.esg_revision_root_id or order
    request.env.cr.execute('SELECT id FROM sale_order WHERE id = %s FOR UPDATE', [root.id])
    order.invalidate_recordset()


def _brand(response, order):
    """Show the quotation under the company that issued it.

    The portal layout takes its logo, name and footer from the visitor's
    company, which for a client opening the link is the public user's -- so an
    Emirates Catering quotation came up under the ES Global Holding header.
    """
    qcontext = getattr(response, 'qcontext', None)
    if qcontext is not None and order:
        qcontext['res_company'] = order.sudo().company_id
    return response


def _esg_track(order, event):
    """Log the visit; tracking must never block or undo what the client is doing."""
    try:
        with request.env.cr.savepoint():
            request.env['esg.portal.access'].sudo()._esg_log(order, event)
    except Exception:  # noqa: BLE001
        pass


class SaleRevisionPortal(CustomerPortal):
    def _document_check_access(self, model_name, document_id, access_token=None):
        document = super()._document_check_access(model_name, document_id, access_token)
        # Odoo returns the document with SUPERUSER_ID; preserve the real audience.
        return document.with_context(esg_portal_customer_view=request.env.user.share)

    @http.route()
    def portal_order_page(self, order_id, report_type=None, access_token=None, **kw):
        try:
            order = self._document_check_access('sale.order', order_id, access_token=access_token)
        except (AccessError, MissingError):
            return request.redirect('/my')
        _esg_track(order, 'downloaded' if report_type in ('pdf', 'text') and kw.get('download') else 'opened')
        if request.env.user.share and not order._esg_portal_approval_ready():
            return _brand(request.render('custom_crm_sales.portal_revision_waiting',
                                         {'sale_order': order, 'res_company': order.sudo().company_id}), order)
        if order.esg_revision_superseded and not report_type and kw.get('esg_history') != '1':
            live = order._esg_portal_visible_revisions().filtered(lambda record: not record.esg_revision_superseded)[-1:]
            if live and live != order:
                return request.redirect(live.get_portal_url())
        return _brand(super().portal_order_page(
            order_id, report_type=report_type, access_token=access_token, **kw), order)

    @http.route('/my/orders/<int:order_id>/request-changes', type='http', auth='public', website=True, methods=['POST'])
    def portal_quote_request_changes(self, order_id, access_token=None, reason=None, **kw):
        if kw.get('request_type') == 'discount':
            pct = (kw.get('discount_pct') or '').strip()
            reason = '[DISCOUNT REQUEST%s] %s' % ((' %s%%' % pct) if pct else '', reason or '')
        try:
            order = self._document_check_access('sale.order', order_id, access_token=access_token)
        except (AccessError, MissingError):
            return request.redirect('/my')
        author = order.partner_id if request.env.user._is_public() else request.env.user.partner_id
        # An internal preview requests changes on behalf of the quotation customer.
        if not request.env.user.share:
            author = order.partner_id
        _esg_track(order, 'changes')
        try:
            with request.env.cr.savepoint():
                order._esg_create_customer_revision(reason, author)
        except UserError:
            return request.redirect(order.get_portal_url(query_string='&esg_history=1&esg_change_error=1'))
        # Never disclose the new draft's id or access token to the customer.
        return request.redirect(order.get_portal_url(query_string='&esg_history=1&esg_change_sent=1'))

    @http.route()
    def portal_quote_accept(self, order_id, access_token=None, name=None, signature=None):
        access_token = access_token or request.httprequest.args.get('access_token')
        try:
            order = self._document_check_access('sale.order', order_id, access_token=access_token)
        except (AccessError, MissingError):
            return {'error': request.env._('Invalid quotation or access token.')}
        _lock_revision(order)
        if order.esg_revision_superseded or not order._esg_portal_approval_ready():
            return {'error': request.env._('This revision cannot be signed. Please wait for the latest approved quotation.')}
        Otp = request.env['esg.sign.otp'].sudo()
        if order.sudo().company_id.esg_sign_require_otp and not Otp._esg_verified_for(order):
            return {'error': request.env._('Verify the code e-mailed to you first (Verify e-mail, next to Accept & Sign).')}
        result = super().portal_quote_accept(order_id, access_token=access_token, name=name, signature=signature)
        if isinstance(result, dict) and not result.get('error'):
            order = order.sudo()
            _esg_track(order, 'signed')
            request.env['esg.signature.evidence'].sudo()._esg_record(
                order, name, signature, channel='Portal quotation acceptance', amount=order.amount_total,
                content='%s|%s|%s' % (order.name, order.amount_total, order.currency_id.name))
        return result

    # ------------------------------------------------------------ signing code (OTP)
    _ESG_OTP_MODELS = ('sale.order', 'ecs.delivery.note', 'ecs.billing.sheet', 'esg.menu.proposal',
                       'esg.menu.cycle.share')

    def _esg_otp_record(self, model, res_id, access_token):
        if model not in self._ESG_OTP_MODELS or model not in request.env:
            raise MissingError('')
        return self._document_check_access(model, int(res_id), access_token=access_token)

    @staticmethod
    def _esg_otp_back(record, status, masked=None):
        record = record.sudo()
        qs = '&esg_otp=%s' % status
        if masked:
            qs += '&esg_otp_to=%s' % masked
        return request.redirect(record.get_portal_url(query_string=qs))

    @http.route('/esg/sign/otp/send', type='http', auth='public', website=True, methods=['POST'])
    def esg_sign_otp_send(self, model=None, res_id=None, access_token=None, **kw):
        try:
            record = self._esg_otp_record(model, res_id, access_token)
        except (AccessError, MissingError, ValueError):
            return request.redirect('/my')
        try:
            masked = request.env['esg.sign.otp'].sudo()._esg_send(record)
        except UserError:
            return self._esg_otp_back(record, 'noemail')
        return self._esg_otp_back(record, 'sent', masked)

    @http.route('/esg/sign/geo', type='jsonrpc', auth='public', website=True)
    def esg_sign_geo(self, model=None, res_id=None, access_token=None, lat=None, lng=None, acc=None, **kw):
        try:
            record = self._esg_otp_record(model, res_id, access_token)
            request.session['esg_geo_%s_%s' % (record._name, record.id)] = [float(lat), float(lng), float(acc or 0)]
            request.env['esg.portal.access'].sudo()._esg_set_device_location(
                record, float(lat), float(lng), float(acc or 0))
        except (AccessError, MissingError, ValueError, TypeError):
            return {'ok': False}
        return {'ok': True}

    @http.route('/esg/sign/otp/verify', type='http', auth='public', website=True, methods=['POST'])
    def esg_sign_otp_verify(self, model=None, res_id=None, access_token=None, code=None, **kw):
        try:
            record = self._esg_otp_record(model, res_id, access_token)
        except (AccessError, MissingError, ValueError):
            return request.redirect('/my')
        try:
            request.env['esg.sign.otp'].sudo()._esg_verify(record, code)
        except UserError:
            return self._esg_otp_back(record, 'wrong')
        return self._esg_otp_back(record, 'ok')

    @http.route()
    def portal_quote_decline(self, order_id, access_token=None, decline_message=None, **kwargs):
        try:
            order = self._document_check_access('sale.order', order_id, access_token=access_token)
        except (AccessError, MissingError):
            return request.redirect('/my')
        _lock_revision(order)
        result = super().portal_quote_decline(order_id, access_token=access_token, decline_message=decline_message, **kwargs)
        order.invalidate_recordset(['state'])
        if order.sudo().state == 'cancel':
            _esg_track(order, 'declined')
            order.sudo()._esg_mark_opportunity_lost_from_portal_decline()
        return result


class SaleRevisionPaymentPortal(PaymentPortal):
    @http.route()
    def portal_order_transaction(self, order_id, access_token, **kwargs):
        try:
            order = self._document_check_access('sale.order', order_id, access_token)
        except (AccessError, MissingError):
            raise ValidationError(request.env._('Invalid quotation or access token.'))
        _lock_revision(order)
        if (order.esg_revision_superseded or not order._esg_portal_approval_ready()
                or order.state not in ('draft', 'sent', 'sale')
                or (order.state in ('draft', 'sent') and order.is_expired)):
            raise ValidationError(request.env._('Payment is unavailable for a superseded or unapproved quotation.'))
        return super().portal_order_transaction(order_id, access_token, **kwargs)
