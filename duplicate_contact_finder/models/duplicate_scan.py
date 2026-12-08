# -*- coding: utf-8 -*-
"""Find the duplicate contacts a database already has.

Duplicates arrive because the same person is entered twice with a different
spelling, a formatted phone number or a differently cased email. Once they
exist, the orders, invoices and follow-ups scatter across two records and
nobody notices until a customer asks why they got two statements.

Matching is done on a normalised copy of each identifier rather than the raw
value, because that is the only way "Bob@Example.COM ", "bob@example.com" and
"+1 (555) 010-0000" versus "5550100000" come out equal. Nothing here merges:
Odoo already ships a merge wizard that knows how to move the history, and a
merge is a decision a person should make while looking at both records.
"""

import logging
import re
import unicodedata

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)

# Punctuation and spacing carry no identity, and neither does a leading zero or
# an international prefix once the rest of the digits match.
_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_NON_DIGIT = re.compile(r"\D+")

# Enough trailing digits to identify a phone number without matching every
# short extension against every other.
PHONE_SIGNIFICANT_DIGITS = 9

# Words that say what a company is, not which company it is.
COMPANY_NOISE = {
    "ltd", "limited", "llc", "inc", "incorporated", "corp", "corporation",
    "co", "company", "gmbh", "bv", "nv", "sa", "sarl", "srl", "spa", "ag",
    "plc", "pty", "pvt", "private", "the", "and", "of",
}

CRITERIA = [
    ("email", "Email"),
    ("phone", "Phone Or Mobile"),
    ("vat", "Tax ID"),
    ("name", "Name"),
]


def normalize_email(value):
    """Lower-cased and trimmed. Case never distinguishes two mailboxes here."""
    return (value or "").strip().lower() or False


def normalize_phone(value):
    """The significant trailing digits of a phone number.

    Comparing the tail rather than the whole string is what makes a number
    stored with a country code equal to the same number stored without one.
    """
    digits = _NON_DIGIT.sub("", value or "")
    if len(digits) < 6:
        return False
    return digits[-PHONE_SIGNIFICANT_DIGITS:]


def normalize_vat(value):
    """Letters and digits only, upper-cased. Formatting differs by country."""
    cleaned = _NON_ALNUM.sub("", (value or "").lower())
    return cleaned.upper() or False


def normalize_name(value):
    """A name reduced to the words that identify it.

    Accents are folded, punctuation dropped, legal-form words removed and the
    rest sorted, so "Acme Ltd.", "ACME LIMITED" and "Ltd Acme" agree.
    """
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    words = [w for w in _NON_ALNUM.sub(" ", text.lower()).split()
             if w and w not in COMPANY_NOISE]
    return " ".join(sorted(words)) or False


