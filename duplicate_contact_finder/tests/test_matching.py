# -*- coding: utf-8 -*-
"""The normalisers. These are the whole product: matching is only as good as
the rule that decides two written-down values are the same thing."""

from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from ..models.duplicate_scan import (normalize_email, normalize_name,
                                     normalize_phone, normalize_vat)


@tagged("post_install", "-at_install")
class TestNormalisers(TransactionCase):

    def test_email_ignores_case_and_padding(self):
        self.assertEqual(normalize_email("  Bob@Example.COM "),
                         "bob@example.com")
        self.assertEqual(normalize_email("bob@example.com"),
                         normalize_email("BOB@EXAMPLE.COM"))

    def test_an_empty_email_is_not_a_key(self):
        for value in ("", "   ", False, None):
            self.assertFalse(normalize_email(value))

    def test_phone_ignores_formatting_and_country_code(self):
        self.assertEqual(normalize_phone("+1 (555) 010-0000"),
                         normalize_phone("555 0100000"))
        self.assertEqual(normalize_phone("00 44 20 7946 0958"),
                         normalize_phone("020 7946 0958"))

    def test_a_short_number_is_not_matched_on(self):
        # An extension would otherwise match every number ending in it.
        self.assertFalse(normalize_phone("123"))
        self.assertFalse(normalize_phone("+1-22"))

    def test_two_genuinely_different_numbers_stay_different(self):
        self.assertNotEqual(normalize_phone("+1 555 010 0000"),
                            normalize_phone("+1 555 010 0001"))

    def test_vat_ignores_punctuation_and_case(self):
        self.assertEqual(normalize_vat("be 0477.472.701"),
                         normalize_vat("BE0477472701"))
        self.assertEqual(normalize_vat("GB-123 456 789"), "GB123456789")

    def test_name_folds_accents_and_legal_forms(self):
        self.assertEqual(normalize_name("Acme Ltd."), normalize_name("ACME"))
        self.assertEqual(normalize_name("Café Marché"),
                         normalize_name("cafe marche"))
        self.assertEqual(normalize_name("The Widget Company GmbH"),
                         normalize_name("widget"))

    def test_name_is_word_order_independent(self):
        self.assertEqual(normalize_name("Acme Holdings"),
                         normalize_name("Holdings Acme"))

    def test_a_name_made_only_of_legal_words_is_not_a_key(self):
        # "Ltd" alone identifies nothing and would group every company.
        self.assertFalse(normalize_name("Ltd"))
        self.assertFalse(normalize_name("The Company"))

    def test_different_companies_do_not_collapse(self):
        self.assertNotEqual(normalize_name("Acme Ltd"),
                            normalize_name("Acme Industrial Ltd"))
