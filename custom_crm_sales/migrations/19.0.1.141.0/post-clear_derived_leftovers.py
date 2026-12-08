"""Clear the values left behind by two fields that stopped being computed.

esg_markup_percent on crm.lead and esg_margin_percent on a scope item were
both computed from cost and price and stored. The pricing rework made them
figures an estimator types, starting at zero. Odoo never recomputes a stored
field because its compute changed -- and these are no longer computed at all
-- so every existing record still holds whatever the old formula produced. On
ES Global's data that showed as a markup of 931.50%, which was
(price / cost - 1) x 100 from when the field meant something else, carrying a
14,520 deal to a client rate of 194,705.94.

This repeats the reset written for 19.0.1.126.0, which can never run: the
database was already installed at 19.0.1.127.0, and Odoo only runs migrations
for versions ABOVE the installed one. Re-issued here, above it.

Only values the old computes wrote are cleared. Both fields became typeable in
the same release this migration ships with, so nothing a person entered is
lost.
"""


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        UPDATE crm_lead SET esg_markup_percent = 0
         WHERE esg_markup_percent IS DISTINCT FROM 0
    """)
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
