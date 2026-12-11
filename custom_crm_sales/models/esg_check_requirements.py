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
