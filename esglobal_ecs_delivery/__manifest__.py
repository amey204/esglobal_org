# -*- coding: utf-8 -*-
{
    'name': 'ES Global - ECS Delivery Planning & Proof of Delivery',
    'version': '19.0.1.60.2',
    'category': 'Operations',
    'summary': 'Daily meal mandates, bulk production plans, delivery notes with temperatures and '
               'client e-signature, adjustments and monthly billing sheets for catering',
    'author': 'Teckzilla Technologies',
    'license': 'LGPL-3',
    'description': """
ECS Delivery Planning
=====================

Company-specific: active only for companies with *Delivery Planning & Proof of
Delivery* switched on (Emirates Catering) and only on their catering orders.

* Confirmed orders create a contract baseline per delivery point and meal, and
  rolling **daily mandates**. Clients change the next day's numbers in the
  portal until the cut-off; unchanged lines confirm at the baseline.
* **Production plans** add up every site's meals for a day, apply the
  allowance, work out pans from dish standards, explode recipes (bills of
  materials) into raw materials against stock, and create manufacturing orders
  and purchase requests. Production temperatures and hygiene checks are logged.
* **Delivery notes** time-stamp packing, dispatch and arrival, record probe
  temperatures at dispatch and arrival, rejected meals with reason and photos,
  and the client's signature on site (or a supervisor countersignature the
  client confirms from a link).
* **Adjustments** (rejections, short deliveries, extra meals, disputes) change
  the bill only once the client approves them.
* **Billing sheets** total a month's signed deliveries and approved
  adjustments (plus any minimum-headcount top-up), are signed by the client in
  the portal and become the invoice.
""",
    'depends': ['custom_crm_sales', 'mrp', 'purchase', 'stock', 'hr', 'portal', 'account', 'fleet', 'frontdesk', 'esglobal_transport', 'mrp_mps', 'purchase_requisition', 'planning'],
    'data': [
        'security/ecs_security.xml',
        'security/ir.model.access.csv',
        'data/ecs_data.xml',
        'data/hire_products.xml',
        'data/transport_data.xml',
        'views/mandate_views.xml',
        'views/production_plan_views.xml',
        'views/delivery_note_views.xml',
        'views/billing_views.xml',
        'views/config_views.xml',
        'views/portal_templates.xml',
        'views/fleet_views.xml',
        'views/procurement_views.xml',
        'views/staff_views.xml',
        'views/kitchen_views.xml',
        'views/pipeline_views.xml',
        'views/industrial_views.xml',
        'views/ops_views.xml',
        'views/trip_load_views.xml',
        'views/menu_ops_views.xml',
        'views/dish_custom_views.xml',
        'views/driver_templates.xml',
        'data/wastage_data.xml',
        'views/production_wastage_views.xml',
        'views/requisition_views.xml',
        'security/kitchen_access.xml',
        'views/kitchen_location_views.xml',
        'views/order_planning_views.xml',
        'views/procurement_forecast_views.xml',
        'views/order_planning_ops_views.xml',
        'views/industrial_planning_views.xml',
        'views/purchase_request_views.xml',
        'views/menu_week_views.xml',
        'views/month_plan_views.xml',
        'views/week_workspace_views.xml',
        'views/recipe_dish_views.xml',
        'views/week_overrides_views.xml',
        'views/day_plan_views.xml',
        'views/menu_change_views.xml',
        'report/ecs_reports.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'esglobal_ecs_delivery/static/src/planning_board/planning_board.js',
            'esglobal_ecs_delivery/static/src/planning_board/planning_board.xml',
            'esglobal_ecs_delivery/static/src/planning_board/planning_board.scss',
            'esglobal_ecs_delivery/static/src/delivery_board/delivery_board.js',
            'esglobal_ecs_delivery/static/src/delivery_board/delivery_board.xml',
            'esglobal_ecs_delivery/static/src/kitchen_planner/kitchen_planner.js',
            'esglobal_ecs_delivery/static/src/kitchen_planner/kitchen_planner.xml',
            'esglobal_ecs_delivery/static/src/kitchen_planner/kitchen_planner.scss',
            'esglobal_ecs_delivery/static/src/procurement_board/procurement_board.js',
            'esglobal_ecs_delivery/static/src/procurement_board/procurement_board.xml',
            'esglobal_ecs_delivery/static/src/procurement_board/procurement_board.scss',
            'esglobal_ecs_delivery/static/src/planning/planning.scss',
            'esglobal_ecs_delivery/static/src/popup_links/popup_links.js',
        ],
    },
    'installable': True,
    'application': True,
    'auto_install': False,
}