class DuplicateGroup(models.TransientModel):
    _name = "tx.duplicate.group"
    _description = "Duplicate Contact Group"
    _order = "partner_count desc, id"
    _rec_name = "matched_on"

    scan_id = fields.Many2one("tx.duplicate.scan", ondelete="cascade",
                              index=True)
    criterion = fields.Selection(CRITERIA, required=True, readonly=True)
    matched_on = fields.Char(
        required=True, readonly=True,
        help="The normalised value the contacts in this group share.")
    partner_ids = fields.Many2many("res.partner", string="Contacts",
                                   readonly=True)
    partner_count = fields.Integer(readonly=True)
    kept_id = fields.Many2one(
        "res.partner", string="Oldest", readonly=True,
        help="The earliest record in the group - usually the one to keep, "
             "because the history is most likely attached to it.")

    def action_open_contacts(self):
        """List exactly this group's contacts, ready for Odoo's merge wizard."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Duplicates: %s") % self.matched_on,
            "res_model": "res.partner",
            "view_mode": "tree,form",
            "domain": [("id", "in", self.partner_ids.ids)],
            "context": {"create": False},
        }


class DuplicateScan(models.TransientModel):
    _name = "tx.duplicate.scan"
    _description = "Duplicate Contact Scan"

    match_email = fields.Boolean("Match On Email", default=True)
    match_phone = fields.Boolean("Match On Phone Or Mobile", default=True)
    match_vat = fields.Boolean("Match On Tax ID", default=True)
    match_name = fields.Boolean(
        "Match On Name", default=False,
        help="Names collide honestly - two different people really are called "
             "John Smith - so this is off by default and best used to review "
             "companies rather than individuals.")

    include_archived = fields.Boolean("Include Archived", default=False)
    companies_only = fields.Boolean(
        "Companies Only", default=False,
        help="Restrict to records flagged as a company.")
    include_children = fields.Boolean(
        "Include Child Contacts", default=False,
        help="Child addresses and contact people usually repeat their "
             "parent's phone and email on purpose, so they are excluded "
             "unless you are looking for them.")

    group_ids = fields.One2many("tx.duplicate.group", "scan_id", readonly=True)
    scanned_on = fields.Datetime(readonly=True)
    group_count = fields.Integer(compute="_compute_totals")
    duplicate_count = fields.Integer(
        compute="_compute_totals",
        help="Contacts that would disappear if every group were merged down "
             "to one record.")

    @api.depends("group_ids", "group_ids.partner_count")
    def _compute_totals(self):
        for scan in self:
            scan.group_count = len(scan.group_ids)
            scan.duplicate_count = sum(
                max(0, count - 1) for count in
                scan.group_ids.mapped("partner_count"))

    # ------------------------------------------------------------------
    # matching
    # ------------------------------------------------------------------
    def _partner_domain(self):
        self.ensure_one()
        domain = []
        if self.companies_only:
            domain.append(("is_company", "=", True))
        if not self.include_children:
            domain.append(("parent_id", "=", False))
        if self.include_archived:
            domain.append(("active", "in", (True, False)))
        return domain

    @api.model
    def _keys_for(self, partner, criterion):
        """Normalised values of ``partner`` for one criterion.

        Phone returns up to two keys because a contact can be reached on either
        number and either may be the one duplicated.
        """
        if criterion == "email":
            return [k for k in [normalize_email(partner.email)] if k]
        if criterion == "phone":
            # Odoo 19 merged mobile back into phone and dropped the field, so
            # the second number only exists on 16-18.
            numbers = [partner.phone]
            if "mobile" in partner._fields:
                numbers.append(partner["mobile"])
            keys = {normalize_phone(number) for number in numbers}
            return [k for k in keys if k]
        if criterion == "vat":
            return [k for k in [normalize_vat(partner.vat)] if k]
        if criterion == "name":
            return [k for k in [normalize_name(partner.name)] if k]
        return []

    def _active_criteria(self):
        self.ensure_one()
        return [name for name, _label in CRITERIA
                if self["match_%s" % name]]

    def _group_partners(self, partners, criterion):
        """Map every normalised value to the partners carrying it."""
        buckets = {}
        for partner in partners:
            for key in self._keys_for(partner, criterion):
                buckets.setdefault(key, self.env["res.partner"])
                buckets[key] |= partner
        return {k: v for k, v in buckets.items() if len(v) > 1}

    # ------------------------------------------------------------------
    # the scan
    # ------------------------------------------------------------------
    def scan(self):
        """Build the duplicate groups. Reads only; no contact is changed."""
        self.ensure_one()
        self.group_ids.unlink()
        partners = self.env["res.partner"].search(self._partner_domain())
        seen = set()
        values = []
        for criterion in self._active_criteria():
            for key, matched in self._group_partners(partners, criterion).items():
                # The same pair can match on email and on phone; report it
                # once, under the first criterion that found it.
                identity = tuple(sorted(matched.ids))
                if identity in seen:
                    continue
                seen.add(identity)
                values.append({
                    "scan_id": self.id,
                    "criterion": criterion,
                    "matched_on": key,
                    "partner_ids": [(6, 0, matched.ids)],
                    "partner_count": len(matched),
                    "kept_id": min(matched.ids),
                })
        self.env["tx.duplicate.group"].create(values)
        self.scanned_on = fields.Datetime.now()
        return True

    def action_scan(self):
        self.ensure_one()
        self.scan()
        return {"type": "ir.actions.act_window", "res_model": self._name,
                "res_id": self.id, "view_mode": "form", "target": "current"}

    @api.model
    def action_open(self):
        """Menu entry: a scan with the defaults already run."""
        scan = self.create({})
        scan.scan()
        return {"type": "ir.actions.act_window", "res_model": self._name,
                "res_id": scan.id, "view_mode": "form", "target": "current",
                "name": _("Duplicate Contacts")}
