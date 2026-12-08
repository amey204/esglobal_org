"""Allocate the catch-all service line to the operating companies.

Service pickers on the lead and the enquiry are now scoped strictly by
``esg.crm.service.line.company_ids``: an unallocated line is offered to nobody.
That is the intended rule -- a line left empty by a deleted company must not
silently reopen to the whole group -- but 'General Services' is genuinely a
catch-all for every operating company, so its allocation has to be stated
explicitly instead of relying on emptiness.

Holding is excluded: it does not run a sales pipeline.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

CATCH_ALL = 'General Services'


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    operating = env['res.company'].search([]).filtered(
        lambda company: 'HOLDING' not in (company.name or '').upper()
    )
    if not operating:
        return

    line = env['esg.crm.service.line'].search([('name', '=', CATCH_ALL)], limit=1)
    if not line:
        _logger.info('No %r service line found; nothing to allocate.', CATCH_ALL)
    else:
        line.company_ids = [(4, company.id) for company in operating]
        _logger.info(
            'Allocated the %r service line to: %s.',
            CATCH_ALL, ', '.join(operating.mapped('name')),
        )

    # Any other line still unallocated is now offered nowhere. That is the safe
    # default, but it is worth naming in the log so a configuration gap is not
    # mistaken for a bug in the pickers.
    orphans = env['esg.crm.service.line'].search([('company_ids', '=', False)])
    if orphans:
        _logger.warning(
            'Service lines with no company allocation (not offered anywhere): %s',
            ', '.join('%s (id %s)' % (o.name, o.id) for o in orphans),
        )
