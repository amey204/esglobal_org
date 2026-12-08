# -*- coding: utf-8 -*-
"""KYC decisions in the Approvals app.

Every KYC step that is waiting for someone (Finance, second, third) is also
an approval request in the Approvals dashboard, so approvers find KYC beside
quotations and documents. Approving or rejecting there takes the KYC decision
itself -- the same checks as the KYC form (assigned approver, no
self-approval, current evidence) -- and deciding on the KYC form closes the
matching approval request. The KYC request stays the single source of truth.
"""
from markupsafe import Markup

from odoo import _, api, models
from odoo.exceptions import UserError

ROLE_LABELS = {'first': 'Finance', 'second': 'Second approval', 'third': 'Third approval'}
_BRIDGE = 'esg_kyc_bridge'


class KycRequestApprovalBridge(models.Model):
    _inherit = 'esglobal.kyc.request'

    # -- Configuration per company and level -----------------------------
    def _esg_bridge_users(self, role):
        self.ensure_one()
        company = self.company_id
        if role == 'third':
            return self._third_decision_users(company)
        if role == 'second':
            return self._second_decision_users(company)
        # Self-approval is refused by the KYC decision itself, with its message.
        return self._company_decision_users(company)

    def _esg_bridge_config(self, role, users):
        self.ensure_one()
        Config = self.env['dynamic.approval.config'].sudo().with_context(active_test=False)
        model = self.env['ir.model'].sudo()._get(self._name)
        name = 'KYC %s - %s' % (ROLE_LABELS[role], self.company_id.display_name)
        config = Config.search([('model_id', '=', model.id), ('company_id', '=', self.company_id.id),
                                ('name', '=', name)], limit=1)
        line_vals = {'sequence': 10, 'name': ROLE_LABELS[role],
                     'approver_ids': [(6, 0, users.ids)], 'approval_type': 'any'}
        if not config:
            config = Config.create({
                'name': name, 'model_id': model.id, 'company_id': self.company_id.id,
                'config_type': 'approval', 'active': True,
                'line_ids': [(0, 0, line_vals)],
            })
        else:
            if not config.active:
                config.active = True
            line = config.line_ids.sorted('sequence')[:1]
            if set(line.approver_ids.ids) != set(users.ids):
                line.write({'approver_ids': [(6, 0, users.ids)]})
        return config

    # -- Keeping the approval requests in step with the KYC --------------
    def _esg_bridge_requests(self):
        self.ensure_one()
        return self.env['dynamic.approval.request'].sudo().search([
            ('res_model', '=', self._name), ('res_id', '=', self.id), ('state', '=', 'pending')])

    def _esg_bridge_sync(self):
        """One open approval request for the step now waiting; none otherwise."""
        if self.env.context.get(_BRIDGE):
            return
        for req in self:
            open_requests = req._esg_bridge_requests()
            step = req._next_pending_step() if req.state in ('submitted', 'pending_second') else False
            config = False
            if step:
                users = req._esg_bridge_users(step.role)
                config = req._esg_bridge_config(step.role, users)
            stale = open_requests.filtered(lambda r: r.config_id != config)
            if stale:
                stale.with_context(**{_BRIDGE: True}).write({'state': 'cancelled'})
                stale._cleanup_approval_activities()
            if config and not open_requests.filtered(lambda r: r.config_id == config):
                self.env['dynamic.approval.request'].sudo().with_context(**{_BRIDGE: True}).create({
                    'config_id': config.id, 'res_model': req._name, 'res_id': req.id,
                    'request_user_id': (req.requester_id or self.env.user).id,
                    'company_id': req.company_id.id,
                })

    def action_esg_send_to_approvals(self):
        """Re-create the pending approval request for the step now waiting."""
        self.check_access('write')
        self._esg_bridge_sync()
        return True

    def _esg_bridge_close(self, state, remark=None):
        for req in self:
            for approval in req._esg_bridge_requests():
                approval.with_context(**{_BRIDGE: True}).write({'state': state})
                approval._cleanup_approval_activities()
                if remark:
                    approval.message_post(body=remark, subtype_xmlid='mail.mt_note')

    def action_submit(self):
        res = super().action_submit()
        self._esg_bridge_sync()
        return res

    def action_approve(self, proposed_credit=None, approved_credit=None, reason=None):
        res = super().action_approve(proposed_credit=proposed_credit,
                                     approved_credit=approved_credit, reason=reason)
        for req in self:
            if req.state in ('submitted', 'pending_second'):
                # The level just decided is done; the next one gets its own request.
                if not self.env.context.get(_BRIDGE):
                    req._esg_bridge_close('approved')
                req._esg_bridge_sync()
            elif not self.env.context.get(_BRIDGE):
                req._esg_bridge_close('approved')
        return res

    def action_reject(self, reason):
        res = super().action_reject(reason)
        if not self.env.context.get(_BRIDGE):
            self._esg_bridge_close('rejected', Markup('<p>%s</p>') % _('Rejected on the KYC: %s', reason))
        return res

    def write(self, vals):
        res = super().write(vals)
        if vals.get('state') in ('draft', 'cancelled', 'expired') and not self.env.context.get(_BRIDGE):
            self._esg_bridge_close('cancelled')
        return res

    def _esg_bridge_delegates(self):
        """Users the Approvals app has delegated the waiting step to."""
        self.ensure_one()
        delegates = self.env['res.users']
        for approval in self._esg_bridge_requests():
            delegates |= approval.delegate_ids.filtered(
                lambda d: d.state == 'active' and d.level == approval.current_level
            ).mapped('delegate_user_id')
        return delegates

    def _check_can_decide(self, step, check_validity=True):
        user = self.env.user
        if user not in self._esg_bridge_delegates():
            return super()._check_can_decide(step, check_validity=check_validity)
        # A delegate stands in for the configured approver of this step; every
        # other rule (company, no self-approval, current evidence) still applies.
        company = self.company_id
        latest = self.partner_id._esg_kyc_company_requests(company).sorted('id')[-1:]
        if latest != self:
            raise UserError(_('A newer KYC request exists for this customer and company.'))
        if not self._esg_user_has_company(user, company):
            raise UserError(_('You are not allowed to act on KYC requests of company %s.',
                              company.display_name))
        if company.esg_kyc_block_self_approval and self.requester_id == user:
            raise UserError(_('Self-approval is blocked: %s submitted this KYC request.',
                              user.display_name))
        if step.evidence_version and step.evidence_version != self.evidence_version:
            raise UserError(_('The evidence changed after this step was routed; re-submit the KYC.'))
        if check_validity:
            self._refresh_validity_or_fail()

    # -- Decisions taken in the Approvals app ----------------------------
    def _on_approval_approved(self, request):
        for req in self:
            req.with_context(**{_BRIDGE: True}).action_approve(
                reason=_('Approved in Approvals (%s)', request.name))
            req._esg_bridge_sync()

    def _on_approval_rejected(self, request):
        for req in self:
            req.with_context(**{_BRIDGE: True}).action_reject(
                request.rejection_remark or _('Rejected in Approvals'))

    def _on_approval_changes_requested(self, request):
        # Changes needed on a KYC means the evidence goes back to whoever
        # submitted it: the KYC rejection sends them a Fix KYC task.
        remark = getattr(request, 'changes_required_remark', False) or _('Changes needed')
        for req in self:
            req.with_context(**{_BRIDGE: True}).action_reject(_('Changes needed: %s', remark))
        request.with_context(**{_BRIDGE: True}).write({'state': 'cancelled'})

    def _on_approval_cancelled(self, request):
        return True


