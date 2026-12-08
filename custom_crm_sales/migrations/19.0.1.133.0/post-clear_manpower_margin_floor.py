"""Switch off the manpower minimum-margin check, as Dipesh asked.

The Manpower service type carried a minimum margin of 100%. Margin here is
measured on the selling price, so 100% is only reachable at zero cost: every
manpower opportunity was flagged "Below Minimum" however profitable it was,
and every one of them was routed through the below-margin approval chain. The
service type form says it itself -- "Leave Minimum Margin % at 0 to disable the
check" -- so 0 is the designed way to switch it off, and the 100 was typed in
rather than shipped, which is why only a migration clears it.

Consequence, confirmed before doing this: the below-margin chain no longer
triggers for manpower. Approvals on those deals come from the amount bands
alone. Set a reachable figure on the service type to turn the floor back on.

Only the manpower type is touched. Any floor on another service line is a
separate decision and is left alone.
"""


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        UPDATE esg_crm_service_type t
           SET margin_min_percent = 0
          FROM ir_model_data d
         WHERE d.module = 'custom_crm_sales'
           AND d.name = 'service_type_manpower'
           AND d.model = 'esg.crm.service.type'
           AND d.res_id = t.id
           AND t.margin_min_percent IS DISTINCT FROM 0
    """)
