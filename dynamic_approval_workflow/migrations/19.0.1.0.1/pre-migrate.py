"""Rename stored 'display_name' column → 'name' on dynamic_approval_request.

The previous version overrode the built-in display_name field with
store=True, which conflicts with Odoo's base display_name handling
and prevents the model from registering.  We now use a dedicated 'name'
field instead.
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return

    # Rename column on dynamic_approval_request
    cr.execute("""
        SELECT column_name
        FROM information_schema.columns
        WHERE table_name = 'dynamic_approval_request'
          AND column_name = 'display_name'
    """)
    if cr.fetchone():
        # Check 'name' column doesn't already exist
        cr.execute("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name = 'dynamic_approval_request'
              AND column_name = 'name'
        """)
        if not cr.fetchone():
            _logger.info(
                "Renaming column display_name → name on "
                "dynamic_approval_request"
            )
            cr.execute("""
                ALTER TABLE dynamic_approval_request
                RENAME COLUMN display_name TO name
            """)
        else:
            _logger.info(
                "Column 'name' already exists on "
                "dynamic_approval_request, dropping old display_name"
            )
            cr.execute("""
                ALTER TABLE dynamic_approval_request
                DROP COLUMN IF EXISTS display_name
            """)