class KycRequestCloseDealTasks(models.Model):
    _inherit = 'esglobal.kyc.request'

    def _finalize(self, approved_credit=None):
        res = super()._finalize(approved_credit=approved_credit)
        self._esg_close_deal_tasks()
        return res

    def _esg_close_deal_tasks(self):
        """KYC approved: tick off the 'Complete KYC' task on the customer's deals,
        and the credit check where the approved credit covers the accepted order."""
        Lead = self.env['crm.lead'].sudo()
        for req in self:
            partner = req.partner_id.commercial_partner_id
            leads = Lead.search([('partner_id', 'child_of', partner.id),
                                 ('company_id', '=', req.company_id.id)])
            for lead in leads:
                activities = lead.activity_ids
                kyc = activities.filtered(lambda a: (a.summary or '').startswith('Complete KYC:'))
                if kyc:
                    kyc.action_feedback(feedback=_('KYC approved (%s).', req.display_name))
                orders = lead.order_ids.filtered(lambda o: o.state in ('draft', 'sent') and o.signed_on)
                exposure = max(orders.mapped('amount_total') or [0.0])
                credit = activities.filtered(lambda a: (a.summary or '').startswith('Credit check:'))
                if credit and req.approved_credit >= exposure:
                    credit.action_feedback(feedback=_(
                        'Approved credit %(credit)s covers the accepted order (%(amount)s).',
                        credit='{:,.2f}'.format(req.approved_credit),
                        amount='{:,.2f}'.format(exposure)))
