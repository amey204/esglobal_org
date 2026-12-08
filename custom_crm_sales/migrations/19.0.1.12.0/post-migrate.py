from odoo import api, SUPERUSER_ID


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    # Earlier seed omitted company_id and inherited the installer company.
    # Share that same counter as the fallback; retain its prefix and next number.
    sequences = env['ir.sequence'].sudo()
    shared = sequences.search([('code', '=', 'esg.crm.enquiry'), ('company_id', '=', False)], limit=1)
    seeded = env.ref('custom_crm_sales.sequence_crm_enquiry', raise_if_not_found=False)
    if not shared and seeded and seeded.active:
        seeded.write({'company_id': False})
    env['crm.lead'].with_context(active_test=False).search([
        ('type', '=', 'opportunity'), ('esg_enquiry_number', '=', False),
    ])._esg_ensure_enquiry_number()
