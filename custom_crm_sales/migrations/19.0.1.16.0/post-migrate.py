# -*- coding: utf-8 -*-
"""Populate the new esg_service_line / service_line Many2one columns from the text values
pre-migrate.py preserved, then drop those preserved columns. Also keeps previously-valid
completed pre-quote checks valid (same care as the 19.0.1.9.0 migration), since the digest
these fingerprints are checked against now hashes a record id instead of a Selection string.
"""
from odoo import api, SUPERUSER_ID


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    cr.execute("""
        SELECT d.name, s.id FROM esg_crm_service_line s
        JOIN ir_model_data d ON d.res_id = s.id AND d.model = 'esg.crm.service.line'
            AND d.module = 'custom_crm_sales'
    """)
    xmlid_to_id = dict(cr.fetchall())
    code_to_id = {
        'manpower': xmlid_to_id.get('service_line_manpower'),
        'facility_management': xmlid_to_id.get('service_line_facility_management'),
        'camp_services': xmlid_to_id.get('service_line_camp_services'),
        'general_services': xmlid_to_id.get('service_line_general_services'),
    }

    for table, new_col in (
        ('crm_lead', 'esg_service_line'),
        ('sale_order', 'esg_service_line'),
        ('esg_crm_service_type', 'service_line'),
    ):
        old_col = new_col + '_old_text'
        cr.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = %s AND column_name = %s",
            [table, old_col],
        )
        if not cr.fetchone():
            continue
        for code, line_id in code_to_id.items():
            if not line_id:
                continue
            cr.execute(
                f'UPDATE "{table}" SET "{new_col}" = %s WHERE "{old_col}" = %s AND "{new_col}" IS NULL',
                [line_id, code],
            )
        cr.execute(f'ALTER TABLE "{table}" DROP COLUMN "{old_col}"')

    # esg_service_line_code is a stored related field (service_catalog.py); the raw SQL
    # UPDATE above never goes through the ORM, so it is never backfilled automatically.
    # Views and domains keyed on esg_service_line_code (e.g. the Lead Capture / Service
    # Requirements tab visibility) silently misbehave for every pre-existing record until
    # this column is populated.
    for table in ('crm_lead', 'sale_order'):
        cr.execute(f'''
            UPDATE "{table}" t SET esg_service_line_code = esl.code
            FROM esg_crm_service_line esl
            WHERE t.esg_service_line = esl.id
              AND (t.esg_service_line_code IS NULL OR t.esg_service_line_code = '')
        ''')

    env.invalidate_all()
    leads = env['crm.lead'].with_context(active_test=False).search([('esg_prequote_started', '=', True)])
    for lead in leads:
        if lead.esg_prequote_fingerprint == lead._esg_prequote_digest(include_catalog=False):
            cr.execute('UPDATE crm_lead SET esg_prequote_fingerprint=%s WHERE id=%s',
                       [lead._esg_prequote_digest(), lead.id])
