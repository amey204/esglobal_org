"""Fill Expected Revenue on opportunities that already have a client rate.

Expected Revenue now follows the BOQ client rate, but Odoo recomputes a stored
field only when a dependency changes. Every opportunity priced before that
change therefore still reads 0.00 while its panel shows a rate, and the
pipeline and forecast keep reporting nothing for them.

This has to go through the ORM. esg_boq_client_rate is computed and NOT
stored, so there is no column of that name to read in SQL -- the first version
of this migration tried, and the upgrade failed and rolled back.

Only opportunities with a BOQ behind them and no revenue are touched, so a
figure someone typed is left alone.
"""

from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    leads = env['crm.lead'].with_context(active_test=False).search([
        ('esg_boq_line_ids', '!=', False),
        '|', ('expected_revenue', '=', 0), ('expected_revenue', '=', False),
    ])
    for lead in leads:
        rate = lead.esg_boq_client_rate
        if rate:
            lead.expected_revenue = rate
