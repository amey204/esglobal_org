{
    'name': "Duplicate Contact Finder",
    'summary': "Find the duplicate contacts already in your database by email, phone, tax ID or name, ignoring case, spacing and formatting.",
    'description': """
Contact databases accumulate duplicates because the same customer is entered twice with a different spelling, a formatted phone number or a differently cased email address. Nobody notices at the time. It surfaces later, when the orders and invoices for one customer have scattered across two records, a statement goes out twice, or a salesperson calls someone a colleague spoke to last week.

Finding them by eye does not work, because the two records rarely look alike. This module compares a normalised copy of each identifier instead of the raw value. Emails are matched with case and padding removed. Phone numbers are matched on their significant trailing digits, so a number stored with a country code equals the same number stored without one, and numbers too short to identify anybody are skipped rather than matching every extension against every other. Tax IDs are stripped of punctuation, which differs by country. Names have their accents folded, their punctuation dropped, legal-form words like Ltd, GmbH and Inc removed, and the remaining words sorted, so Acme Ltd, ACME LIMITED and Ltd Acme come out equal.

You choose which identifiers count. Email, phone and tax ID are on by default; name matching is off, because two different people really are called John Smith, and it is most useful for reviewing companies. Child addresses and contact people are excluded by default too, since repeating the parent's phone and email is what they are for. A pair that matches on more than one identifier is reported once rather than several times, and each group offers the oldest record as the one to keep, because the history is most likely attached to it.

This module finds; it does not merge. Odoo already ships a merge action that knows how to move orders, invoices and messages onto the record you keep, and every group opens straight into a contact list ready for it. Merging is a judgement made while looking at both records, so nothing here is automatic and no contact is ever edited.

Key features:
  * Matching on email, phone or mobile, tax ID and name, each switchable
  * Normalised comparison so case, spacing, punctuation and country codes do not hide a duplicate
  * Phone numbers matched on significant digits, with numbers too short to identify anybody skipped
  * Company names compared with legal-form words and accents removed, and word order ignored
  * A pair matching on several identifiers reported once, not repeatedly
  * The oldest record in each group offered as the one to keep
  * Child contacts and archived records excluded by default, included on request
  * Companies-only mode for reviewing an account list
  * A count of how many records would disappear if every group were merged
  * Each group opens into a contact list ready for Odoo's own merge action
  * Read-only: no contact is created, edited, merged or archived
""",
    'version': '19.0.1.0.2',
    'category': 'Sales/CRM',
    'author': 'Esglobal',
    'maintainer': '',
    'website': '',
    'license': 'LGPL-3',
    'depends': ['contacts'],
    'data': [
        'security/ir.model.access.csv',
        'views/duplicate_scan_views.xml',
    ],
    'installable': True,
    'application': False,
    'images': ['static/description/banner.png'],
}
