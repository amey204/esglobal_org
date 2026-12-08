import binascii
from datetime import timedelta

from odoo import _, fields, http
from odoo.exceptions import AccessError, MissingError, UserError
from odoo.http import request

from odoo.addons.portal.controllers.portal import CustomerPortal

from ..models.common import ECS_MEALS, local_today, ecs_meals


class EcsDeliveryPortal(CustomerPortal):
    """Client-side of ECS delivery: daily mandates, delivery notes, billing sheets.

    Every page works from an access token, so a site contact without a portal
    login can use the link sent to them.
    """

    def _ecs_layout_values(self, record, **extra):
        values = {
            'meals': dict(ecs_meals(request.env)),
            'res_company': record.company_id,
            'no_breadcrumbs': True,
        }
        values.update(extra)
        return values

    # ------------------------------------------------------------------ mandates
    @http.route('/my/ecs/orders/<int:order_id>/mandates', type='http', auth='public', website=True,
                methods=['GET', 'POST'])
    def ecs_portal_mandates(self, order_id, access_token=None, **post):
        try:
            order = self._document_check_access('sale.order', order_id, access_token=access_token)
        except (AccessError, MissingError):
            return request.redirect('/my')
        if not order.ecs_delivery_active:
            return request.redirect('/my')
        today = local_today(order.company_id)
        Mandate = request.env['ecs.mandate'].sudo()
        mandates = Mandate.search([('order_id', '=', order.id), ('date', '>', today),
                                   ('date', '<=', today + timedelta(days=7)), ('state', 'not in', ('cancelled', 'hold'))])
        message = False
        if request.httprequest.method == 'POST':
            who = (post.get('confirmed_by') or '').strip() or order.partner_id.name
            editable = mandates._client_can_edit()
            changes = []
            for mandate in editable:
                raw = post.get('qty_%s' % mandate.id)
                if raw is None or raw == '':
                    continue
                try:
                    qty = max(0, int(raw))
                except ValueError:
                    continue
                vals = {'state': 'confirmed', 'source': 'portal', 'confirmed_by': who,
                        'confirmed_at': fields.Datetime.now()}
                if qty != mandate.qty:
                    changes.append('%s %s %s: %s → %s' % (mandate.date, mandate.site_name,
                                                         dict(ecs_meals(request.env))[mandate.meal], mandate.qty, qty))
                    vals['qty'] = qty
                mandate.write(vals)
            if changes:
                order.message_post(body=_('Mandates changed by %(who)s in the portal: %(lines)s',
                                          who=who, lines='; '.join(changes)))
            message = _('Thank you. %s line(s) confirmed.', len(editable))
            mandates = mandates.exists()
        days = []
        for day in sorted(set(mandates.mapped('date'))):
            days.append((day, mandates.filtered(lambda m, d=day: m.date == d)))
        values = self._ecs_layout_values(
            order, order=order, days=days, access_token=access_token, message=message,
            editable_ids=set(mandates._client_can_edit().ids), page_name='ecs_mandates')
        return request.render('esglobal_ecs_delivery.portal_ecs_mandates', values)

    # ------------------------------------------------------------------ delivery notes
    def _ecs_note(self, note_id, access_token):
        return self._document_check_access('ecs.delivery.note', note_id, access_token=access_token)

    @http.route('/my/ecs/notes/<int:note_id>', type='http', auth='public', website=True)
    def ecs_portal_note(self, note_id, access_token=None, message=None, **kw):
        try:
            note = self._ecs_note(note_id, access_token)
        except (AccessError, MissingError):
            return request.redirect('/my')
        values = self._ecs_layout_values(note, note=note, access_token=access_token, message=message,
                                         page_name='ecs_note')
        return request.render('esglobal_ecs_delivery.portal_ecs_note', values)

    @http.route('/my/ecs/notes/<int:note_id>/accept', type='jsonrpc', auth='public', website=True)
    def ecs_portal_note_accept(self, note_id, access_token=None, name=None, signature=None):
        access_token = access_token or request.httprequest.args.get('access_token')
        try:
            note = self._ecs_note(note_id, access_token)
        except (AccessError, MissingError):
            return {'error': _('Invalid delivery note.')}
        if not signature:
            return {'error': _('Signature is missing.')}
        if note.sudo().company_id.esg_sign_require_otp and \
                not request.env['esg.sign.otp'].sudo()._esg_verified_for(note):
            return {'error': _('Verify the code e-mailed to you first.')}
        try:
            if note.state in ('dispatched', 'arrived') and note.sign_channel == 'link':
                note._ecs_client_sign_link(name, signature)
            elif note.state == 'signed' and note.client_state in ('awaiting', 'disputed'):
                note._ecs_client_confirm(name, signature)
            else:
                return {'error': _('This delivery note is not waiting for your signature.')}
        except (TypeError, binascii.Error):
            return {'error': _('Invalid signature data.')}
        except UserError as error:
            return {'error': str(error)}
        request.env['esg.signature.evidence'].sudo()._esg_record(
            note, name, signature, channel='Portal delivery note', amount=note.sudo().accepted_qty,
            content='%s|%s|%s|%s' % (note.name, note.delivered_qty, note.rejected_qty, note.date))
        return {'force_refresh': True, 'redirect_url': note.get_portal_url(query_string='&message=confirmed')}

    @http.route('/my/ecs/notes/<int:note_id>/dispute', type='http', auth='public', website=True, methods=['POST'])
    def ecs_portal_note_dispute(self, note_id, access_token=None, name=None, comment=None, **kw):
        try:
            note = self._ecs_note(note_id, access_token)
        except (AccessError, MissingError):
            return request.redirect('/my')
        if note.state == 'signed' and note.client_state == 'awaiting' and (comment or '').strip():
            note._ecs_client_dispute((name or '').strip() or note.partner_id.name, comment.strip())
        return request.redirect(note.get_portal_url(query_string='&message=disputed'))

    # ------------------------------------------------------------------ billing sheets
    def _ecs_sheet(self, sheet_id, access_token):
        return self._document_check_access('ecs.billing.sheet', sheet_id, access_token=access_token)

    @http.route('/my/ecs/sheets/<int:sheet_id>', type='http', auth='public', website=True)
    def ecs_portal_sheet(self, sheet_id, access_token=None, message=None, **kw):
        try:
            sheet = self._ecs_sheet(sheet_id, access_token)
        except (AccessError, MissingError):
            return request.redirect('/my')
        meal_labels, rows = sheet._ecs_daily_rows()
        pending = request.env['ecs.delivery.adjustment'].sudo().search([
            ('order_id', '=', sheet.order_id.id), ('date', '>=', sheet.date_from),
            ('date', '<=', sheet.date_to), ('state', '=', 'pending')])
        values = self._ecs_layout_values(sheet, sheet=sheet, access_token=access_token, message=message,
                                         meal_labels=meal_labels, rows=rows, pending=pending,
                                         page_name='ecs_sheet')
        return request.render('esglobal_ecs_delivery.portal_ecs_sheet', values)

    @http.route('/my/ecs/sheets/<int:sheet_id>/accept', type='jsonrpc', auth='public', website=True)
    def ecs_portal_sheet_accept(self, sheet_id, access_token=None, name=None, signature=None):
        access_token = access_token or request.httprequest.args.get('access_token')
        try:
            sheet = self._ecs_sheet(sheet_id, access_token)
        except (AccessError, MissingError):
            return {'error': _('Invalid billing sheet.')}
        if sheet.state != 'sent':
            return {'error': _('This billing sheet is not waiting for your signature.')}
        if not signature:
            return {'error': _('Signature is missing.')}
        if sheet.sudo().company_id.esg_sign_require_otp and \
                not request.env['esg.sign.otp'].sudo()._esg_verified_for(sheet):
            return {'error': _('Verify the code e-mailed to you first.')}
        try:
            sheet._ecs_client_sign(name, signature)
        except (TypeError, binascii.Error, UserError) as error:
            return {'error': str(error)}
        request.env['esg.signature.evidence'].sudo()._esg_record(
            sheet, name, signature, channel='Portal billing sheet', amount=sheet.sudo().amount_untaxed,
            content='%s|%s|%s' % (sheet.name, sheet.amount_untaxed, sheet.date_to))
        return {'force_refresh': True, 'redirect_url': sheet.get_portal_url(query_string='&message=signed')}

    @http.route('/my/ecs/sheets/<int:sheet_id>/adjustment/<int:adjustment_id>', type='http', auth='public',
                website=True, methods=['POST'])
    def ecs_portal_sheet_decide(self, sheet_id, adjustment_id, access_token=None, decision=None, name=None, **kw):
        try:
            sheet = self._ecs_sheet(sheet_id, access_token)
        except (AccessError, MissingError):
            return request.redirect('/my')
        adjustment = request.env['ecs.delivery.adjustment'].sudo().browse(adjustment_id).exists()
        if (adjustment and adjustment.order_id == sheet.order_id and adjustment.state == 'pending'
                and sheet.state in ('draft', 'sent') and decision in ('approved', 'refused')):
            who = (name or '').strip() or sheet.partner_id.name
            adjustment._ecs_decide(decision, who, 'portal')
            sheet.action_refresh()
            sheet.message_post(body=_('%(who)s %(what)s the adjustment "%(adj)s".', who=who,
                                      what=_('approved') if decision == 'approved' else _('refused'),
                                      adj=adjustment.display_name))
        return request.redirect(sheet.get_portal_url())
