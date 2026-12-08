def migrate(cr, version):
    # Production plans become one per kitchen per day: drop the old one-per-company-day rule.
    cr.execute("""
        SELECT conname FROM pg_constraint
         WHERE conrelid = 'ecs_production_plan'::regclass AND contype = 'u'
    """)
    for (name,) in cr.fetchall():
        if name.endswith('day_unique') and 'kitchen' not in name:
            cr.execute('ALTER TABLE ecs_production_plan DROP CONSTRAINT IF EXISTS "%s"' % name)
