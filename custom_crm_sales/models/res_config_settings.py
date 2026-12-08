# -*- coding: utf-8 -*-
# Part of custom_crm_sales. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    esg_company_code_company_ids = fields.Many2many(
        'res.company', relation='res_config_settings_esg_company_code_company_rel',
        string='Document Codes per Company',
        default=lambda self: self.env.user.company_ids)
