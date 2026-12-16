#!/usr/bin/env python3
"""Focused semantic regression tests for daily puzzle category selection."""
import unittest

import chess
from generate_daily import validate_selected_categories, explain_king_pawn_zugzwang, queen_sacrifice_eligible, endgame_eligible, select_hint_piece_square


def sample(themes, fen=None, moves=None):
    themes = set(themes)
    return {
        "themes": sorted(themes),
        "fen": fen or chess.STARTING_FEN,
        "moves_uci": moves or [],
        "is_mate": "mateIn2" in themes,
        "engine_verification": "Stockfish test evidence",
        "id": "TEST",
        "section_id": "mate_in_2" if "mateIn2" in themes else ("queen_sacrifice" if "sacrifice" in themes else "rook_endgame"),
    }


class CategoryValidationTests(unittest.TestCase):
    def selected(self, queen=None, endgame=None, mate=None):
        # White queen e2 can be offered on e7, where Black's rook can capture it.
        queen_fen = "4k3/4r3/8/8/8/8/4Q3/4K3 w - - 0 1"
        queen_moves = ["e2e7"]
        return [
            dict(sample(mate or {"mateIn2"}), section_id="mate_in_2"),
            dict(sample(queen or {"sacrifice"}, queen_fen, queen_moves), section_id="queen_sacrifice"),
            dict(sample(endgame or {"endgame", "rookEndgame"}), section_id="rook_endgame"),
        ]

    def test_valid_three_categories_pass(self):
        self.assertTrue(validate_selected_categories(self.selected()))

    def test_queen_sacrifice_must_be_a_queen_offer(self):
        self.assertFalse(queen_sacrifice_eligible(sample({"sacrifice"}, moves=["e2e4"])))

    def test_endgame_theme_required(self):
        self.assertFalse(endgame_eligible({"fork", "pin"}))
        self.assertTrue(endgame_eligible({"rookEndgame"}))

    def test_invalid_mate_subsection_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "does not satisfy advertised section"):
            validate_selected_categories(self.selected(mate={"mateIn1"}))

    def test_missing_endgame_category_fails(self):
        with self.assertRaisesRegex(RuntimeError, "does not satisfy advertised section"):
            validate_selected_categories(self.selected(endgame={"fork"}))

    def test_duplicate_subsection_fails(self):
        selected = self.selected()
        selected[1]["section_id"] = "mate_in_2"
        with self.assertRaises(RuntimeError):
            validate_selected_categories(selected)

    def test_missing_stockfish_evidence_fails(self):
        selected = self.selected()
        selected[0]["engine_verification"] = ""
        with self.assertRaisesRegex(RuntimeError, "no Stockfish"):
            validate_selected_categories(selected)

    def test_wrong_number_of_categories_fails(self):
        with self.assertRaisesRegex(RuntimeError, "Expected exactly 3"):
            validate_selected_categories(self.selected()[:2])


    def test_hint_marker_selects_a_friendly_piece_without_reading_solution(self):
        puzzle = {
            "fen": "4k3/8/8/8/2n5/8/4Q3/4K3 w - - 0 1",
            "puzzle_side": chess.WHITE,
            "themes": ["fork"],
            "section_id": "knight_fork",
            "moves_uci": ["e2e7"],
        }
        square = select_hint_piece_square(puzzle)
        board = chess.Board(puzzle["fen"])
        self.assertEqual(board.piece_at(square).color, chess.WHITE)
        self.assertEqual(board.piece_at(square).piece_type, chess.QUEEN)

    def test_king_pawn_zugzwang_explains_the_actual_pawn_win(self):
        from generate_daily import explain_king_pawn_zugzwang
        board = chess.Board("8/7p/6p1/8/4k1PK/7P/8/8 b - - 5 54")
        sans = ["Kf4", "g5", "Kf5", "Kg3", "Kxg5"]
        moves = [chess.Move.from_uci(x) for x in ["e4f4", "g4g5", "f4f5", "h4g3", "f5g5"]]
        explanation = explain_king_pawn_zugzwang(board, moves, sans)
        self.assertIn("g4-pawn", explanation)
        self.assertIn("attacks it on g5", explanation)
        self.assertIn("wins it", explanation)


if __name__ == "__main__":
    unittest.main()
