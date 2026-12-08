"""Shared base for tests that assume the module's own seeded configuration.

These tests assert figures they do not create: a service type's margin floor,
a company's overhead default, which service types exist and what they are
called. On a database built with demo data those are the module's own seeds,
so the arithmetic in the assertions holds. On a copy of ES Global's production
they are ES Global's values -- a 100% manpower margin floor, their own service
catalogue -- and the same assertion is simply untrue there, while the code it
is testing is correct.

odoo.sh runs these during a staging upgrade, which is a production copy. So a
suite written against demo data was gating every delivery to Staging, failing
for reasons that had nothing to do with the change being shipped, and a failed
staging build's log cannot be read afterwards to find out why.

Stating the dependency is honest; asserting through it is not. Tests inheriting
this run in full on a development branch, which odoo.sh builds with demo data,
and stand aside where they would be asserting against configuration they do not
own. A test that creates everything it asserts on does not need this and should
not use it.
"""

import unittest

from odoo.tests import TransactionCase


class EsgSeededDataCase(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        base = cls.env['ir.module.module'].search([('name', '=', 'base')], limit=1)
        if not base.demo:
            raise unittest.SkipTest(
                'Assumes the seeded demo catalogue; this database carries real '
                'configuration. Run on a development branch for full coverage.')
