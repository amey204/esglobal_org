# -*- coding: utf-8 -*-
"""What a pre-quote check needs before it can be ticked.

A check used to be a bare to-do: "Vessel and port call details confirmed"
could be ticked with no vessel on the deal. Each check in a plan can now name
the opportunity fields it depends on. The check lists what is still missing,
and completing it (from the check or from its activity) is refused until those
fields are filled.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError
from .enquiry_prequote import _FLOW


def _is_filled(record, field_name):
    value = record[field_name]
    if hasattr(value, '_name'):
        return bool(value)
    return value not in (False, None, '', 0, 0.0)


class PlanTemplateRequirement(models.Model):
    _inherit = 'mail.activity.plan.template'

    esg_required_field_ids = fields.Many2many(
        'ir.model.fields', 'esg_plan_template_required_field_rel', 'template_id', 'field_id',
        string='Information Needed',
        domain="[('model', '=', 'crm.lead'), ('store', '=', True), ('ttype', 'not in', ('binary', 'many2one_reference'))]",
        help='Opportunity fields that must be filled before this check can be completed.')


class PrequoteCheckRequirement(models.Model):
    _inherit = 'esg.crm.prequote.check'

    esg_required_field_ids = fields.Many2many(
        'ir.model.fields', 'esg_prequote_check_required_field_rel', 'check_id', 'field_id',
        string='Information Needed', readonly=True)
    esg_needs = fields.Char('Needs', compute='_compute_esg_missing_info')
    esg_missing_info = fields.Char('Missing', compute='_compute_esg_missing_info')

    @api.depends('esg_required_field_ids', 'lead_id')
    def _compute_esg_missing_info(self):
        for check in self:
            lead = check.lead_id
            names = check.esg_required_field_ids.filtered(lambda f: f.name in lead._fields)
            check.esg_needs = ', '.join(names.mapped('field_description'))
            missing = names.filtered(lambda f: not _is_filled(lead, f.name))
            check.esg_missing_info = ', '.join(missing.mapped('field_description'))

    def _esg_check_reviewer(self):
        res = super()._esg_check_reviewer()
        for check in self:
            check.invalidate_recordset(['esg_missing_info'])
            if check.esg_missing_info:
                raise UserError(_('Fill in %(missing)s on the opportunity before completing "%(check)s".',
                                  missing=check.esg_missing_info, check=check.name))
        return res


class CrmLeadCheckRequirement(models.Model):
    _inherit = 'crm.lead'

    esg_check_field_names = fields.Char(
        compute='_compute_esg_check_field_names',
        help='Comma-wrapped names of the fields the open checks still depend on; '
             'drives which boxes the Pre-quote Check tab shows inline.')

    @api.depends('esg_prequote_check_ids.state', 'esg_prequote_check_ids.active',
                 'esg_prequote_check_ids.esg_required_field_ids')
    def _compute_esg_check_field_names(self):
        for lead in self:
            checks = lead.esg_prequote_check_ids.filtered(lambda c: c.active and c.state == 'pending')
            names = checks.mapped('esg_required_field_ids.name')
            lead.esg_check_field_names = (',' + ','.join(names) + ',') if names else ','

    def action_esg_load_service_products(self):
        """Add every product of the deal's service type as a line, quantity 1.

        A PDA or husbandry quotation is usually the full standard list, trimmed.
        Loading it in one click beats eight "Add a line" rounds; products already
        on the deal are skipped, and nothing is removed.
        """
        skipped = self.env['product.template']
        for lead in self:
            service_type = lead.esg_service_type_id
            if not service_type:
                raise UserError(_('Choose the service first.'))
            company = lead.company_id or self.env.company
            existing = lead.esg_service_requirement_ids.mapped('product_id.product_tmpl_id')
            templates = service_type.product_template_ids.filtered(
                lambda t: t.active and t.sale_ok and t.type == 'service'
                and (not t.company_id or t.company_id == company) and t not in existing)
            # A service whose BOQ is not fixed cannot enter a deal
            # (_esg_assert_sellable). One such product used to abort the whole
            # load; skip it and say so instead.
            not_ready = templates.filtered(
                lambda t: 'esg_boq_state' in t._fields and t.esg_bom_line_ids
                and t.esg_boq_state != 'fixed')
            templates -= not_ready
            skipped |= not_ready
            seq = max(lead.esg_service_requirement_ids.mapped('sequence') or [0])
            values = []
            for template in templates.sorted(lambda t: (t.esg_charge_rule == 'pass_through', t.name)):
                seq += 10
                product = template.product_variant_id
                values.append(fields.Command.create({
                    'service_type_id': service_type.id, 'product_id': product.id,
                    'name': product.name, 'quantity': 1.0,
                    'product_uom_id': template.uom_id.id, 'sequence': seq}))
            if values:
                lead.write({'esg_service_requirement_ids': values})
        if skipped:
            return {
                'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {
                    'type': 'warning', 'sticky': True,
                    'title': _('Some services were not added'),
                    'message': _('Their BOQ is not fixed yet: %s. Open the service, finish '
                                 'its BOQ on the BOQ & Margin tab and press Fix BOQ.',
                                 ', '.join(skipped.mapped('display_name'))),
                    'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
                },
            }
        return True

    def action_esg_start_prequote(self):
        res = super().action_esg_start_prequote()
        for lead in self:
            plan = lead.esg_prequote_plan_id
            if not plan:
                continue
            for check in lead.esg_prequote_check_ids.filtered('active'):
                template = plan.template_ids.filtered(
                    lambda t: t.sequence == check.sequence
                    and (t.summary or t.activity_type_id.name) == check.name)[:1]
                if template.esg_required_field_ids:
                    check.sudo().with_context(esg_prequote_flow=_FLOW).write(
                        {'esg_required_field_ids': [fields.Command.set(template.esg_required_field_ids.ids)]})
        return res

    def action_esg_open_full_deal(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'crm.lead', 'res_id': self.id,
                'view_mode': 'form', 'target': 'current'}


class PrequoteCheckFeedback(models.Model):
    _inherit = 'esg.crm.prequote.check'

    esg_feedback = fields.Text('Result / Remarks', readonly=True,
                               help='What the person who completed the check recorded.')

    def action_esg_complete_with_feedback(self):
        """Complete Check button: ask for the result before ticking it."""
        self.ensure_one()
        self._esg_check_reviewer()   # refuse early: missing information, order, rights
        return {
            'type': 'ir.actions.act_window', 'name': _('Complete Check'),
            'res_model': 'esg.prequote.check.complete', 'view_mode': 'form', 'target': 'new',
            'context': {'default_check_id': self.id, 'default_feedback': self.esg_feedback or False},
        }


class PrequoteCheckComplete(models.TransientModel):
    _name = 'esg.prequote.check.complete'
    _description = 'Complete a Pre-quote Check'

    check_id = fields.Many2one('esg.crm.prequote.check', required=True, readonly=True)
    check_name = fields.Char(related='check_id.name')
    check_needs = fields.Char(related='check_id.esg_needs')
    feedback = fields.Text('Result / Remarks', required=True,
                           help='What was confirmed, with whom, and anything the quotation must reflect.')

    def action_confirm(self):
        self.ensure_one()
        check = self.check_id
        check._esg_check_reviewer()
        if not check.activity_id or not check.activity_id.active:
            raise UserError(_('The review activity is no longer active. Relaunch the plan to restore it.'))
        check.activity_id.with_context(esg_check_feedback_given=True).action_feedback(feedback=self.feedback)
        check.sudo().with_context(esg_prequote_flow=_FLOW).write({'esg_feedback': self.feedback})
        return {'type': 'ir.actions.act_window_close'}


class MailActivityCheckFeedback(models.Model):
    _inherit = 'mail.activity'

    def _action_done(self, feedback=False, attachment_ids=None):
        checks = {activity.esg_prequote_check_id: feedback for activity in self if activity.esg_prequote_check_id}
        res = super()._action_done(feedback=feedback, attachment_ids=attachment_ids)
        for check, text in checks.items():
            if text and not check.esg_feedback:
                check.sudo().with_context(esg_prequote_flow=_FLOW).write({'esg_feedback': text})
        return res
