"""Regression tests for the 22-subsection daily puzzle rotation contract."""
from generate_daily import SECTION_DEFS, validate_selected_categories


def run():
    expected = {"MATE": 6, "TACTICAL": 10, "ENDGAME": 6}
    counts = {group: len(items) for group, items in SECTION_DEFS.items()}
    assert counts == expected, f"Unexpected subsection counts: {counts}"

    ids = [sid for items in SECTION_DEFS.values() for sid, _, _ in items]
    assert len(ids) == 22, f"Expected 22 subsection IDs, got {len(ids)}"
    assert len(set(ids)) == 22, "Subsection IDs must be unique"
    assert all(callable(matcher) for items in SECTION_DEFS.values()
               for _, _, matcher in items), "Every subsection needs a matcher"

    sample = [
        {"id": "mate-contract", "section_id": "mate_in_2",
         "themes": ["mateIn2"], "is_mate": True,
         "engine_verification": {"engine": "Stockfish"}},
        {"id": "fork-contract", "section_id": "fork",
         "themes": ["fork"], "is_mate": False,
         "engine_verification": {"engine": "Stockfish"}},
        {"id": "rook-endgame-contract", "section_id": "rook_endgame",
         "themes": ["rookEndgame"], "is_mate": False,
         "engine_verification": {"engine": "Stockfish"}},
    ]
    assert validate_selected_categories(sample) is True

    invalid_cases = []
    wrong_section = [dict(p) for p in sample]
    wrong_section[1] = {**wrong_section[1], "section_id": "pin"}
    invalid_cases.append(("wrong subsection matcher", wrong_section))

    missing_engine = [dict(p) for p in sample]
    missing_engine[2] = {**missing_engine[2], "engine_verification": None}
    invalid_cases.append(("missing Stockfish verification", missing_engine))

    missing_category = [dict(p) for p in sample[:2]]
    invalid_cases.append(("not exactly three categories", missing_category))

    for label, candidate in invalid_cases:
        try:
            validate_selected_categories(candidate)
        except (RuntimeError, KeyError):
            pass
        else:
            raise AssertionError(f"Invalid selection was accepted: {label}")

    print("PASS: 6 MATE / 10 TACTICAL / 6 ENDGAME = 22 unique subsections")
    print("PASS: every subsection has a registered callable matcher")
    print("PASS: one verified puzzle from each main category is accepted")
    print("PASS: wrong subsection, missing Stockfish record, and wrong count rejected")


if __name__ == "__main__":
    run()
