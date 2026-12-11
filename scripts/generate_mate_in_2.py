#!/usr/bin/env python3
"""Independent 30-day Mate-in-2 challenge pack. Reuses the existing Stockfish verifier and renderers."""
from __future__ import annotations
import csv, io, json, os, random, zipfile
from datetime import datetime, timezone
from pathlib import Path

import chess
import chess.engine
import zstandard as zstd
from generate_daily import ROOT, DB, ENGINE_PATH, DEPTH, parse_row, engine_verify, render_board, render_solution_reveal, render_reel

OUT = Path(os.getenv("MATE2_OUTPUT_DIR", "dist/mate-in-2"))
LEDGER = ROOT / "data" / "mate_in_2_used.json"
POOL_LIMIT = 500

def load_ledger():
    if LEDGER.exists():
        try:
            data = json.loads(LEDGER.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {"schema_version": 1, "used_ids": [], "used_positions": [], "used_solutions": [], "days": []}

def collect_candidates(ledger):
    if not DB.exists():
        raise RuntimeError(f"Lichess puzzle database not found: {DB}")
    used_ids = set(ledger.get("used_ids", []))
    used_positions = set(ledger.get("used_positions", []))
    used_solutions = set(ledger.get("used_solutions", []))
    pool = []
    seen = 0
    rng = random.Random(datetime.now(timezone.utc).strftime("%Y-%m-%d") + "-mate-in-2")
    with DB.open("rb") as raw:
        with zstd.ZstdDecompressor().stream_reader(raw) as reader:
            rows = csv.DictReader(io.TextIOWrapper(reader, encoding="utf-8", newline=""))
            for row in rows:
                themes = set((row.get("Themes") or "").split())
                if "mateIn2" not in themes:
                    continue
                if int(row.get("Popularity") or 0) < 60 or int(row.get("NbPlays") or 0) < 50:
                    continue
                rating = int(row.get("Rating") or 0)
                if not 900 <= rating <= 2600:
                    continue
                p = parse_row(row)
                if not p or p["id"] in used_ids or len(p["moves_uci"]) != 3 or not p["is_mate"]:
                    continue
                pos_sig = __import__("hashlib").sha256(p["fen"].encode()).hexdigest()
                sol_sig = __import__("hashlib").sha256((p["fen"] + "|" + " ".join(p["moves_uci"])).encode()).hexdigest()
                if pos_sig in used_positions or sol_sig in used_solutions:
                    continue
                p["position_sig"], p["solution_sig"] = pos_sig, sol_sig
                seen += 1
                if len(pool) < POOL_LIMIT:
                    pool.append(p)
                else:
                    j = rng.randrange(seen)
                    if j < POOL_LIMIT:
                        pool[j] = p
    if not pool:
        raise RuntimeError("No unused Lichess mateIn2 candidates found.")
    rng.shuffle(pool)
    return pool

def main():
    ledger = load_ledger()
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    existing_today = next((x for x in ledger.get("days", []) if x.get("date") == today), None)
    if existing_today:
        # A duplicate workflow dispatch on the same day reuses the already-published pack.
        published = ROOT / "downloads" / "mate-in-2" / "latest.zip"
        if not published.is_file():
            raise RuntimeError("Today's Mate-in-2 entry exists but the published ZIP is missing.")
        OUT.mkdir(parents=True, exist_ok=True)
        reuse = OUT / f"ONLINEMANIA_MATE_IN_2_DAY_{int(existing_today['day']):02d}_{today}.zip"
        import shutil
        shutil.copy2(published, reuse)
        print(f"REUSED existing daily Mate-in-2 pack: {reuse}")
        return
    if len(ledger.get("days", [])) >= 30:
        raise RuntimeError("The 30-day Mate-in-2 series is complete.")
    candidates = collect_candidates(ledger)
    engine = chess.engine.SimpleEngine.popen_uci(os.getenv("STOCKFISH_PATH", ENGINE_PATH).split())
    selected = None
    try:
        engine.configure({"Hash": 256})
        engine_name = engine.id.get("name", "Stockfish")
        for p in candidates:
            ok, note = engine_verify(p, engine)
            if ok:
                p["engine_verification"] = note
                selected = p
                break
        if selected is None:
            raise RuntimeError("No mate-in-2 candidate passed strict Stockfish verification; refusing to publish.")
    finally:
        engine.quit()

    day_no = len(ledger.get("days", [])) + 1
    folder = OUT / f"DAY_{day_no:02d}"
    folder.mkdir(parents=True, exist_ok=True)
    puzzle_png = folder / "challenge.png"
    solution_png = folder / "solution_reveal.png"
    reel_mp4 = folder / "mate_in_2_reel.mp4"
    render_board(selected, "MATE IN 2 — COMMENT CHALLENGE", puzzle_png)
    render_solution_reveal(selected, puzzle_png, solution_png)
    render_reel(selected, puzzle_png, reel_mp4, "01_CHECKMATE")

    caption = (
        "♟ MATE IN 2 — CAN YOU FIND IT?\n\n"
        "White to move. Find the forced checkmate in two moves.\n"
        "⏳ Pause the Reel and calculate before the reveal.\n"
        "👇 Comment your first move — no spoilers in the comments!\n\n"
        "Tag a friend who thinks they can solve it faster.\n"
        "Follow @maniachessindia for the next daily challenge.\n\n"
        "#OnlinemaniaChessAcademy #MateIn2 #ChessPuzzle #ChessChallenge #ChessTactics #IndianChess #ChessReels"
    )
    answer = (
        "PRIVATE ANSWER — DO NOT PUBLISH WITH THE CHALLENGE\n\n"
        f"Series day: {day_no}\nPuzzle ID: {selected['id']}\n"
        f"FEN: {selected['fen']}\n"
        f"Setup move UCI: {selected['setup_uci']}\n"
        f"Solution UCI: {' '.join(selected['moves_uci'])}\n"
        f"Solution SAN: {' '.join(selected['moves_san'])}\n"
        f"Themes: {' '.join(selected['themes'])}\nRating: {selected['rating']}\n"
        f"Verification: {selected['engine_verification']}\n"
    )
    (folder / "caption.txt").write_text(caption, encoding="utf-8")
    (folder / "answer.txt").write_text(answer, encoding="utf-8")
    (folder / "source.txt").write_text(
        "Source: Official Lichess open puzzle database (CC0)\n"
        f"Puzzle ID: {selected['id']}\nGame: {selected['game_url']}\n"
        f"Engine: {engine_name}\nVerification: {selected['engine_verification']}\n",
        encoding="utf-8"
    )
    zip_path = OUT / f"ONLINEMANIA_MATE_IN_2_DAY_{day_no:02d}_{today}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for name in ("challenge.png", "solution_reveal.png", "mate_in_2_reel.mp4", "caption.txt", "answer.txt", "source.txt"):
            zf.write(folder / name, f"DAY_{day_no:02d}/{name}")
    for key, value in (("used_ids", selected["id"]), ("used_positions", selected["position_sig"]), ("used_solutions", selected["solution_sig"])):
        ledger.setdefault(key, []).append(value)
        ledger[key] = ledger[key][-50000:]
    ledger.setdefault("days", []).append({"day": day_no, "date": today, "puzzle_id": selected["id"], "zip": zip_path.name})
    ledger["last_generated_utc"] = datetime.now(timezone.utc).isoformat()
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    LEDGER.write_text(json.dumps(ledger, indent=2) + "\n", encoding="utf-8")
    latest = ROOT / "downloads" / "mate-in-2"
    latest.mkdir(parents=True, exist_ok=True)
    import shutil
    shutil.copy2(zip_path, latest / "latest.zip")
    (latest / "latest.json").write_text(json.dumps({"day": day_no, "date": today, "file": "latest.zip", "puzzle_id": selected["id"]}, indent=2) + "\n", encoding="utf-8")
    print(f"SUCCESS DAY {day_no:02d}: {selected['id']} | {selected['engine_verification']} | {zip_path} ({zip_path.stat().st_size} bytes)")

if __name__ == "__main__":
    main()
