# -*- coding: utf-8 -*-
{
    'name': 'ES Global - Transport',
    'version': '19.0.1.0.0',
    'category': 'Operations/Transport',
    'summary': 'Vehicle trips with ordered stops, standard routes, vehicle reservation and changes, '
               'driver route maps and hiring analysis for vehicles, equipment and manpower',
    'author': 'Teckzilla Technologies',
    'license': 'LGPL-3',
    'description': """
Transport
=========

Stand-alone transport app for every ES Global company:

* **Trips**: one vehicle, ordered stops (drop, pick-up, collection), departure and
  expected return, progress per stop. Trip types: delivery, vessel / container
  return, supplier pickup, warehouse transfer.
* **Vehicle reservation**: a vehicle cannot be booked on two overlapping trips; it
  shows Available / Reserved / On route and is free again when the trip ends.
* **Vehicle changes**: breakdown or diversion recorded with reason, time and user.
* **Route map** for the driver (stops in order, from the starting point).
* **Standard routes**: recurring trips by weekday, created daily.
* **Hiring analysis**: hired vehicles, equipment and manpower with cost, by vendor
  and month. Hired vehicles are Fleet vehicles marked third-party.

Other apps add their documents to trips (e.g. ECS delivery notes, kitchens).
""",
    'depends': ['fleet', 'hr', 'stock', 'purchase', 'sale', 'mail'],
    'data': [
        'security/transport_security.xml',
        'security/ir.model.access.csv',
        'data/transport_data.xml',
        'views/transport_views.xml',
        'views/hire_views.xml',
        'views/fleet_views.xml',
        'views/menus.xml',
    ],
    'pre_init_hook': 'pre_init_hook',
    'installable': True,
    'application': True,
    'auto_install': False,
}
