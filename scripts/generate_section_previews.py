#!/usr/bin/env python3
"""Generate isolated visual QA previews for all 22 sections and 3 hook styles."""
from __future__ import annotations

import json
import os
import random
import shutil
import tempfile
from pathlib import Path

import chess
import chess.engine
from PIL import Image

from generate_daily import (
    SECTION_DEFS, HOOK_BANK, HOOK_STYLES, collect_candidates,
    candidate_quality_score, engine_verify, render_board, render_solution_reveal, render_reel, validate_hook_bank,
    ENGINE_PATH, DEPTH,
)

OUT = Path(os.getenv("PREVIEW_OUTPUT_DIR", "preview-public"))
REEL_OUT = Path(os.getenv("REEL_OUTPUT_DIR", "reels-22"))
EXPECTED_SECTIONS = 22


def select_verified_positions(engine):
    pools = collect_candidates()
    chosen = []
    used_ids, used_positions, used_solutions = set(), set(), set()

    for group, definitions in SECTION_DEFS.items():
        for section_id, section_title, matcher in definitions:
            candidates = list(pools.get(section_id, []))
            seed = random.Random("onlinemania-section-preview-" + section_id)
            candidates.sort(
                key=lambda p: (candidate_quality_score(p), seed.random()),
                reverse=True,
            )
            accepted = None
            for candidate in candidates:
                if (
                    candidate["id"] in used_ids
                    or candidate["position_sig"] in used_positions
                    or candidate["solution_sig"] in used_solutions
                ):
                    continue
                if not matcher(candidate):
                    continue
                ok, note = engine_verify(candidate, engine)
                if not ok:
                    continue
                accepted = dict(candidate)
                accepted.update({
                    "section_id": section_id,
                    "section_title": section_title,
                    "main_group": group,
                    "engine_verification": note,
                })
                break
            if accepted is None:
                raise RuntimeError(
                    f"No unique Stockfish-verified puzzle found for {group}/{section_id}; "
                    f"refusing to mark the visual QA set complete."
                )
            chosen.append(accepted)
            used_ids.add(accepted["id"])
            used_positions.add(accepted["position_sig"])
            used_solutions.add(accepted["solution_sig"])
            print(
                f"PASS {group}/{section_id}: {accepted['id']} — "
                f"{accepted['engine_verification']}",
                flush=True,
            )
    return chosen


