from odoo import api, SUPERUSER_ID

def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    # Classify existing records from their existing workflow; never change the legacy code.
    for table, code_column in (('crm_lead', 'service_type'), ('sale_order', 'esg_service_type')):
        cr.execute("""UPDATE """ + table + """ AS t SET esg_service_line = s.service_line,
            esg_service_type_id = s.id FROM esg_crm_service_type s JOIN ir_model_data d
            ON d.res_id=s.id AND d.model='esg.crm.service.type' AND d.module='custom_crm_sales'
            AND d.name='service_type_' || s.workflow_code
            WHERE t.""" + code_column + """=s.workflow_code AND t.esg_service_type_id IS NULL""")
    env.invalidate_all()
    # Adding classification alone must not invalidate previously valid completed checks.
    leads = env['crm.lead'].with_context(active_test=False).search([('esg_prequote_started','=',True)])
    for lead in leads:
        if lead.esg_prequote_fingerprint == lead._esg_prequote_digest(include_catalog=False):
            cr.execute('UPDATE crm_lead SET esg_prequote_fingerprint=%s WHERE id=%s',
                       [lead._esg_prequote_digest(), lead.id])
