"""Backfill the new ``approval_configured`` boolean.

For every model that already has an active ``dynamic.approval.config``,
set ``approval_configured = True`` on all existing records of that model.
This mirrors what the config create/write now does at runtime, so the
flag is correct for records that existed before the upgrade.
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return

    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})

    configs = env['dynamic.approval.config'].sudo().search([
        ('active', '=', True),
    ])
    model_names = {c.model_name for c in configs if c.model_name}
    if not model_names:
        return

    # Reuse the same sync helper the config now exposes.
    env['dynamic.approval.config'].sudo()._refresh_models_approval_configured(
        model_names
    )
    _logger.info(
        "Backfilled approval_configured for %d configured model(s): %s",
        len(model_names), ', '.join(sorted(model_names)),
    )
