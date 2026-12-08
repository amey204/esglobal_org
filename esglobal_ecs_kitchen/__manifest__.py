# -*- coding: utf-8 -*-
{
    'name': 'ES Global - Kitchen',
    'version': '19.0.1.5.0',
    'category': 'Operations',
    'summary': 'Simple kitchen screen for tablets and phones: book production, wastage, temperatures and '
               'hygiene for the plans released to the kitchen. Works without internet and syncs later.',
    'author': 'Teckzilla Technologies',
    'license': 'LGPL-3',
    'description': """
Kitchen
=======

Delivery Planning releases each day's production plan to a kitchen. The kitchen
team works only in this screen (``/kitchen``), on a shared tablet or phone:

* each cook taps their name and enters their PIN (the employee PIN of the kitchen
  team member);
* sees today's and tomorrow's dishes by meal: portions to cook, pans, hold type,
  sites;
* books production (ingredients used, prefilled from the recipe and yield),
  logs wastage with a reason and photo, records probe temperatures and ticks the
  hygiene checklist.

The screen keeps the last plan on the device and queues every entry while
offline; entries are sent with the time they happened once the connection is
back. Counts and the kitchen team come from production planning; the kitchen
cannot change them.

A device is paired once by an operations manager (Kitchen > Devices > Pair).
""",
    'depends': ['esglobal_ecs_delivery', 'hr'],
    'data': [
        'security/ir.model.access.csv',
        'views/kitchen_views.xml',
    ],
    'installable': True,
    'application': True,
}