def main():
    if not validate_hook_bank():
        raise RuntimeError("Hook bank validation failed.")
    section_count = sum(len(items) for items in SECTION_DEFS.values())
    if section_count != EXPECTED_SECTIONS:
        raise RuntimeError(f"Expected {EXPECTED_SECTIONS} sections, found {section_count}.")
    if set(HOOK_STYLES) != {"secret", "frustration", "never_ever"}:
        raise RuntimeError(f"Unexpected hook styles: {HOOK_STYLES}")
    if set(HOOK_BANK) != {
        section_id
        for definitions in SECTION_DEFS.values()
        for section_id, _, _ in definitions
    }:
        raise RuntimeError("Hook bank does not cover every subsection.")

    OUT.mkdir(parents=True, exist_ok=True)
    REEL_OUT.mkdir(parents=True, exist_ok=True)
    for old_file in OUT.glob("*.png"):
        old_file.unlink()
    for old_file in REEL_OUT.glob("*.mp4"):
        old_file.unlink()

    engine = chess.engine.SimpleEngine.popen_uci(os.getenv("STOCKFISH_PATH", ENGINE_PATH).split())
    try:
        engine.configure({"Hash": 256})
        engine_name = engine.id.get("name", "Stockfish")
        positions = select_verified_positions(engine)
    finally:
        engine.quit()

    manifest = {
        "project": "ONLINEMANIA INSTAGRAM",
        "purpose": "standalone 22-section solution reveal pack; separate from the legacy three-daily-puzzle pack",
        "sections_expected": EXPECTED_SECTIONS,
        "hook_styles": list(HOOK_STYLES),
        "images_expected": EXPECTED_SECTIONS * len(HOOK_STYLES),
        "solution_reveals_expected": EXPECTED_SECTIONS,
        "legacy_three_puzzle_pack_included": False,
        "engine": engine_name,
        "engine_depth": DEPTH,
        "sections": [],
    }

    for puzzle in positions:
        section_entry = {
            "section_id": puzzle["section_id"],
            "section_title": puzzle["section_title"],
            "group": puzzle["main_group"],
            "puzzle_id": puzzle["id"],
            "engine_verification": puzzle["engine_verification"],
            "previews": [],
        }
        first_preview = None
        for style in HOOK_STYLES:
            puzzle_for_render = dict(puzzle, hook_style=style)
            output = OUT / f'{puzzle["section_id"]}__{style}.png'
            render_board(puzzle_for_render, puzzle["section_title"], output)
            with Image.open(output) as im:
                if im.size != (1080, 1920):
                    raise RuntimeError(f"{output.name}: expected 1080x1920, got {im.size}")
                im.verify()
            first_preview = first_preview or output
            section_entry["previews"].append(output.name)

        # Exercise the full answer-reveal renderer for every verified position,
        # but keep answer-bearing reveal images out of the public preview artifact.
        # Keep answer-bearing reveal images in a separate private QA directory.
        # This directory is uploaded as a distinct private GitHub artifact, never mixed
        # into the public challenge-preview artifact.
        private_reveal_dir = Path(os.getenv("SOLUTION_REVEAL_OUTPUT_DIR", "solution-reveals-22"))
        private_reveal_dir.mkdir(parents=True, exist_ok=True)
        reveal_path = private_reveal_dir / f'{puzzle["section_id"]}__solution_reveal.png'
        render_solution_reveal(puzzle, first_preview, reveal_path)
        with Image.open(reveal_path) as reveal:
            if reveal.size != (1080, 1920):
                raise RuntimeError(
                    f"{reveal_path.name}: expected 1080x1920, got {reveal.size}"
                )
            reveal.verify()
        section_entry["solution_reveal_qa"] = "PASS · private reveal image rendered and integrity checked"

        # One standalone public challenge Reel per subsection; no solution moves are shown.
        reel_path = REEL_OUT / f'{puzzle["section_id"]}__challenge.mp4'
        render_reel(puzzle, first_preview, reel_path, puzzle["section_title"])
        probe = __import__("subprocess").run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height,r_frame_rate", "-of", "json", str(reel_path)],
            check=True, capture_output=True, text=True,
        )
        video_stream = json.loads(probe.stdout)["streams"][0]
        if (video_stream["width"], video_stream["height"], video_stream["r_frame_rate"]) != (1080, 1920, "24/1"):
            raise RuntimeError(f"Reel format QA failed for {reel_path.name}: {video_stream}")
        section_entry["challenge_reel"] = reel_path.name
        manifest["sections"].append(section_entry)

    images = sorted(OUT.glob("*.png"))
    expected_images = EXPECTED_SECTIONS * len(HOOK_STYLES)
    if len(images) != expected_images:
        raise RuntimeError(f"Expected {expected_images} PNGs, found {len(images)}")
    if len(manifest["sections"]) != EXPECTED_SECTIONS:
        raise RuntimeError("Manifest does not contain all 22 sections.")
    reels = sorted(REEL_OUT.glob("*.mp4"))
    if len(reels) != EXPECTED_SECTIONS:
        raise RuntimeError(f"Expected {EXPECTED_SECTIONS} challenge Reels, found {len(reels)}")
    manifest_path = OUT / "PREVIEW_QA_MANIFEST.json"
    manifest_json = json.dumps(manifest, indent=2) + "\n"
    # Validate the exact bytes before packaging; malformed JSON must fail the preview job.
    json.loads(manifest_json)
    manifest_path.write_text(manifest_json, encoding="utf-8")
    print(
        f"SUCCESS: {EXPECTED_SECTIONS} unique Stockfish-verified positions × "
        f"{len(HOOK_STYLES)} hook styles = {len(images)} valid 1080x1920 PNG previews.",
        flush=True,
    )


if __name__ == "__main__":
    main()
