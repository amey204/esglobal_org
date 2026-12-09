{

    'name': 'Dynamic Approval Workflow',

    'version': '19.0.1.5.0',

    'category': 'Extra Tools',

    'summary': 'Multi-level approval workflows for SO, PO, Invoices, Journals, Transfers, Products, Contacts, Bank Accounts, Projects, Tasks & Approval Requests',

    'description': """Configurable multi-level approvals for CRM, Sales, Purchase, Accounting,
Inventory, Manufacturing, Projects, Contacts and Products.

Includes an approval dashboard, delegation, escalation, reminders,
change requests, approval history and signature gates.

The technical module name is dynamic_approval_workflow.
""",

    'author': 'Custom',

    'license': 'LGPL-3',

    'depends': [

        'base',

        'mail',

        'sale',
        'sale_crm',

        'purchase',

        'account',

        'product',

        'contacts',

        'stock',

        'sale_stock',

        'uom',

        'account_budget',

        'mrp',

        'project',

        'crm',

        'sign',

        'hr',

        'approvals',

        'account_accountant',

        'account_base_import',

    ],



    'data': [

        'security/security.xml',

        'security/ir.model.access.csv',

        'data/mail_data.xml',

        'data/cron_data.xml',

        'data/sequence_data.xml',

        'views/dynamic_approval_config_views.xml',

        'views/dynamic_approval_request_views.xml',

        'views/dynamic_approval_dashboard_views.xml',

        'views/sale_order_views.xml',

        'views/purchase_order_views.xml',

        'views/account_move_views.xml',

        'views/account_account_views.xml',

        'views/account_journal_views.xml',

        'views/account_payment_views.xml',

        # 'views/account_bank_statement_views.xml',

        # 'views/account_bank_statement_line_views.xml',

        'views/product_views.xml',

        'views/res_partner_views.xml',

        'views/res_partner_bank_views.xml',

        'views/uom_uom_views.xml',

        'views/account_group_views.xml',

        'views/budget_analytic_views.xml',

        'views/mrp_bom_views.xml',

        'views/mrp_production_views.xml',

        'views/stock_picking_views.xml',

        'views/stock_scrap_views.xml',

        'views/stock_quant_views.xml',

        'views/approval_request_views.xml',

        'views/project_project_views.xml',

        'views/project_task_views.xml',

        'views/crm_lead_views.xml',

        'views/sign_request_views.xml',

        'views/menu_views.xml',

        'views/dynamic_approval_escalate_wizard_views.xml',

        'views/dynamic_approval_delegate_wizard_views.xml',

        'views/dynamic_approval_reject_wizard_views.xml',

        'views/dynamic_approval_changes_wizard_views.xml',

    ],

    'assets': {

        'web.assets_backend': [

            'dynamic_approval_workflow/static/src/js/**/*.js',

            'dynamic_approval_workflow/static/src/xml/**/*.xml',

            'dynamic_approval_workflow/static/src/scss/**/*.scss',

        ],

    },

    'installable': True,

    'application': True,

    'auto_install': False,

}

