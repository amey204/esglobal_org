"""Fix record rule 'Dyn Approval Request: Approver' to include
users from approver groups (config_id.line_ids.group_ids.all_user_ids).

Previously the rule only checked individual approver_ids, so
users assigned through groups got AccessError on the request.
"""

import logging

_logger = logging.getLogger(__name__)

NEW_DOMAIN = (
    "['|', '|', "
    "('request_user_id', '=', user.id), "
    "('config_id.line_ids.approver_ids', 'in', [user.id]), "
    "('config_id.line_ids.group_ids.all_user_ids', 'in', [user.id])]"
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
            "Updated record rule 'Dyn Approval Request: Approver' "
            "to include group-based approvers (%d row).",
            cr.rowcount,
        )
    else:
        _logger.warning(
            "Record rule 'rule_dyn_approval_request_user' not found; "
            "skipping migration."
        )
