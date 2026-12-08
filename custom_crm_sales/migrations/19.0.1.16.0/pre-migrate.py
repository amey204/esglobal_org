# -*- coding: utf-8 -*-
"""Service Line becomes master data (esg.crm.service.line) instead of a hardcoded Selection.

Rename the old text columns out of the way before Odoo's own schema sync tries (and fails) to
convert a varchar Selection column into an integer Many2one column in place. post-migrate.py
repopulates the new integer columns from these preserved values, then drops them.
"""


def migrate(cr, version):
    for table, column in (
        ('crm_lead', 'esg_service_line'),
        ('sale_order', 'esg_service_line'),
        ('esg_crm_service_type', 'service_line'),
    ):
        cr.execute(
            "SELECT data_type FROM information_schema.columns WHERE table_name = %s AND column_name = %s",
            [table, column],
        )
        row = cr.fetchone()
        if row and row[0] == 'character varying':
            cr.execute(f'ALTER TABLE "{table}" RENAME COLUMN "{column}" TO "{column}_old_text"')
