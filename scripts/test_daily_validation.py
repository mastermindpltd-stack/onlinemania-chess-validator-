#!/usr/bin/env python3
"""Focused semantic regression tests for daily puzzle category selection."""
import unittest

import chess
from generate_daily import validate_selected_categories, explain_king_pawn_zugzwang


def sample(themes):
    themes = set(themes)
    mate_tags = [t for t in themes if t.startswith("mateIn") and t[6:].isdigit()]
    mate_length = int(mate_tags[0][6:]) if mate_tags else 2
    is_mate = bool(themes & ({
        "mateIn1", "mateIn2", "mateIn3", "mateIn4",
        "smotheredMate", "backRankMate", "arabianMate", "hookMate",
        "bodenMate", "doubleBishopMate", "anastasiaMate", "dovetailMate",
        "killBoxMate", "cornerMate", "operaMate",
    }))
    return {
        "themes": sorted(themes),
        "is_mate": is_mate,
        "moves_uci": ["test"] * (2 * mate_length - 1),
    }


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
        with self.assertRaisesRegex(RuntimeError, "verified checkmate in 1–3"):
            validate_selected_categories(self.selected(category3={"fork", "pin"}))

    def test_special_mate_theme_is_valid(self):
        self.assertTrue(validate_selected_categories(
            self.selected(category3={"smotheredMate"})
        ))

    def test_mate_in_four_is_rejected_from_trick_mate(self):
        with self.assertRaisesRegex(RuntimeError, "verified checkmate in 1–3"):
            validate_selected_categories(
                self.selected(category3={"operaMate", "mateIn4"})
            )

    def test_short_special_mate_theme_is_valid(self):
        self.assertTrue(validate_selected_categories(
            self.selected(category3={"smotheredMate"})
        ))

    def test_long_special_mate_line_is_rejected_without_length_tag(self):
        selected = self.selected(category3={"operaMate"})
        selected[2]["moves_uci"] = ["test"] * 7
        with self.assertRaisesRegex(RuntimeError, "verified checkmate in 1–3"):
            validate_selected_categories(selected)

    def test_mate_in_two_sacrifice_requires_both_tags(self):
        with self.assertRaisesRegex(RuntimeError, "mateIn2 and sacrifice"):
            validate_selected_categories(self.selected(category1={"mateIn2"}))


    def test_king_pawn_zugzwang_explains_the_actual_pawn_win(self):
        board = chess.Board("8/7p/6p1/8/4k1PK/7P/8/8 b - - 5 54")
        sans = ["Kf4", "g5", "Kf5", "Kg3", "Kxg5"]
        moves = [chess.Move.from_uci(x) for x in
                 ["e4f4", "g4g5", "f4f5", "h4g3", "f5g5"]]
        explanation = explain_king_pawn_zugzwang(board, moves, sans)
        self.assertIn("g4-pawn", explanation)
        self.assertIn("attacks it on g5", explanation)
        self.assertIn("wins it", explanation)

    def test_king_pawn_zugzwang_does_not_guess_without_pawn_capture(self):
        board = chess.Board()
        moves = [chess.Move.from_uci(x) for x in ["e2e4", "e7e5"]]
        self.assertIsNone(explain_king_pawn_zugzwang(board, moves, ["e4", "e5"]))

    def test_wrong_number_of_categories_fails(self):
        with self.assertRaisesRegex(RuntimeError, "Expected 4"):
            validate_selected_categories(self.selected()[:3])


if __name__ == "__main__":
    unittest.main()
