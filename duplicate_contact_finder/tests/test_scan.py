# -*- coding: utf-8 -*-
"""The scan over real contacts."""

from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged("post_install", "-at_install")
class TestScan(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.model = cls.env["tx.duplicate.scan"]

    def _partner(self, **values):
        values.setdefault("name", "TX Contact")
        return self.env["res.partner"].create(values)

    def _scan(self, **values):
        scan = self.model.create(values)
        scan.scan()
        return scan

    def _group_for(self, scan, partner):
        return scan.group_ids.filtered(lambda g: partner in g.partner_ids)

    def test_two_contacts_with_the_same_email_are_grouped(self):
        a = self._partner(name="Bluewater", email="Hello@Bluewater.com")
        b = self._partner(name="Bluewater Ltd", email="hello@bluewater.com ")
        scan = self._scan(match_email=True, match_phone=False, match_vat=False)
        group = self._group_for(scan, a)
        self.assertTrue(group)
        self.assertIn(b, group.partner_ids)
        self.assertEqual(group.criterion, "email")

    def test_the_same_number_written_two_ways_is_grouped(self):
        a = self._partner(name="Ada", phone="+1 (555) 010-0000")
        b = self._partner(name="Ada Rivers", phone="5550100000")
        scan = self._scan(match_email=False, match_phone=True, match_vat=False)
        self.assertTrue(self._group_for(scan, a).partner_ids >= (a | b))

    def test_contacts_with_nothing_in_common_are_not_grouped(self):
        a = self._partner(name="Solo One", email="one@example.com")
        self._partner(name="Solo Two", email="two@example.com")
        scan = self._scan()
        self.assertFalse(self._group_for(scan, a))

    def test_a_pair_matching_twice_is_reported_once(self):
        a = self._partner(name="Twice", email="twice@example.com",
                          phone="+1 555 010 0002")
        self._partner(name="Twice Again", email="TWICE@example.com",
                      phone="5550100002")
        scan = self._scan(match_email=True, match_phone=True)
        # The same pair matches on email and on phone; one row, not two.
        self.assertEqual(len(self._group_for(scan, a)), 1)

    def test_the_oldest_record_is_offered_as_the_one_to_keep(self):
        a = self._partner(name="First", email="keep@example.com")
        b = self._partner(name="Second", email="keep@example.com")
        scan = self._scan()
        group = self._group_for(scan, a)
        self.assertEqual(group.kept_id, a)
        self.assertLess(a.id, b.id)

    def test_child_contacts_are_excluded_unless_asked_for(self):
        parent = self._partner(name="Head Office", email="hq@example.com",
                               is_company=True)
        self._partner(name="Branch", email="hq@example.com",
                      parent_id=parent.id)
        # A child repeating its parent's email is normal, not a duplicate.
        self.assertFalse(self._group_for(self._scan(), parent))
        self.assertTrue(self._group_for(
            self._scan(include_children=True), parent))

    def test_archived_contacts_are_excluded_unless_asked_for(self):
        a = self._partner(name="Live", email="arch@example.com")
        gone = self._partner(name="Archived", email="arch@example.com")
        gone.active = False
        self.assertFalse(self._group_for(self._scan(), a))
        self.assertTrue(self._group_for(
            self._scan(include_archived=True), a))

    def test_companies_only_ignores_individuals(self):
        person = self._partner(name="A Person", email="both@example.com",
                               is_company=False)
        self._partner(name="A Person Too", email="both@example.com",
                      is_company=False)
        self.assertTrue(self._group_for(self._scan(), person))
        self.assertFalse(self._group_for(
            self._scan(companies_only=True), person))

    def test_name_matching_is_off_by_default(self):
        a = self._partner(name="John Smith")
        self._partner(name="John Smith")
        # Two different people really are called John Smith.
        self.assertFalse(self._group_for(self._scan(), a))
        self.assertTrue(self._group_for(self._scan(match_name=True), a))

    def test_the_totals_count_what_a_merge_would_remove(self):
        for _unused in range(3):
            self._partner(name="Triplet", email="trip@example.com")
        scan = self._scan()
        group = scan.group_ids.filtered(
            lambda g: g.matched_on == "trip@example.com")
        self.assertEqual(group.partner_count, 3)
        # Three records collapse to one, so two disappear.
        self.assertGreaterEqual(scan.duplicate_count, 2)

    def test_a_rescan_replaces_the_previous_groups(self):
        self._partner(name="Re One", email="re@example.com")
        self._partner(name="Re Two", email="re@example.com")
        scan = self._scan()
        first = scan.group_ids.ids
        scan.scan()
        self.assertFalse(set(first) & set(scan.group_ids.ids))

    def test_the_scan_never_edits_a_contact(self):
        a = self._partner(name="Untouched", email="Untouched@Example.com",
                          phone="+1 555 010 0003")
        self._partner(name="Untouched Two", email="untouched@example.com")
        before = (a.name, a.email, a.phone, a.active)
        self._scan()
        a.invalidate_recordset()
        # Finding duplicates must never be the same action as changing them.
        self.assertEqual((a.name, a.email, a.phone, a.active), before)

    def test_opening_a_group_lists_exactly_its_contacts(self):
        a = self._partner(name="Open One", email="open@example.com")
        b = self._partner(name="Open Two", email="open@example.com")
        scan = self._scan()
        action = self._group_for(scan, a).action_open_contacts()
        self.assertEqual(action["res_model"], "res.partner")
        self.assertEqual(sorted(action["domain"][0][2]), sorted((a | b).ids))
