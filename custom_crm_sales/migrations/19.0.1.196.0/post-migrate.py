# -*- coding: utf-8 -*-
"""Link existing tasting lines to the new feedback list.

A line whose free-text note matches a feedback name gets that feedback; any
other line with an outcome but no feedback gets the first feedback of that
outcome, so the Feedback column is filled and the outcome is unchanged.
"""


def migrate(cr, version):
    if not version:
        return
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})
    Feedback = env['esg.catering.feedback']
    by_name = {f.name.strip().lower(): f for f in Feedback.search([])}
    lines = env['esg.catering.menu.line'].search([('feedback_id', '=', False)])
    for line in lines:
        match = by_name.get((line.feedback_note or '').strip().lower())
        if match and (not line.feedback or line.feedback == match.outcome):
            line.write({'feedback_id': match.id, 'feedback_note': False})
        elif line.feedback:
            first = Feedback.search([('outcome', '=', line.feedback)], limit=1)
            if first:
                line.feedback_id = first
