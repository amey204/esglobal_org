def migrate(cr, version):
    """Keep the meal tick boxes and cycle pattern before they start following the new masters."""
    cr.execute("CREATE TABLE IF NOT EXISTS esg_mig_meals (model varchar, res_id integer, code varchar)")
    cr.execute("DELETE FROM esg_mig_meals")
    for table, model in (('crm_lead', 'crm.lead'), ('sale_order', 'sale.order')):
        for code in ('breakfast', 'lunch', 'dinner', 'snack', 'midnight'):
            column = 'esg_cat_%s' % code
            cr.execute("SELECT 1 FROM information_schema.columns WHERE table_name=%s AND column_name=%s",
                       (table, column))
            if cr.fetchone():
                cr.execute("INSERT INTO esg_mig_meals SELECT %%s, id, %%s FROM %s WHERE %s IS TRUE" % (table, column),
                           (model, code))
    for code in ('breakfast', 'lunch', 'dinner'):
        cr.execute("SELECT 1 FROM information_schema.columns WHERE table_name='esg_catering_site' AND column_name=%s",
                   (code,))
        if cr.fetchone():
            cr.execute("INSERT INTO esg_mig_meals SELECT 'esg.catering.site', id, %%s FROM esg_catering_site "
                       "WHERE %s IS TRUE" % code, (code,))
    cr.execute("CREATE TABLE IF NOT EXISTS esg_mig_cycle (model varchar, res_id integer, pattern varchar)")
    cr.execute("DELETE FROM esg_mig_cycle")
    for table, model in (('crm_lead', 'crm.lead'), ('sale_order', 'sale.order')):
        cr.execute("SELECT 1 FROM information_schema.columns WHERE table_name=%s AND column_name='esg_cat_cycle_pattern'",
                   (table,))
        if cr.fetchone():
            cr.execute("INSERT INTO esg_mig_cycle SELECT %%s, id, esg_cat_cycle_pattern FROM %s "
                       "WHERE esg_cat_cycle_pattern = 'weeks'" % table, (model,))
