from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Link the new masters with plain SQL: superseded quotation revisions refuse ORM writes."""
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    by_code = {m.code: m.id for m in env['esg.catering.meal.type'].search([])}
    cr.execute("SELECT model, res_id, code FROM esg_mig_meals")
    rows = cr.fetchall()
    for model, res_id, code in rows:
        if code not in by_code:
            continue
        field = env[model]._fields['meal_type_ids' if model == 'esg.catering.site' else 'esg_cat_meal_type_ids']
        cr.execute('INSERT INTO "%s" ("%s", "%s") VALUES (%%s, %%s) ON CONFLICT DO NOTHING'
                   % (field.relation, field.column1, field.column2), (res_id, by_code[code]))
    two_week = env.ref('custom_crm_sales.menu_cycle_2week', raise_if_not_found=False)
    if two_week:
        cr.execute("SELECT model, res_id FROM esg_mig_cycle")
        for model, res_id in cr.fetchall():
            cr.execute('UPDATE "%s" SET esg_cat_cycle_id = %%s WHERE id = %%s' % env[model]._table,
                       (two_week.id, res_id))
    lines = env['esg.catering.menu.line'].search([])
    env.add_to_compute(lines._fields['cycle_week'], lines)
    env.add_to_compute(lines._fields['weekday'], lines)
    env.add_to_compute(lines._fields['dow'], lines)
    env.flush_all()
    env.invalidate_all()
    cr.execute("DROP TABLE IF EXISTS esg_mig_meals")
    cr.execute("DROP TABLE IF EXISTS esg_mig_cycle")
