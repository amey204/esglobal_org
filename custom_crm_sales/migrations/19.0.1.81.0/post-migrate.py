# -*- coding: utf-8 -*-
"""Seed the document codes the proposal reference is built from.

esg_ref_no renders as company/division/number, e.g. ESGM/MPO/1714 Rev-03, which
is the shape the client's own Commercial Offer uses. Without codes it falls back
to the plain quotation number, so the known ones are filled in here. Only empty
codes are touched -- anything an administrator has already set is left alone.

The companies were created in the database rather than from a data file, so they
are matched by name. A company whose name does not match keeps an empty code and
simply falls back, which is why no name is required to match.
"""
import logging

_logger = logging.getLogger(__name__)

COMPANY_CODES = [
    ('ENGINEERING', 'ESGE'),
    ('FACILITY', 'ESGFM'),
    ('SCM', 'SCM'),
    ('CATERING', 'ECS'),
    ('LOGISTICS', 'ESGL'),
    ('SHIPPING', 'ESGS'),
    ('MANPOWER', 'ESGM'),
]

LINE_CODES = {
    'Manpower Services': 'MPO',
    'Facility Management': 'FM',
    'Turnkey (Cargo Handling)': 'TKY',
    'Stevedoring': 'STV',
    'Agency Services': 'AGY',
    'Husbandry Services': 'HUS',
    'Industrial Catering': 'ICT',
    'Event Catering': 'ECT',
    'Material Supply': 'MAT',
    'Machinery Hiring': 'MCH',
    'Scrap Sale': 'SCR',
    'Storage and warehousing': 'WHS',
    'Land transport': 'TRN',
    'General Services': 'GEN',
}


def migrate(cr, version):
    if not version:
        return
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})

    companies = env['res.company'].sudo().search([])
    for fragment, code in COMPANY_CODES:
        for company in companies:
            if company.esg_doc_code:
                continue
            if fragment in (company.name or '').upper():
                company.esg_doc_code = code

    lines = env['esg.crm.service.line'].sudo().with_context(active_test=False).search([])
    for line in lines:
        if line.esg_doc_code:
            continue
        code = LINE_CODES.get(line.name)
        if code:
            line.esg_doc_code = code

    _logger.info(
        'Proposal reference codes seeded: %s companies, %s service lines.',
        len(companies.filtered('esg_doc_code')), len(lines.filtered('esg_doc_code')))
