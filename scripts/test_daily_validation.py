#!/usr/bin/env python3
"""Focused semantic regression tests for daily puzzle category selection."""
import unittest

from generate_daily import validate_selected_categories


def sample(themes):
    return {"themes": sorted(themes)}


class CategoryValidationTests(unittest.TestCase):
    def selected(self, category4=None, category3=None, category1=None):
        return [
            sample(category1 or {"mateIn2", "sacrifice"}),
            sample({"deflection"}),
            sample(category3 or {"backRankMate", "mateIn2"}),
            sample(category4 or {"onlyMove"}),
        ]

    def test_valid_categories_pass(self):
        self.assertTrue(validate_selected_categories(self.selected()))

    def test_quiet_move_alone_is_not_only_move(self):
        with self.assertRaisesRegex(RuntimeError, "onlyMove or zugzwang"):
            validate_selected_categories(self.selected(category4={"quietMove"}))

    def test_zugzwang_is_valid(self):
        self.assertTrue(validate_selected_categories(
            self.selected(category4={"zugzwang"})
        ))

    def test_trick_mate_requires_explicit_mate_theme(self):
        with self.assertRaisesRegex(RuntimeError, "explicit checkmate theme"):
            validate_selected_categories(self.selected(category3={"fork", "pin"}))

    def test_special_mate_theme_is_valid(self):
        self.assertTrue(validate_selected_categories(
            self.selected(category3={"smotheredMate"})
        ))

    def test_mate_in_two_sacrifice_requires_both_tags(self):
        with self.assertRaisesRegex(RuntimeError, "mateIn2 and sacrifice"):
            validate_selected_categories(self.selected(category1={"mateIn2"}))

    def test_wrong_number_of_categories_fails(self):
        with self.assertRaisesRegex(RuntimeError, "Expected 4"):
            validate_selected_categories(self.selected()[:3])


if __name__ == "__main__":
    unittest.main()
