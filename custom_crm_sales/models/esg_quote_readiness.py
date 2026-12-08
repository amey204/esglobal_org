"""New Quotation appears only when a quotation may be raised.

The ECS process puts every pre-check before the quotation ("quotation only
after the sampling is accepted"), and the system already refused a quotation
before that -- but the button sat on every opportunity from Enquiry onwards,
so the first thing a salesperson saw was an error, and not even the right one.
The button now shows once the pre-quote checks are complete and the service
to be quoted is on Service Required; until then a line under the header says
what is still missing. Direct intercompany enquiries skip the checklist, as
the process allows.
"""

from odoo import _, api, fields, models


class LeadQuoteReadiness(models.Model):
    _inherit = 'crm.lead'

    esg_can_quote = fields.Boolean(compute='_compute_esg_quote_readiness')
    esg_quote_blocker = fields.Char(compute='_compute_esg_quote_readiness')

    @api.depends('type', 'active', 'esg_prequote_status', 'esg_prequote_progress',
                 'esg_service_requirement_ids.product_id', 'manpower_requirement_ids.product_id')
    def _compute_esg_quote_readiness(self):
        for lead in self:
            missing = []
            if lead.type == 'opportunity':
                direct = 'esg_is_intercompany_direct' in lead._fields and lead.esg_is_intercompany_direct
                if not direct:
                    if lead.esg_prequote_status == 'changed':
                        missing.append(_('relaunch the pre-quote checks (the requirements changed)'))
                    elif lead.esg_prequote_status != 'done':
                        missing.append(_('complete the pre-quote checks (%s done)', lead.esg_prequote_progress or '0'))
                rows = (lead.manpower_requirement_ids if lead.esg_service_line_code == 'manpower'
                        else lead.esg_service_requirement_ids)
                if not rows.filtered('product_id'):
                    missing.append(_('add the service to quote on Service Required & BOQ'))
            lead.esg_can_quote = lead.type == 'opportunity' and lead.active and not missing
            text = '; '.join(missing)
            lead.esg_quote_blocker = (text[:1].upper() + text[1:] + '.') if missing else False
