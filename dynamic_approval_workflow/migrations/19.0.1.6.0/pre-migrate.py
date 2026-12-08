"""Update record rule to include runtime delegates.

Adds ('delegate_ids.delegate_user_id', '=', user.id) so that
users assigned as delegates on a request can access it.
"""

import logging

_logger = logging.getLogger(__name__)

NEW_DOMAIN = (
    "['|', '|', '|', "
    "('request_user_id', '=', user.id), "
    "('config_id.line_ids.approver_ids', 'in', [user.id]), "
    "('config_id.line_ids.group_ids.all_user_ids', 'in', [user.id]), "
    "('delegate_ids.delegate_user_id', '=', user.id)]"
)


def migrate(cr, version):
    if not version:
        return

    cr.execute("""
        UPDATE ir_rule
           SET domain_force = %s
         WHERE id = (
             SELECT res_id
               FROM ir_model_data
              WHERE module = 'dynamic_approval_workflow'
                AND name   = 'rule_dyn_approval_request_user'
              LIMIT 1
         )
    """, (NEW_DOMAIN,))

    if cr.rowcount:
        _logger.info(
            "Updated record rule to include delegate access (%d row).",
            cr.rowcount,
        )
