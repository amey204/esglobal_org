{
    "name": "ESGlobal Account",
    "version": "19.0.1.0.0",
    "category": "Accounting/Accounting",
    "summary": "Add an E-Promise Code to accounts",
    "license": "LGPL-3",
    'author': 'Esglobal',
    "depends": ["account", "account_reports"],
    "data": [
        "views/account_account_views.xml",
        "views/account_report_views.xml",
        "data/account_report_data.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "esglobal_account/static/src/js/account_report_filters.js",
        ],
    },
    "installable": True,
    "application": False,
}
