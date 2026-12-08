"""Client link activity on the enquiry and on the menu links (proposal and planner)."""
from odoo import api, fields, models


class EsgPortalAccessLinks(models.AbstractModel):
    """Link activity shown on the enquiry and on the menu links themselves."""
    _name = 'esg.portal.access.holder'
    _description = 'Has client link activity'

    esg_link_access_ids = fields.Many2many('esg.portal.access', compute='_compute_esg_link_access',
                                           string='Link Activity')
    esg_link_open_count = fields.Integer(compute='_compute_esg_link_access', string='Client Opens')

    def _compute_esg_link_access(self):
        Access = self.env['esg.portal.access']
        for record in self:
            logs = Access.search([('res_model', '=', record._name), ('res_id', '=', record.id)]) if record.id \
                else Access.browse()
            record.esg_link_access_ids = logs
            record.esg_link_open_count = len(logs.filtered(lambda a: a.event == 'opened' and not a.internal))


class EsgMenuProposalAccess(models.Model):
    _name = 'esg.menu.proposal'
    _inherit = ['esg.menu.proposal', 'esg.portal.access.holder']


class EsgMenuCycleShareAccess(models.Model):
    _name = 'esg.menu.cycle.share'
    _inherit = ['esg.menu.cycle.share', 'esg.portal.access.holder']


class CrmLeadPortalAccess(models.Model):
    _inherit = 'crm.lead'

    esg_portal_access_ids = fields.One2many('esg.portal.access', 'lead_id', string='Client Link Activity')
    esg_portal_open_count = fields.Integer(compute='_compute_esg_lead_opens', string='Client Opens')

    def action_esg_link_activity(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': 'Client Link Activity', 'res_model': 'esg.portal.access',
                'view_mode': 'list,form', 'domain': [('lead_id', '=', self.id)],
                'views': [(self.env.ref('custom_crm_sales.esg_portal_access_list_lead').id, 'list'), (False, 'form')],
                'context': {'create': False, 'search_default_client_only': 1}}

    @api.depends('esg_portal_access_ids')
    def _compute_esg_lead_opens(self):
        for lead in self:
            lead.esg_portal_open_count = len(lead.esg_portal_access_ids.filtered(
                lambda a: a.event == 'opened' and not a.internal))



class EsgMenuMailTemplateRefresh(models.AbstractModel):
    _name = 'esg.menu.mail.refresh'
    _description = 'Refresh the menu e-mail templates shipped by the module'

    @api.model
    def _esg_refresh_menu_templates(self):
        """Templates are not overwritten on upgrade (users may edit them); replace only untouched old versions."""
        import logging
        from lxml import etree
        from odoo.tools import file_open
        try:
            with file_open('custom_crm_sales/data/esg_menu_mail_templates.xml', 'rb') as handle:
                tree = etree.parse(handle)
        except Exception:  # noqa: BLE001 - never block an upgrade for an e-mail text
            logging.getLogger(__name__).exception('Menu e-mail templates not refreshed')
            return False
        for xmlid in ('mail_template_esg_menu_proposal', 'mail_template_esg_menu_cycle'):
            template = self.env.ref('custom_crm_sales.%s' % xmlid, raise_if_not_found=False)
            node = tree.find(".//record[@id='%s']/field[@name='body_html']" % xmlid)
            if not template or node is None:
                continue
            if 'Thank you for considering' in (template.body_html or '') or \
                    'you can now plan the menu rotation for your' in (template.body_html or ''):
                body = (node.text or '') + ''.join(etree.tostring(child, encoding='unicode') for child in node)
                template.body_html = body
        return True
