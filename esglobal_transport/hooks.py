"""The transport records were first built inside ECS Delivery Planning. When this module is installed
on a database that already has them, their technical identifiers move here so nothing is duplicated
or deleted: trips, routes, numbering and hires carry on as they are."""

OLD = 'esglobal_ecs_delivery'
NEW = 'esglobal_transport'

MODELS = ['ecs_trip', 'ecs_trip_stop', 'ecs_trip_substitution', 'ecs_route_template',
          'ecs_route_template_stop', 'ecs_hire']
# Fields that stay with ECS (they link transport to kitchens, delivery notes and vessels).
ECS_FIELDS = {
    'ecs_trip': {'kitchen_id', 'order_count', 'meals_total', 'boxes_out_total', 'empties_expected',
                 'empties_collected', 'driver_token', 'driver_url'},
    'ecs_trip_stop': {'delivery_note_id', 'delivery_note_ids', 'order_names', 'meals_qty', 'boxes_out',
                      'boxes_at_client', 'collect_vessel_ids', 'boxes_collected'},
    'ecs_route_template': {'kitchen_id'},
    'ecs_hire': {'kitchen_id'},
}
FLEET_FIELDS = ['ecs_third_party', 'ecs_vendor_id', 'ecs_temperature_controlled', 'ecs_trip_ids',
                'ecs_status', 'ecs_hire_cost']
RECORDS = [
    'view_ecs_trip_list', 'view_ecs_trip_form', 'view_ecs_trip_search', 'view_ecs_trip_calendar',
    'view_ecs_trip_gantt_pivot', 'action_ecs_trip', 'action_ecs_trip_analysis', 'view_ecs_trip_substitution_form',
    'view_ecs_route_template_form', 'view_ecs_route_template_list', 'action_ecs_route_template',
    'menu_ecs_transport', 'menu_ecs_trips', 'menu_ecs_route_templates', 'menu_ecs_trip_analysis',
    'view_ecs_hire_list', 'view_ecs_hire_pivot', 'view_ecs_hire_graph', 'action_ecs_hire', 'menu_ecs_hire',
    'seq_ecs_trip', 'cron_ecs_route_trips', 'cron_ecs_route_trips_ir_actions_server',
    'access_ecs_trip_user', 'access_ecs_trip_manager', 'access_ecs_trip_stop_user',
    'access_ecs_trip_substitution_user', 'access_ecs_trip_substitution_manager',
    'access_ecs_route_template_user', 'access_ecs_route_template_manager',
    'access_ecs_route_template_stop_user', 'access_ecs_route_template_stop_manager',
    'access_ecs_hire_user', 'access_ecs_hire_manager',
]


def pre_init_hook(env):
    cr = env.cr
    cr.execute("SELECT 1 FROM ir_module_module WHERE name = %s AND state IN ('installed', 'to upgrade')", (OLD,))
    if not cr.fetchone():
        return
    names = list(RECORDS)
    names += ['model_%s' % m for m in MODELS]
    for model in MODELS:
        keep = ECS_FIELDS.get(model, set())
        cr.execute("SELECT name FROM ir_model_data WHERE module = %s AND name LIKE %s",
                   (OLD, 'field\\_%s\\_\\_%%' % model.replace('_', '\\_')))
        for (name,) in cr.fetchall():
            if name.split('__', 1)[1] not in keep:
                names.append(name)
        cr.execute("SELECT name FROM ir_model_data WHERE module = %s AND name LIKE %s",
                   (OLD, 'selection\\_\\_%s\\_\\_%%' % model.replace('_', '\\_')))
        for (name,) in cr.fetchall():
            if name.split('__')[2] not in keep:
                names.append(name)
    for field in FLEET_FIELDS:
        names.append('field_fleet_vehicle__%s' % field)
    cr.execute("SELECT name FROM ir_model_data WHERE module = %s AND name LIKE %s",
               (OLD, 'selection\\_\\_fleet\\_vehicle\\_\\_ecs\\_status\\_\\_%'))
    names += [n for (n,) in cr.fetchall()]
    cr.execute("UPDATE ir_model_data SET module = %s WHERE module = %s AND name = ANY(%s)", (NEW, OLD, names))
