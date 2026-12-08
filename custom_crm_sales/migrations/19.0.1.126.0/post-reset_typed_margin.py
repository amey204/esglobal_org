"""Clear the margin left behind by the field it used to be.

esg_margin_percent was computed and stored from cost, so every existing scope
item carries whatever that produced -- commonly 100 where there was no cost to
measure against. It is now the uplift the estimator types, and a typed field
starts at nothing: a line showing 100% that nobody entered reads as a price
already carrying a 100% uplift, and retyping it is the only way to find out it
does not.

Odoo does not recompute a stored field when its compute changes, and the value
is no longer computed at all, so nothing else will clear these. Only rows the
old compute wrote are reset; anything a person has since typed on an open deal
is theirs and is left alone.
"""


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        SELECT table_name
          FROM information_schema.columns
         WHERE column_name = 'esg_margin_percent'
           AND table_name IN ('esg_crm_service_requirement', 'crm_manpower_requirement')
    """)
    for (table,) in cr.fetchall():
        cr.execute(
            'UPDATE %s SET esg_margin_percent = 0 '
            'WHERE esg_margin_percent IS DISTINCT FROM 0' % table)
