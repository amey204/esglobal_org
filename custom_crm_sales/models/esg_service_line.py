# -*- coding: utf-8 -*-
# Part of custom_crm_sales. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models


class EsgCrmServiceLine(models.Model):
    """The business service family (Manpower, Facility Management, ...).

    Replaces the old hardcoded Selection so a Sales Manager can add a new Service Line for a
    new company/business without a code change. Service Types (``esg.crm.service.type``)
    belong to one Service Line each, same as before.

    ``code`` is an optional, stable technical key. It only matters for the four lines seeded
    with this module: it drives a handful of existing family-specific behaviors (the Manpower
    requirement table, the FM/Camp/General scope pages, and the legacy pre-quote workflow
    routing in ``workflow_code``). A brand-new Service Line can be created with no code — it
    gets none of those family-specific pages, and its Service Types should reuse the closest
    existing workflow until a dedicated pre-quote plan is configured for it.
    """

    _name = 'esg.crm.service.line'
    _description = 'CRM Service Line'
    _order = 'sequence, name, id'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(
        help='Stable technical key (e.g. "manpower"). Leave blank for a new Service Line with '
             'no existing family-specific page or pre-quote routing.',
    )
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_ids = fields.Many2many(
        'res.company', string='Available in Companies',
        help='The companies that offer this Service Line. A line with no company is '
             'offered to nobody: the lead and enquiry service pickers are scoped '
             'strictly by this field, so allocate every line you want selectable.',
    )
    description = fields.Text()
    _unique_name = models.Constraint('UNIQUE(name)', 'Use a unique Service Line name.')
    _unique_code = models.Constraint('UNIQUE(code)', 'Use a unique Service Line code, or leave it blank.')

    @api.model
    def _esg_get_by_code(self, code):
        """Best-effort lookup by technical code; returns an empty recordset if none match."""
        return self.search([('code', '=', code)], limit=1) if code else self.browse()
