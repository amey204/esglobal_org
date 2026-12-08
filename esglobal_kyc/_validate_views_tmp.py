"""TEMPORARY offline RNG validation of view arches (developer tooling aid).
Run: .venv\\Scripts\\python.exe _validate_views_tmp.py   (from module dir)
Not part of the module; delete after use."""
import glob
import os
import sys

from lxml import etree

RNG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       '..', '..', 'odoo19e', 'odoo', 'addons', 'base', 'rng')
RNG = {
    'search': 'search_view.rng',
    'list': 'list_view.rng',
    'tree': 'list_view.rng',
    'activity': 'activity_view.rng',
    'calendar': 'calendar_view.rng',
    'graph': 'graph_view.rng',
    'pivot': 'pivot_view.rng',
}

schemas = {}
for tag, fname in RNG.items():
    schemas[tag] = etree.RelaxNG(etree.parse(os.path.join(RNG_DIR, fname)))

fail = 0
for xml_file in sorted(glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), '**', '*.xml'), recursive=True)):
    tree = etree.parse(xml_file)
    for record in tree.xpath('//record[@model="ir.ui.view"]'):
        if record.xpath('./field[@name="inherit_id"]'):
            continue  # inherited arches are validated after resolution
        arch_holders = record.xpath('./field[@name="arch"]')
        if not arch_holders:
            continue
        arch = arch_holders[0]
        for elem in arch:
            tag = etree.QName(elem).localname
            schema = schemas.get(tag)
            if schema is None:
                continue
            if not schema.validate(elem):
                fail += 1
                print('FAIL %s :: %s :: %s' % (
                    os.path.relpath(xml_file), record.get('id'), tag))
                for err in schema.error_log:
                    print('   ', err)
            else:
                print('ok   %s :: %s :: %s' % (
                    os.path.relpath(xml_file), record.get('id'), tag))
print('RESULT:', 'FAIL' if fail else 'ALL VIEW ARCHES VALID')
sys.exit(1 if fail else 0)
