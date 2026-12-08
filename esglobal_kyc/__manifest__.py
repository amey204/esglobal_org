# -*- coding: utf-8 -*-
{
    'name': 'Esglobal KYC (Know Your Customer)',
    'version': '19.0.1.67.0',
    'category': 'Sales/CRM',
    'summary': 'KYC types, evidence, validity, credit approval routing and opportunity/quotation gating',
    'author': 'Teckzilla Technologies',
    'license': 'LGPL-3',
    'description': """
Esglobal KYC
============

Customer due diligence for res.partner with:

* configurable KYC types (stable codes) and ordered evidence requirements,
  including composite evidence and conditional requirements;
* KYC requests with private evidence, validity (trade licence expiry as
  valid-until), two-step credit approval routing and full decision audit;
* opportunity/quotation gating for new/unverified customers (opt-in per
  company), enforced on actual creation paths (conversion wizards, native
  conversion methods, direct type/partner writes, RPC/import, Sale quotations);
* idempotent company-aware cron for expiry, renewal reminders and configured
  escalation; synchronous validity checks at protected actions;
* native credit limit synchronization through a single narrow service.

Policy points that the business must decide (credit threshold comparison
basis, validity policy for evidence without expiry, escalation recipient)
are intentionally **required configuration**: when unset the module blocks
with an actionable message instead of applying an undocumented rule or
bypassing controls.

The module is self-contained: it does not depend on the optional
``dynamic_approval_workflow`` engine and never references
``dyn_approval_state`` in views or code (it cooperates with that engine via
its documented context. New commercial customers created from leads are
held archived until valid KYC and any separate Contact approval are complete.
KYC never activates unrelated archived Contacts).
""",
    'depends': ['mail', 'account', 'contacts', 'crm', 'sale_crm', 'custom_crm_sales'],
    'data': [
        'security/esglobal_kyc_security.xml',
        'security/ir.model.access.csv',
        'security/esglobal_kyc_rules.xml',
        'data/esglobal_kyc_data.xml',
        'data/esglobal_kyc_seed.xml',
        'wizards/esglobal_kyc_wizard_views.xml',
        'views/esglobal_kyc_type_views.xml',
        'views/esglobal_kyc_request_views.xml',
        'views/res_partner_views.xml',
        'views/res_config_settings_views.xml',
        'views/approval_settings_views.xml',
        'views/crm_lead_views.xml',
        'views/crm_lead_gate1_views.xml',
        'views/crm_lead_gate1_decision_views.xml',
        # After crm_lead_gate1_views: it inherits crm_lead_gate1_list. Loaded
        # before it, a fresh install failed while an upgrade never noticed.
        'views/crm_lead_gate1_decide_views.xml',
        'views/sale_order_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'esglobal_kyc/static/src/js/lead_list_create_in_form.js',
        ],
    },
    'installable': True,
    'application': True,
    'auto_install': False,
}
