#!/usr/bin/env python3
"""Build three verified daily puzzle folders from the official Lichess puzzle dump."""
from __future__ import annotations
import csv, io, json, os, random, sys, hashlib, zipfile, shlex, subprocess, math, shutil
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path

import chess
import chess.engine
import zstandard as zstd
from PIL import Image, ImageDraw, ImageFont
from io import BytesIO
import cairosvg

ROOT = Path(__file__).resolve().parents[1]
DB = Path(os.getenv("PUZZLE_DB", ".cache/lichess_db_puzzle.csv.zst"))
OUT = Path(os.getenv("OUTPUT_DIR", "dist"))
LEDGER = ROOT / "data" / "used_puzzles.json"
ENGINE_PATH = os.getenv("STOCKFISH_PATH", "stockfish")
DEPTH = int(os.getenv("ENGINE_DEPTH") or "15")
POOL_PER_CATEGORY = 160
PIECE_ASSETS = ROOT / "assets" / "pieces" / "cburnett.json"
PIECE_CACHE = {}

SPECIAL_MATE_THEMES = {
    "smotheredMate", "backRankMate", "arabianMate", "hookMate", "bodenMate",
    "doubleBishopMate", "anastasiaMate", "dovetailMate", "killBoxMate",
    "cornerMate", "operaMate",
}

def queen_sacrifice_eligible(p):
    """Require a sacrifice-tagged puzzle whose first solution move is a queen offer."""
    if "sacrifice" not in set(p.get("themes") or []):
        return False
    try:
        board = chess.Board(p["fen"])
        move = chess.Move.from_uci(p["moves_uci"][0])
        piece = board.piece_at(move.from_square)
        if not piece or piece.piece_type != chess.QUEEN or move not in board.legal_moves:
            return False
        board.push(move)
        return any(reply.to_square == move.to_square and board.is_capture(reply)
                   for reply in board.legal_moves)
    except Exception:
        return False


def endgame_eligible(themes):
    return "endgame" in themes or any(t.lower().endswith("endgame") for t in themes)


CATEGORIES = [
    ("01_MATE", "Mate Puzzle", "MATE"),
    ("02_TACTICAL", "Tactical Puzzle", "TACTICAL"),
    ("03_ENDGAME", "Endgame Puzzle", "ENDGAME"),
]

def trick_mate_eligible(p):
    """Accept only verified short forced mates (mate in 1–3), never mate-in-4+."""
    themes = set(p.get("themes") or [])
    if not (themes & (SPECIAL_MATE_THEMES | {"mateIn1", "mateIn2", "mateIn3"})):
        return False
    if not p.get("is_mate"):
        return False
    length_tags = {t for t in themes if t.startswith("mateIn") and t[6:].isdigit()}
    if length_tags and not length_tags.issubset({"mateIn1", "mateIn2", "mateIn3"}):
        return False
    plies = len(p.get("moves_uci") or [])
    return 1 <= plies <= 5 and plies % 2 == 1


# The rotation contains exactly 22 named sub-sections: 6 Mate, 10 Tactical, 6 Endgame.
# Matchers use explicit Lichess themes and, where necessary, inspect the actual board/solution.
SECTION_DEFS = {
    "MATE": [
        ("mate_in_1", "Mate in 1", lambda p: "mateIn1" in p["themes"] and p["is_mate"]),
        ("mate_in_2", "Mate in 2", lambda p: "mateIn2" in p["themes"] and p["is_mate"]),
        ("mate_in_3", "Mate in 3", lambda p: "mateIn3" in p["themes"] and p["is_mate"]),
        ("smothered_mate", "Smothered Mate", lambda p: "smotheredMate" in p["themes"] and p["is_mate"]),
        ("back_rank_mate", "Back Rank Mate", lambda p: "backRankMate" in p["themes"] and p["is_mate"]),
        ("special_mate_patterns", "Special Checkmate Patterns",
         lambda p: bool((set(p["themes"]) & (SPECIAL_MATE_THEMES - {"smotheredMate", "backRankMate"})) and p["is_mate"])),
    ],
    "TACTICAL": [
        ("queen_sacrifice", "Queen Sacrifice", queen_sacrifice_eligible),
        ("rook_piece_sacrifice", "Rook / Piece Sacrifice",
         lambda p: "sacrifice" in p["themes"] and not queen_sacrifice_eligible(p)),
        ("fork", "Fork", lambda p: "fork" in p["themes"]),
        ("pin", "Pin", lambda p: "pin" in p["themes"]),
        ("skewer", "Skewer", lambda p: "skewer" in p["themes"]),
        ("discovered_attack", "Discovered Attack", lambda p: "discoveredAttack" in p["themes"]),
        ("double_check", "Double Check", lambda p: "doubleCheck" in p["themes"]),
        ("deflection_attraction", "Deflection / Attraction",
         lambda p: bool(set(p["themes"]) & {"deflection", "attraction"})),
        ("zwischenzug", "Zwischenzug", lambda p: "intermezzo" in p["themes"]),
        ("only_winning_move", "Only Winning Move / Quiet Move",
         lambda p: bool(set(p["themes"]) & {"onlyMove", "quietMove"})),
    ],
    "ENDGAME": [
        ("king_pawn_endgame", "King & Pawn Endgame",
         lambda p: bool(set(p["themes"]) & {"pawnEndgame", "kingPawnEndgame"})),
        ("rook_endgame", "Rook Endgame", lambda p: "rookEndgame" in p["themes"]),
        ("queen_endgame", "Queen Endgame", lambda p: "queenEndgame" in p["themes"]),
        ("zugzwang", "Zugzwang", lambda p: "zugzwang" in p["themes"] and endgame_eligible(set(p["themes"]))),
        ("promotion_underpromotion", "Pawn Promotion / Underpromotion",
         lambda p: bool(set(p["themes"]) & {"promotion", "underPromotion"}) and endgame_eligible(set(p["themes"]))),
        ("opposition_breakthrough", "Opposition & Pawn Breakthrough",
         lambda p: bool(set(p["themes"]) & {
             "opposition", "pawnBreakthrough", "pawnEndgame", "kingPawnEndgame"
         }) and endgame_eligible(set(p["themes"]))),
    ],
}


# Each subsection owns three distinct hooks. Keep all 66 lines specific to its tactic.
HOOK_BANK = {
    "mate_in_1": {
        "secret": ("THE MATE HIDES IN ONE MOVE.", "Spot the final square before you move."),
        "frustration": ("WHY MISS A MATE IN ONE?", "The board gives one move. Did you see it?"),
        "never_ever": ("NEVER MOVE BEFORE CHECKING EVERY CHECK.", "Scan all forcing checks before choosing your move."),
    },
    "mate_in_2": {
        "secret": ("THE FIRST MOVE HIDES THE MATE.", "Find the quiet key that starts the two-move finish."),
        "frustration": ("WHY DOES THIS MATE IN TWO FOOL SO MANY?", "Most guesses miss the opponent's best defence."),
        "never_ever": ("NEVER STOP AFTER THE FIRST CHECK.", "Calculate the reply and the final mating net."),
    },
    "mate_in_3": {
        "secret": ("THREE MOVES. ONE HIDDEN MATING NET.", "The key is planning the final square early."),
        "frustration": ("WHY IS THE OBVIOUS CHECK NOT ENOUGH?", "A mate in three needs more than random checks."),
        "never_ever": ("NEVER FORCE CHECKS WITHOUT A PLAN.", "Build the mating net before you commit."),
    },
    "smothered_mate": {
        "secret": ("THE KING'S OWN PIECES SEAL ITS FATE.", "Look for the escape squares blocked by its army."),
        "frustration": ("HOW CAN A KING BE TRAPPED BY ITS OWN SIDE?", "The crowded king has nowhere to run."),
        "never_ever": ("NEVER IGNORE A BOXED-IN KING.", "Count the escape squares around the king."),
    },
    "back_rank_mate": {
        "secret": ("THE BACK RANK IS THE REAL WEAKNESS.", "A hidden escape-square problem decides the game."),
        "frustration": ("WHY DOES THE ROOK GET PAST THE DEFENDERS?", "The back rank can collapse in one move."),
        "never_ever": ("NEVER LEAVE YOUR BACK RANK UNCHECKED.", "Look for the king's flight square."),
    },
    "special_mate_patterns": {
        "secret": ("A RARE MATING PATTERN IS HIDING HERE.", "Recognise the geometry before calculating."),
        "frustration": ("WHY DOES THIS KING HAVE NO SAFE SQUARE?", "The mating pattern is easy to overlook."),
        "never_ever": ("NEVER ASSUME THE KING HAS AN ESCAPE.", "Map every flight square and checking line."),
    },
    "queen_sacrifice": {
        "secret": ("THE QUEEN IS THE BAIT — NOT THE TARGET.", "Calculate what the queen sacrifice opens."),
        "frustration": ("WOULD YOU REALLY GIVE UP YOUR QUEEN?", "The winning idea is beyond the material count."),
        "never_ever": ("NEVER REJECT A QUEEN SACRIFICE BY MATERIAL ALONE.", "Check the forced continuation first."),
    },
    "rook_piece_sacrifice": {
        "secret": ("ONE SACRIFICE CAN CRACK THE POSITION.", "Find what the offered material clears or exposes."),
        "frustration": ("WHAT MAKES THIS SACRIFICE WORTH IT?", "The compensation is hidden in the follow-up."),
        "never_ever": ("NEVER ACCEPT A SACRIFICE WITHOUT CHECKING THE TACTICS.", "Calculate the forcing line before taking material."),
    },
    "fork": {
        "secret": ("ONE MOVE PUTS TWO TARGETS IN TROUBLE.", "Find the piece that attacks both threats at once."),
        "frustration": ("WHICH TWO PIECES ARE YOU MISSING?", "The double attack is hiding in plain sight."),
        "never_ever": ("NEVER LEAVE TWO PIECES ON THE SAME FORK.", "Check every knight and queen jump."),
    },
    "pin": {
        "secret": ("THE PIN MAKES ONE DEFENDER POWERLESS.", "Find the piece that cannot safely move."),
        "frustration": ("WHY CAN'T THAT PIECE MOVE?", "Its real job is protecting something behind it."),
        "never_ever": ("NEVER BREAK A PIN WITHOUT CHECKING THE LINE.", "The piece behind may be the real target."),
    },
    "skewer": {
        "secret": ("THE BIG PIECE HIDES THE REAL TARGET.", "Look through the first attacked piece."),
        "frustration": ("WHY DOES THE PIECE BEHIND GET LOST?", "The front piece is forced away first."),
        "never_ever": ("NEVER FORGET WHAT STANDS BEHIND THE KING.", "Check for a line attack through valuable pieces."),
    },
    "discovered_attack": {
        "secret": ("MOVE ONE PIECE. UNLEASH ANOTHER.", "Find the hidden line that opens after the move."),
        "frustration": ("WHICH PIECE IS REALLY DELIVERING THE ATTACK?", "The moving piece is only half the threat."),
        "never_ever": ("NEVER BLOCK A LINE WITHOUT CHECKING WHAT IT REVEALS.", "Look behind the piece that moves."),
    },
    "double_check": {
        "secret": ("TWO CHECKS ARRIVE IN ONE MOVE.", "Find the move that uncovers a second attacker."),
        "frustration": ("WHY CAN'T THE KING BLOCK BOTH CHECKS?", "The double attack removes ordinary replies."),
        "never_ever": ("NEVER TREAT A DOUBLE CHECK LIKE A NORMAL CHECK.", "The king usually has to move."),
    },
    "deflection_attraction": {
        "secret": ("PULL THE DEFENDER AWAY FROM ITS DUTY.", "Find the piece that can be lured off guard."),
        "frustration": ("WHY DOES THE DEFENDER ABANDON THE KEY SQUARE?", "The tactical idea changes its job."),
        "never_ever": ("NEVER LET A DEFENDER BE DISTRACTED FOR FREE.", "Check what becomes undefended after it moves."),
    },
    "zwischenzug": {
        "secret": ("THE BEST MOVE COMES BEFORE THE EXPECTED RECAPTURE.", "Look for the in-between move."),
        "frustration": ("WHY NOT RECAPTURE IMMEDIATELY?", "A stronger intermediate threat changes everything."),
        "never_ever": ("NEVER AUTO-RECAPTURE BEFORE CHECKING FOR CHECKS.", "Search for a forcing zwischenzug."),
    },
    "only_winning_move": {
        "secret": ("ONE QUIET MOVE KEEPS THE ADVANTAGE ALIVE.", "The strongest move may not be a check or capture."),
        "frustration": ("WHY DO ALL THE NATURAL MOVES FAIL?", "Only one move preserves the winning position."),
        "never_ever": ("NEVER PLAY THE FIRST NATURAL MOVE.", "Compare forcing moves with the quiet defence."),
    },
    "king_pawn_endgame": {
        "secret": ("THE KING IS THE MOST IMPORTANT PIECE.", "Find the king route that decides the pawn race."),
        "frustration": ("WHY IS THE PAWN RACE NOT A SIMPLE COUNT?", "King position changes the result."),
        "never_ever": ("NEVER PUSH A PAWN BEFORE ACTIVATING YOUR KING.", "Calculate the opposition and tempo."),
    },
    "rook_endgame": {
        "secret": ("THE ROOK'S POSITION DECIDES THIS ENDGAME.", "Find the active rook move before pushing pawns."),
        "frustration": ("WHY IS THE PASSIVE ROOK LOSING?", "Activity matters more than sitting back."),
        "never_ever": ("NEVER PARK YOUR ROOK PASSIVELY.", "Look for checks, activity and cutting-off squares."),
    },
    "queen_endgame": {
        "secret": ("THE CHECKING DISTANCE HIDES THE WIN.", "Find the queen move that controls the king."),
        "frustration": ("WHY DOES THE CHECKING QUEEN RUN OUT OF CHECKS?", "One inaccurate check can change the result."),
        "never_ever": ("NEVER GIVE CHECK WITHOUT A PURPOSE.", "Improve the queen while restricting the king."),
    },
    "zugzwang": {
        "secret": ("THE POSITION WINS WHEN THE OPPONENT MUST MOVE.", "Find the move that takes away useful waiting moves."),
        "frustration": ("WHY IS EVERY LEGAL MOVE A PROBLEM?", "The opponent is running out of safe choices."),
        "never_ever": ("NEVER GIVE YOUR OPPONENT A FREE TEMPO.", "Preserve the squeeze and calculate waiting moves."),
    },
    "promotion_underpromotion": {
        "secret": ("THE PAWN'S DESTINATION IS NOT ALWAYS A QUEEN.", "Check whether a smaller piece wins immediately."),
        "frustration": ("WHY WOULD YOU PROMOTE TO A KNIGHT?", "The promotion square changes the tactics."),
        "never_ever": ("NEVER PROMOTE AUTOMATICALLY TO A QUEEN.", "Check for stalemate, checks and underpromotion."),
    },
    "opposition_breakthrough": {
        "secret": ("ONE KEY SQUARE UNLOCKS THE PAWN BREAKTHROUGH.", "Find the king route that wins the opposition."),
        "frustration": ("WHY CAN'T THE KING CROSS THE SQUARE?", "One tempo decides who gets through."),
        "never_ever": ("NEVER GIVE UP THE OPPOSITION CASUALLY.", "Count the king moves before pushing."),
    },
}

HOOK_STYLES = ("secret", "frustration", "never_ever")

def hook_content(p):
    section_id = p.get("section_id")
    if section_id not in HOOK_BANK:
        raise RuntimeError(f"No section-specific hook bank for {section_id!r}")
    style = (p.get("hook_style") or os.getenv("HOOK_STYLE", "secret")).strip().lower()
    if style not in HOOK_STYLES:
        raise RuntimeError(f"Unknown HOOK_STYLE: {style}")
    return style, HOOK_BANK[section_id][style]

def validate_hook_bank():
    expected = {sid for group in SECTION_DEFS.values() for sid, _, _ in group}
    if set(HOOK_BANK) != expected:
        raise RuntimeError(f"Hook bank coverage mismatch: missing={expected-set(HOOK_BANK)}, extra={set(HOOK_BANK)-expected}")
    all_lines = [line for variants in HOOK_BANK.values() for pair in variants.values() for line in pair]
    if len(all_lines) != len(set(all_lines)):
        raise RuntimeError("Duplicate hook copy found in the 66-section hook bank")
    if any(set(v) != set(HOOK_STYLES) for v in HOOK_BANK.values()):
        raise RuntimeError("Each subsection must have all three hook styles")
    return True

def load_ledger():
    if LEDGER.exists():
        try:
            return json.loads(LEDGER.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"schema_version":1,"used_ids":[],"used_positions":[],"used_solutions":[]}

def signature(fen: str, moves: list[str]) -> str:
    return hashlib.sha256((fen + "|" + " ".join(moves)).encode()).hexdigest()

def parse_row(row: dict):
    pid = row.get("PuzzleId", "")
    fen = row.get("FEN", "")
    moves = row.get("Moves", "").split()
    themes = set(row.get("Themes", "").split())
    if not pid or not fen or len(moves) < 2:
        return None
    try:
        board = chess.Board(fen)
        setup = chess.Move.from_uci(moves[0])
        if setup not in board.legal_moves:
            return None
        board.push(setup)
        puzzle_fen = board.fen()
        puzzle_side = board.turn
        solution_san = []
        for token in moves[1:]:
            mv = chess.Move.from_uci(token)
            if mv not in board.legal_moves:
                return None
            solution_san.append(board.san(mv))
            board.push(mv)
        return {
            "id": pid, "original_fen": fen, "fen": puzzle_fen,
            "setup_uci": moves[0], "moves_uci": moves[1:],
            "moves_san": solution_san, "themes": sorted(themes),
            "rating": row.get("Rating",""), "popularity": int(row.get("Popularity") or 0),
            "plays": int(row.get("NbPlays") or 0), "game_url": row.get("GameUrl",""),
            "final_fen": board.fen(), "is_mate": board.is_checkmate(),
            "puzzle_side": puzzle_side,
        }
    except Exception:
        return None

def collect_candidates():
    if not DB.exists():
        raise RuntimeError(f"Lichess database file not found: {DB}")
    ledger = load_ledger()
    used_ids = set(ledger.get("used_ids", []))
    used_positions = set(ledger.get("used_positions", []))
    used_solutions = set(ledger.get("used_solutions", []))
    pools = {section_id: [] for group in SECTION_DEFS.values() for section_id, _, _ in group}
    rng = random.Random(datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    dctx = zstd.ZstdDecompressor()
    count = 0
    section_seen = {section_id: 0 for group in SECTION_DEFS.values() for section_id, _, _ in group}
    with DB.open("rb") as raw:
        with dctx.stream_reader(raw) as reader:
            text = io.TextIOWrapper(reader, encoding="utf-8", newline="")
            rows = csv.DictReader(text)
            for row in rows:
                count += 1
                themes = set((row.get("Themes") or "").split())
                if not themes or int(row.get("Popularity") or 0) < 75 or int(row.get("NbPlays") or 0) < 100:
                    continue
                rating = int(row.get("Rating") or 0)
                if not 950 <= rating <= 2700:
                    continue
                p = parse_row(row)
                if not p or p["id"] in used_ids:
                    continue
                pos_sig = hashlib.sha256(p["fen"].encode()).hexdigest()
                sol_sig = signature(p["fen"], p["moves_uci"])
                if pos_sig in used_positions or sol_sig in used_solutions:
                    continue
                p["position_sig"], p["solution_sig"] = pos_sig, sol_sig
                for group_sections in SECTION_DEFS.values():
                    for section_id, _section_title, matcher in group_sections:
                        try:
                            eligible = matcher(p)
                        except Exception:
                            eligible = False
                        if not eligible:
                            continue
                        pool = pools[section_id]
                        section_seen[section_id] += 1
                        if len(pool) < POOL_PER_CATEGORY:
                            pool.append(p)
                        else:
                            j = rng.randrange(section_seen[section_id])
                            if j < POOL_PER_CATEGORY:
                                pool[j] = p
    print(f"Scanned {count:,} Lichess puzzle rows.")
    return pools

def score_value(info, pov):
    score = info["score"].pov(pov)
    mate = score.mate()
    if mate is not None:
        return 100000 if mate > 0 else -100000
    return score.score()

def engine_verify(p, engine):
    board = chess.Board(p["fen"])
    expected = chess.Move.from_uci(p["moves_uci"][0])
    try:
        infos = engine.analyse(board, chess.engine.Limit(depth=DEPTH), multipv=2)
        if isinstance(infos, dict):
            infos = [infos]
        if not infos or infos[0].get("pv", [None])[0] != expected:
            return False, "Lichess first move is not Stockfish top move"
        best_score = infos[0]["score"].pov(board.turn)
        mate = best_score.mate()
        if "mate" in p["themes"] or any(x.startswith("mateIn") for x in p["themes"]):
            if mate is None or mate <= 0 or not p["is_mate"]:
                return False, "Mate theme did not reach a forced checkmate"
        elif len(infos) > 1:
            second = infos[1]["score"].pov(board.turn)
            if best_score.is_mate() and second.is_mate():
                if (best_score.mate() or 0) >= (second.mate() or 0):
                    return False, "Engine did not distinguish a best line"
            elif not best_score.is_mate() and not second.is_mate():
                if best_score.score() is None or second.score() is None or best_score.score() - second.score() < 20:
                    return False, "Best move margin too small for strict verification"
        # Replay the complete published solution for legality. The engine must
        # confirm the puzzle's first move as best, but equivalent defensive
        # continuations need not match one single principal-variation choice.
        for idx, uci in enumerate(p["moves_uci"]):
            expected_move = chess.Move.from_uci(uci)
            if expected_move not in board.legal_moves:
                return False, f"Illegal move found during replay at ply {idx + 1}"
            board.push(expected_move)
        if "mateIn1" in p["themes"] and not p["is_mate"]:
            return False, "Mate-in-1 line does not finish in checkmate"
        return True, f"Stockfish {engine.id.get('name','engine')} depth {DEPTH}; top move matched"
    except Exception as exc:
        return False, f"Engine validation error: {exc}"

def font(size, bold=False):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSerif.ttf",
    ]
    for f in candidates:
        if Path(f).exists():
            return ImageFont.truetype(f, size)
    return ImageFont.load_default()

def render_piece(piece, size):
    """Rasterize the Cburnett SVG once per piece/size for crisp, filled pieces."""
    key = (piece, size)
    if key not in PIECE_CACHE:
        assets = json.loads(PIECE_ASSETS.read_text(encoding="utf-8"))
        png = cairosvg.svg2png(bytestring=assets[piece].encode("utf-8"),
                               output_width=size, output_height=size)
        PIECE_CACHE[key] = Image.open(BytesIO(png)).convert("RGBA")
    return PIECE_CACHE[key]



def difficulty_label(rating):
    rating = int(rating or 0)
    if rating < 1400: return "EASY"
    if rating < 1800: return "MEDIUM"
    if rating < 2200: return "HARD"
    return "MASTER"


def candidate_quality_score(p):
    """Rank eligible puzzles for audience appeal without weakening engine checks."""
    popularity = max(0, min(100, int(p.get("popularity") or 0)))
    plays = max(0, int(p.get("plays") or 0))
    rating = int(p.get("rating") or 0)
    themes = set(p.get("themes") or [])
    score = popularity * 2.0 + min(40.0, math.log10(max(1, plays)) * 8.0)
    score += max(0.0, 24.0 - abs(rating - 1750) / 35.0)
    if themes & {"crushing", "veryLong", "short", "master"}:
        score += 2.0
    if themes & SPECIAL_MATE_THEMES:
        score += 8.0
    if themes & {"onlyMove", "quietMove", "zugzwang"}:
        score += 6.0
    return round(score, 3)


def explain_king_pawn_zugzwang(board, moves, sans):
    """Explain a verified king-and-pawn squeeze when the line wins a pushed pawn."""
    if len(moves) < 5 or len(sans) < 5:
        return None
    first, reply, follow_up, *rest = moves
    last = moves[-1]
    first_piece = board.piece_at(first.from_square)
    reply_piece = board.piece_at(reply.from_square)
    if not first_piece or first_piece.piece_type != chess.KING:
        return None
    if not reply_piece or reply_piece.piece_type != chess.PAWN:
        return None
    position = board.copy()
    try:
        for move in moves:
            if move not in position.legal_moves:
                return None
            position.push(move)
    except Exception:
        return None
    before_last = position.copy()
    if not before_last.move_stack:
        return None
    before_last.pop()
    captured = before_last.piece_at(last.to_square)
    mover = before_last.piece_at(last.from_square)
    if not captured or captured.piece_type != chess.PAWN:
        return None
    if not mover or mover.piece_type != chess.KING or not before_last.is_capture(last):
        return None
    if last.to_square != reply.to_square or last.from_square != follow_up.to_square:
        return None
    pawn_square = chess.square_name(reply.from_square)
    advanced_square = chess.square_name(reply.to_square)
    defending_colour = "White" if not first_piece.color else "Black"
    return (
        f"{sans[0]} brings the king toward the {pawn_square}-pawn. "
        f"After {sans[1]}, {sans[2]} attacks it on {advanced_square}; "
        f"the {defending_colour} king cannot defend that pawn from "
        f"{sans[-2]}, so {sans[-1]} wins it."
    )


def render_solution_reveal(p, puzzle_image, target):
    """Coach-style reveal: uncluttered board, one move cue, concrete tactical reason and verified line."""
    W, H = 1080, 1920
    im = Image.open(puzzle_image).convert("RGB").resize((W,H), Image.Resampling.LANCZOS)
    board = chess.Board(p["fen"])
    moves = [chess.Move.from_uci(u) for u in p.get("moves_uci", [])]
    if not moves:
        raise RuntimeError("Cannot create solution reveal without a verified move.")
    replay = board.copy()
    sans = []
    for mv in moves:
        if mv not in replay.legal_moves:
            raise RuntimeError(f"Illegal move in reveal line: {mv.uci()}")
        sans.append(replay.san(mv))
        replay.push(mv)
    first = moves[0]
    san = sans[0]
    moving_piece = board.piece_at(first.from_square)
    if moving_piece is None:
        raise RuntimeError("Solution reveal source square is empty.")
    captured_piece = board.piece_at(first.to_square)
    is_capture = board.is_capture(first)
    piece_names = {chess.PAWN:"pawn",chess.KNIGHT:"knight",chess.BISHOP:"bishop",
                   chess.ROOK:"rook",chess.QUEEN:"queen",chess.KING:"king"}
    piece_name = piece_names[moving_piece.piece_type]
    from_sq, to_sq = chess.square_name(first.from_square), chess.square_name(first.to_square)
    themes = set(p.get("themes", []))

    # Reveal uses its own compact board layout so all 8 ranks and coordinates
    # finish above the explanation footer. Never reuse the oversized challenge geometry.
    left, top, size = 140, 490, 800
    cell = size / 8
    fx, fy = chess.square_file(first.from_square), chess.square_rank(first.from_square)
    tx, ty = chess.square_file(first.to_square), chess.square_rank(first.to_square)
    x1, y1 = left+(fx+0.5)*cell, top+(7-fy+0.5)*cell
    x2, y2 = left+(tx+0.5)*cell, top+(7-ty+0.5)*cell
    import math
    length = max(1, math.hypot(x2-x1, y2-y1))
    inset = cell*0.30
    sx, sy = x1+(x2-x1)*inset/length, y1+(y2-y1)*inset/length
    ex, ey = x2-(x2-x1)*inset/length, y2-(y2-y1)*inset/length
    angle = math.atan2(y2-y1, x2-x1)
    d = ImageDraw.Draw(im)
    # Fully clear the inherited challenge ribbon, including its right-side ornaments.
    d.rectangle((45, 380, 1035, 485), fill="#080808")
    d.polygon([(105, 390), (975, 390), (930, 470), (60, 470)], fill="#080808", outline="#F3B91B")
    d.text((W//2, 405), "SOLUTION REVEAL", font=font(43, True),
           fill="#F4B51C", anchor="mt")

    # Remove the entire inherited board region, including old rank labels that
    # sit left of the previous frame. Rebuild every board element from a clean canvas.
    d.rectangle((0, 470, W, 1450), fill="#080808")
    d.rectangle((left-9, top-9, left+size+9, top+size+9), fill="#F3B91B")
    for rank in range(8):
        for file in range(8):
            x0, y0 = left + file*cell, top + (7-rank)*cell
            square_fill = "#FFEFD6" if (file + rank) % 2 == 0 else "#B88B61"
            d.rectangle((int(x0), int(y0), int(x0+cell), int(y0+cell)),
                        fill=square_fill)
    d = ImageDraw.Draw(im)
    # Rank labels sit outside the frame; file labels sit below the final rank.
    for rank in range(8):
        yy = top + (rank+0.5)*cell
        d.text((left-24, yy), str(8-rank), font=font(25, True),
               fill="#FFF1DF", anchor="mm")
    for file_idx, file_label in enumerate("abcdefgh"):
        xx = left + (file_idx+0.5)*cell
        d.text((xx, top+size+7), file_label, font=font(25, True),
               fill="#FFF1DF", anchor="mt")
    d.line((sx,sy,ex,ey), fill="#F3B91B", width=10)
    head = 24
    p1 = (ex-head*math.cos(angle-math.pi/6), ey-head*math.sin(angle-math.pi/6))
    p2 = (ex-head*math.cos(angle+math.pi/6), ey-head*math.sin(angle+math.pi/6))
    d.polygon([(ex,ey),p1,p2], fill="#F3B91B", outline="#FFF1DF")
    for sq in (first.from_square, first.to_square):
        sf, sr = chess.square_file(sq), chess.square_rank(sq)
        bx, by = left+sf*cell, top+(7-sr)*cell
        d.rounded_rectangle((bx+5,by+5,bx+cell-5,by+cell-5),
                            radius=8, outline="#F3B91B", width=4)

    # Restore every piece exactly once over the arrow, preserving clear piece silhouettes.
    for sq, piece in board.piece_map().items():
        sf, sr = chess.square_file(sq), chess.square_rank(sq)
        x, y = left+sf*cell, top+(7-sr)*cell
        code = ("w" if piece.color else "b") + {
            chess.KING:"K", chess.QUEEN:"Q", chess.ROOK:"R",
            chess.BISHOP:"B", chess.KNIGHT:"N", chess.PAWN:"P"
        }[piece.piece_type]
        sprite = render_piece(code, 104).convert("RGBA")
        px = int(round(x+(cell-sprite.width)/2))
        py = int(round(y+(cell-sprite.height)/2-2))
        im.paste(sprite, (px,py), sprite)

    # Build an accurate explanation from the Lichess motif, actual move facts and full verified line.
    first_board = board.copy()
    gives_check = first_board.gives_check(first)
    final_is_mate = replay.is_checkmate()
    motif_text = {
        "fork": "Fork: the move attacks two or more enemy targets at the same time.",
        "pin": "Pin: moving the pinned defender would expose a more valuable piece behind it.",
        "skewer": "Skewer: the more valuable target is attacked first, exposing the piece behind it.",
        "discoveredAttack": "Discovered attack: moving this piece opens an attack from a second piece.",
        "discoveredCheck": "Discovered check: the move uncovers a checking line from another piece.",
        "doubleCheck": "Double check: two pieces attack the king at once, so the king must answer the check.",
        "capturingDefender": "Remove the defender: the follow-up makes the piece or square it guarded vulnerable.",
        "deflection": "Deflection: the move draws a defender away from the important square or piece it was guarding.",
        "attraction": "Attraction: the move lures an enemy piece onto a square where the follow-up tactic works.",
        "clearance": "Clearance: the move frees a key file, rank or diagonal for the next attacker.",
        "interference": "Interference: the move blocks the coordination between enemy defenders.",
        "intermezzo": "Zwischenzug: an in-between threat must be answered before the expected recapture.",
        "quietMove": "Quiet move: it prepares a hidden threat that cannot be safely prevented.",
        "zugzwang": "Zugzwang: every legal reply worsens the opponent's position.",
        "onlyMove": "Only move: this is the sole move that keeps the position from worsening.",
        "sacrifice": "Sacrifice: material is given up temporarily; the forced continuation is what justifies it.",
        "promotion": "Promotion: the pawn reaches the last rank and becomes a stronger piece.",
        "underPromotion": "Underpromotion: choosing a rook, bishop or knight is stronger than promoting to a queen.",
        "xRayAttack": "X-ray: a line piece attacks or defends through another piece.",
        "trappedPiece": "Trapped piece: the target has no safe escape and can be won.",
        "hangingPiece": "Hanging piece: the move targets an enemy piece that is undefended or insufficiently defended."
    }
    priority = ("mateIn1","mateIn2","mateIn3","smotheredMate","backRankMate",
                "fork","pin","skewer","discoveredAttack","discoveredCheck","doubleCheck",
                "capturingDefender","deflection","attraction","clearance","interference",
                "intermezzo","quietMove","zugzwang","onlyMove","sacrifice","promotion",
                "underPromotion","xRayAttack","trappedPiece","hangingPiece")
    motif = next((t for t in priority if t in themes), None)

    zugzwang_reason = explain_king_pawn_zugzwang(board, moves, sans) if "zugzwang" in themes else None
    if motif and motif.startswith("mateIn"):
        n = motif.replace("mateIn", "")
        reason = f"{san} starts a forced mate in {n}. The opponent's best defence is answered by the exact continuation shown below, ending in checkmate."
    elif zugzwang_reason:
        reason = zugzwang_reason
    elif final_is_mate:
        reason = "The shown continuation ends in CHECKMATE: the final move leaves the king with no legal escape."
    elif motif in motif_text:
        reason = motif_text[motif]
    elif is_capture and captured_piece:
        victim = piece_names[captured_piece.piece_type]
        victim_colour = "Black" if moving_piece.color else "White"
        reason = f"The {piece_name} on {from_sq} captures the {victim} on {to_sq}. The continuation shows why this exchange is favourable."
    elif gives_check:
        reason = f"{san} gives check. The opponent must answer the king threat, allowing the verified continuation to follow."
    else:
        reason = f"{san} is the engine-verified best move. The opponent's strongest reply and the follow-up are shown in the move line."

    # Add position-specific first-move information without inventing a target or material win.
    if motif not in ("mateIn1","mateIn2","mateIn3") and not final_is_mate:
        if is_capture and captured_piece:
            victim = piece_names[captured_piece.piece_type]
            colour = "Black" if moving_piece.color else "White"
            detail = f"Here, {san} captures {colour}'s {victim} on {to_sq}."
        elif gives_check:
            detail = f"Here, {san} checks the king immediately."
        else:
            detail = f"Here, {san} moves the {piece_name} from {from_sq} to {to_sq}."
        if detail.lower() not in reason.lower():
            reason = detail + " " + reason

    # Preserve the complete verified SAN line and explain every half-move with exact squares.
    line_board = board.copy()
    line_parts = []
    move_details = []
    for idx, (mv, move_san) in enumerate(zip(moves, sans)):
        mover = line_board.piece_at(mv.from_square)
        captured = line_board.piece_at(mv.to_square)
        is_ep = line_board.is_en_passant(mv)
        if is_ep:
            captured = chess.Piece(chess.PAWN, not line_board.turn)
        mover_name = piece_names[mover.piece_type] if mover else "piece"
        from_name, to_name = chess.square_name(mv.from_square), chess.square_name(mv.to_square)
        side_name = "White" if line_board.turn == chess.WHITE else "Black"
        capture_text = ""
        if line_board.is_capture(mv):
            victim_name = piece_names[captured.piece_type] if captured else "piece"
            capture_text = f"; captures {victim_name} on {to_name}"
        is_promotion = mv.promotion is not None
        promotion_text = f"; promotes to {piece_names[mv.promotion]}" if is_promotion else ""
        if line_board.turn == chess.WHITE:
            line_parts.append(f"{line_board.fullmove_number}. {move_san}")
        else:
            if idx == 0:
                line_parts.append(f"{line_board.fullmove_number}... {move_san}")
            else:
                line_parts.append(move_san)
        line_board.push(mv)
        suffix = " — CHECKMATE" if line_board.is_checkmate() else (
            " — CHECK" if line_board.is_check() else "")
        move_details.append(
            f"{idx+1}. {side_name} {move_san}: {mover_name} "
            f"{from_name} → {to_name}{capture_text}{promotion_text}{suffix}"
        )
    move_line = " ".join(line_parts)

    # Reveal card: key move, clear tactical explanation, full SAN line and every arrow step.
    # No answer text is placed on the public challenge image.
    d = ImageDraw.Draw(im)
    # ONLINEMANIA brand palette only: cream canvas, chocolate panel, caramel/gold accents.
    d.rectangle((0,1340,W,H), fill="#080808")
    d.rounded_rectangle((48,1425,1032,1505), radius=20,
                        fill="#17120A", outline="#F3B91B", width=3)
    d.text((82,1465),"KEY MOVE",font=font(25,True),fill="#F3B91B",anchor="lm")
    d.text((995,1465),san,font=font(38,True),fill="#FFF1DF",anchor="rm")

    d.rounded_rectangle((48,1518,1032,1878), radius=22,
                        fill="#111111", outline="#F3B91B", width=3)
    import textwrap
    d.text((78,1532),"WHY IT WORKS",font=font(21,True),fill="#F3B91B",anchor="lt")
    wrapped = textwrap.wrap(reason, width=92) or [reason]
    if len(wrapped) > 2:
        raise RuntimeError(f"Reveal explanation does not fit without truncation: {p['id']}")
    yy = 1560
    for line in wrapped:
        d.text((78,yy),line,font=font(16,True),fill="#FFF1DF",anchor="lt")
        yy += 21

    d.text((78,1602),"COMPLETE VERIFIED LINE",font=font(18,True),fill="#F3B91B",anchor="lt")
    san_wrapped = textwrap.wrap(move_line, width=108) or [move_line]
    if len(san_wrapped) > 2:
        raise RuntimeError(f"Complete SAN line needs a second reveal page: {p['id']}")
    san_y = 1626
    for line in san_wrapped:
        d.text((78,san_y),line,font=font(15,True),fill="#FFF1DF",anchor="lt")
        san_y += 19

    d.text((78,1668),"MOVE-BY-MOVE SQUARE EXPLANATION",font=font(18,True),fill="#F3B91B",anchor="lt")
    # Two balanced columns; never silently truncate or overlap an explanation.
    split = (len(move_details)+1)//2
    columns = [move_details[:split], move_details[split:]]
    max_rows = max(len(columns[0]),len(columns[1]))
    row_gap = 190//max(1,max_rows)
    row_font = 13 if max_rows <= 7 else 11
    line_height = 13 if row_font == 11 else 15
    for col_idx, entries in enumerate(columns):
        x = 78 if col_idx == 0 else 558
        for row_idx, entry in enumerate(entries):
            entry_lines = textwrap.wrap(entry, width=60) or [entry]
            if len(entry_lines) > 2 or (len(entry_lines)*line_height) > row_gap:
                raise RuntimeError(
                    f"Move explanation cannot fit legibly without clipping: {p['id']} / {entry}"
                )
            for line_idx, entry_line in enumerate(entry_lines):
                d.text((x,1695+row_idx*row_gap+line_idx*line_height),entry_line,
                       font=font(row_font,True),fill="#FFF1DF",anchor="lt")
    im.save(target,format="PNG",optimize=True)
    # Fail QA if any of the former green panel colours remain in the reveal footer.
    footer = im.crop((0,1370,W,H)).convert("RGB")
    forbidden = {(2,36,24),(5,42,30)}
    if any(pixel in forbidden for pixel in footer.getdata()):
        raise RuntimeError(f"Green reveal panel colour detected in {p['id']}")

def render_cover(p, target):
    """Minimal curiosity-first cover: one hook, a large board, no CTA or enquiry clutter."""
    W, H = 1080, 1920
    cream, chocolate, caramel, pale, gold = "#FFF1DF", "#351B0D", "#B88B61", "#FFEFD6", "#F3B91B"
    im = Image.new("RGB", (W, H), "#080808")
    d = ImageDraw.Draw(im)
    # Unbranded cover: no logo, handle, academy name or follow promotion.
    hook_style, (hook_title, hook_support) = hook_content(p)
    d.rounded_rectangle((65, 95, W-65, 295), radius=26, fill=chocolate,
                        outline=gold, width=3)
    import textwrap
    title_lines = textwrap.wrap(hook_title, width=34) or [hook_title]
    if len(title_lines) > 2:
        raise RuntimeError(f"Cover hook needs a shorter hook: {hook_title}")
    for idx, line in enumerate(title_lines):
        d.text((W//2, 125+idx*58), line, font=font(43 if len(line)<31 else 36, True),
               fill=cream, anchor="mt")
    support_lines = textwrap.wrap(hook_support, width=48) or [hook_support]
    if len(support_lines) > 2:
        raise RuntimeError(f"Cover hook support needs a shorter line: {hook_support}")
    for idx, line in enumerate(support_lines):
        d.text((W//2, 245+idx*30), line, font=font(23, True),
               fill="#E7CBA9", anchor="mt")
    # One simple downward teaser arrow points viewers from the hook toward the puzzle,
    # never from a piece to a square and never revealing a solution move.
    arrow_x = W // 2
    d.line((arrow_x, 335, arrow_x, 395), fill=gold, width=8)
    d.polygon([(arrow_x-18, 380), (arrow_x+18, 380), (arrow_x, 405)], fill=gold)

    board = chess.Board(p["fen"])
    left, top, size = 30, 490, 1020
    cell = size // 8
    d.rectangle((left-10, top-10, left+size+10, top+size+10), fill=gold)
    for rank in range(7, -1, -1):
        for file in range(8):
            x, y = left+file*cell, top+(7-rank)*cell
            light = (rank+file) % 2 == 0
            im.paste(Image.new("RGB", (cell, cell), pale if light else caramel), (x,y))
            piece = board.piece_at(chess.square(file, rank))
            if piece:
                code = ("w" if piece.color else "b") + {
                    chess.KING:"K", chess.QUEEN:"Q", chess.ROOK:"R",
                    chess.BISHOP:"B", chess.KNIGHT:"N", chess.PAWN:"P"
                }[piece.piece_type]
                sprite = render_piece(code, 108).convert("RGBA")
                px, py = x+(cell-sprite.width)//2, y+(cell-sprite.height)//2
                im.paste(sprite, (px,py), sprite)

    # Cover-only mystery spotlight: select from the current FEN + theme, never solution moves.
    # A soft gold halo frames a friendly piece without pointing to its destination square.
    spotlight_square = select_hint_piece_square(p)
    if spotlight_square is not None:
        fx = chess.square_file(spotlight_square)
        ry = 7 - chess.square_rank(spotlight_square)
        cx = left + (fx + 0.5) * cell
        cy = top + (ry + 0.5) * cell
        glow = Image.new("RGBA", im.size, (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow)
        gd.ellipse((cx-66, cy-66, cx+66, cy+66), fill=(243, 185, 27, 34))
        im = Image.alpha_composite(im.convert("RGBA"), glow).convert("RGB")
        d = ImageDraw.Draw(im)
        d.ellipse((cx-59, cy-59, cx+59, cy+59), outline="#F3B91B", width=5)
        d.ellipse((cx-66, cy-66, cx+66, cy+66), outline="#FFE3A0", width=2)
        # Tiny glints add contrast at thumbnail size; no arrows or move-direction cues.
        d.ellipse((cx+48, cy-57, cx+60, cy-45), fill="#FFF1DF", outline="#F3B91B", width=2)
        d.ellipse((cx-60, cy+45, cx-48, cy+57), fill="#FFF1DF", outline="#F3B91B", width=2)
        # Match the Reel's golden !! hint badge, positioned beside the piece.
        badge_x = cx + (78 if fx < 6 else -78)
        badge_y = cy - 66
        d.ellipse((badge_x-31, badge_y-31, badge_x+31, badge_y+31),
                  fill="#F3B91B", outline="#351B0D", width=4)
        d.ellipse((badge_x-38, badge_y-38, badge_x+38, badge_y+38),
                  outline="#FFE3A0", width=3)
        d.text((badge_x, badge_y-1), "!!", font=font(38, True),
               fill="#351B0D", anchor="mm")

    d = ImageDraw.Draw(im)
    for file in range(8):
        d.text((left+(file+0.5)*cell, top+size+12), "abcdefgh"[file],
               font=font(25, True), fill=cream, anchor="mt")
    for row in range(8):
        d.text((12, top+(row+0.5)*cell), str(8-row),
               font=font(25, True), fill=cream, anchor="mm")
    d.rounded_rectangle((90, 1640, 990, 1790), radius=28, fill=chocolate)
    d.text((W//2, 1695), "COMMENT YOUR MOVE", font=font(38, True), fill=gold, anchor="mt")
    im.save(target, format="PNG", optimize=True)


def select_hint_piece_square(p):
    """Choose a friendly piece as a visual hint anchor without reading the solution."""
    board = chess.Board(p["fen"])
    side = p.get("puzzle_side", board.turn)
    themes = {str(t).lower() for t in p.get("themes", [])}
    section = str(p.get("section_id") or p.get("subsection") or "").lower()
    if "fork" in section or "fork" in themes:
        preferred = (chess.KNIGHT, chess.QUEEN, chess.ROOK, chess.BISHOP, chess.PAWN)
    elif any(x in section for x in ("pin", "skewer", "discovered")) or any(
            x in theme for theme in themes for x in ("pin", "skewer", "discovered")):
        preferred = (chess.BISHOP, chess.ROOK, chess.QUEEN, chess.KNIGHT, chess.PAWN)
    elif "sacrifice" in section or "sacrifice" in themes:
        preferred = (chess.QUEEN, chess.ROOK, chess.BISHOP, chess.KNIGHT, chess.PAWN)
    else:
        preferred = (chess.QUEEN, chess.ROOK, chess.KNIGHT, chess.BISHOP, chess.PAWN)
    candidates = [(sq, piece) for sq, piece in board.piece_map().items()
                  if piece.color == side and piece.piece_type != chess.KING]
    if not candidates:
        candidates = [(sq, piece) for sq, piece in board.piece_map().items()
                      if piece.color == side]
    if not candidates:
        return None
    for piece_type in preferred:
        matching = [sq for sq, piece in candidates if piece.piece_type == piece_type]
        if matching:
            return min(matching, key=lambda sq: abs(chess.square_file(sq)-3.5)
                       + abs(chess.square_rank(sq)-3.5))
    return candidates[0][0]


def draw_hint_emphasis(frame, square, board_box, pulse_time):
    """Pulse a compact gold !! badge beside a friendly piece during the hint window."""
    if square is None:
        return
    bx, by, board_width, board_height = board_box
    cell = board_width / 8
    file_idx, rank_idx = chess.square_file(square), chess.square_rank(square)
    px = bx + (file_idx + 0.5) * cell
    py = by + (7 - rank_idx + 0.5) * cell
    direction = -1 if file_idx >= 6 else 1
    cx = max(bx + 24, min(bx + board_width - 24, px + direction * cell * 0.34))
    cy = max(by + 24, min(by + board_height - 24, py - cell * 0.34))
    d = ImageDraw.Draw(frame)
    pulse = 0.5 + 0.5 * math.sin(pulse_time * math.tau / 0.72)
    radius = 23 + int(4 * pulse)
    ring = radius + 8 + int(5 * pulse)
    d.ellipse((cx-ring, cy-ring, cx+ring, cy+ring), outline="#F3B91B", width=3)
    d.ellipse((cx-radius, cy-radius, cx+radius, cy+radius),
              fill="#F3B91B", outline="#351B0D", width=3)
    d.text((cx, cy-1), "!!", font=font(27, True), fill="#351B0D", anchor="mm")


def render_reel(p, puzzle_image, target, folder):
    """Render a standalone 1080x1920, 24fps black-and-gold ONLINEMANIA challenge Reel.
    The answer remains hidden; solution animation belongs in the separate reveal pipeline.
    """
    W, H, FPS, DURATION = 1080, 1920, 24, 15
    hook_style, (hook, hook_support) = hook_content(p)
    side_to_play = "WHITE" if p["puzzle_side"] == chess.WHITE else "BLACK"
    section_id = str(p.get("section_id") or p.get("subsection") or folder).lower()
    category = next((name for name, items in SECTION_DEFS.items()
                     if section_id in {item[0] for item in items}), "CHESS")
    section_display = str(p.get("section_title") or section_id.replace("_", " ")).upper()
    themes = {str(t).lower() for t in p.get("themes", [])}
    # Keep the clue thematic, not move-revealing. Never inspect/display the solution move here.
    if "queen_sacrifice" in section_id:
        hint_text = "HINT: LOOK BEYOND MATERIAL"
    elif "sacrifice" in section_id or "sacrifice" in themes:
        hint_text = "HINT: WHAT DOES THE SACRIFICE UNLOCK?"
    elif "fork" in themes or "fork" in section_id:
        hint_text = "HINT: TWO TARGETS MAY BE VULNERABLE"
    elif "pin" in themes or "pin" in section_id:
        hint_text = "HINT: WATCH THE DEFENDERS"
    elif "skewer" in themes or "skewer" in section_id:
        hint_text = "HINT: LOOK BEYOND THE FIRST TARGET"
    elif "discovered" in section_id or any("discovered" in t for t in themes):
        hint_text = "HINT: CHECK THE LINES BEHIND THE PIECES"
    elif "double_check" in section_id or "doubleCheck" in themes:
        hint_text = "HINT: MORE THAN ONE ATTACKER"
    elif "mate" in section_id or p.get("is_mate"):
        hint_text = "HINT: COUNT THE KING'S ESCAPE SQUARES"
    elif "endgame" in category.lower() or "endgame" in section_id:
        hint_text = "HINT: KING ACTIVITY MATTERS"
    else:
        hint_text = "HINT: SEARCH FOR A FORCING IDEA"

    source = Image.open(puzzle_image).convert("RGB")
    board = source.crop((25, 471, 1015, 1460))  # include a–h and 1–8 coordinate labels
    board.thumbnail((1080, 1080), Image.Resampling.LANCZOS)
    frames_dir = target.with_name(target.stem + "_frames")
    frames_dir.mkdir(parents=True, exist_ok=True)
    logo = load_brand_logo().convert("RGBA")
    logo.thumbnail((190, 84), Image.Resampling.LANCZOS)
    cream, chocolate, caramel, gold = "#FFF1DF", "#351B0D", "#B88B61", "#F3B91B"

    # Board is enlarged and centered; no solution-arrow geometry is needed on the challenge Reel.
    bw, bh = board.size
    bx, by = (W-bw)//2, 315 + (1080-bh)//2
    crop_scale = bw / 990.0
    board_box = (bx + 50*crop_scale, by + 9*crop_scale,
                 900*crop_scale, 900*crop_scale)
    hint_square = select_hint_piece_square(p)

    for frame_no in range(FPS * DURATION):
        t = frame_no / FPS
        frame = Image.new("RGB", (W, H), "#080808")
        d = ImageDraw.Draw(frame)
        d.rounded_rectangle((22, 22, W-22, H-22), radius=30, outline=gold, width=5)
        d.rounded_rectangle((34, 34, W-34, H-34), radius=25, outline="#6B5138", width=2)
        frame.paste(logo, (58, 48), logo)
        d.text((W-58, 78), "DAILY CHESS CHALLENGE", font=font(20, True),
               fill=cream, anchor="rt")
        d.line((58, 154, W-58, 154), fill=gold, width=3)
        frame.paste(board, (bx, by))
        ImageDraw.Draw(frame).rectangle((bx, by, bx+bw-1, by+bh-1), outline=gold, width=3)
        d = ImageDraw.Draw(frame)
        # Let the enlarged chessboard fill the central frame without a second inner border.

        if 0 <= t < 2:
            # Reference-style hook: very short, oversized headline; side-to-move stays secondary.
            if "mate_in_2" in section_id or ("mate" in section_id and "3" not in section_id):
                reel_hook = "MATE IN 2"
            elif "mate_in_3" in section_id:
                reel_hook = "MATE IN 3"
            else:
                reel_hook = section_display.replace("PUZZLE", "").strip()
                reel_hook = reel_hook if len(reel_hook) <= 20 else reel_hook[:20].rsplit(" ", 1)[0]
            d.text((W//2, 185), reel_hook, font=font(76 if len(reel_hook)<=12 else 62, True),
                   fill=cream, anchor="mt")
            d.rounded_rectangle((W//2-82, 286, W//2+82, 294), radius=4, fill=gold)
            d.text((W//2, 315), f"{side_to_play} TO MOVE",
                   font=font(31, True), fill=cream, anchor="mt")
        elif 2 <= t < 8:
            d.rounded_rectangle((190, 190, W-190, 305), radius=24,
                                fill=chocolate, outline=gold, width=3)
            d.text((W//2, 205), "THINK:", font=font(31, True), fill=cream, anchor="mt")
            if t < 7:
                countdown = 5 - int(t-2)
                d.text((W//2, 247), str(countdown), font=font(58, True),
                       fill=gold, anchor="mt")
            else:
                d.text((W//2, 247), "YOUR MOVE", font=font(38, True),
                       fill=gold, anchor="mt")
        elif 8 <= t < 12:
            d.rounded_rectangle((105, 190, W-105, 300), radius=24,
                                fill=chocolate, outline=gold, width=3)
            d.text((W//2, 222), hint_text, font=font(31 if len(hint_text)<28 else 25, True),
                   fill=gold, anchor="mt")
            # No solution arrow, SAN, or from/to square is exposed in the public Reel.
            draw_hint_emphasis(frame, hint_square, board_box, t - 8)
        else:
            d.rounded_rectangle((75, 190, W-75, 335), radius=24,
                                fill=chocolate, outline=gold, width=3)
            d.text((W//2, 210), "ANSWER IN PINNED COMMENT • 3 HRS",
                   font=font(31 if len("ANSWER IN PINNED COMMENT • 3 HRS")<31 else 26, True),
                   fill=gold, anchor="mt")
            d.text((W//2-24, 270), "COMMENT THE SQUARE",
                   font=font(34, True), fill=cream, anchor="mt")
            # Draw a font-independent downward arrow; avoids missing-glyph boxes on Android.
            arrow_x, arrow_y = W//2 + 280, 286
            d.line((arrow_x, arrow_y-15, arrow_x, arrow_y+18), fill=gold, width=7)
            d.polygon([(arrow_x-13, arrow_y+7), (arrow_x+13, arrow_y+7),
                       (arrow_x, arrow_y+23)], fill=gold)

        d.text((W//2, 1425), "ONLINEMANIA CHESS ACADEMY",
               font=font(22, True), fill=cream, anchor="mt")
        # Enquiry contact is intentionally limited to the public puzzle challenge Reel.
        d.text((W//2, 1470), "ENQUIRIES: 9884772891",
               font=font(25, True), fill=cream, anchor="mt")
        # Use the lower frame for a compact branded CTA instead of leaving a large blank tail.
        d.rounded_rectangle((85, 1550, 995, 1795), radius=28,
                            fill=chocolate, outline=gold, width=3)
        d.text((W//2, 1590), "SOLVE • COMMENT • IMPROVE",
               font=font(36, True), fill=gold, anchor="mt")
        d.text((W//2, 1660), "FOLLOW @MANIACHESSINDIA",
               font=font(31, True), fill=cream, anchor="mt")
        d.text((W//2, 1725), "A NEW CHESS CHALLENGE EVERY DAY",
               font=font(23, True), fill=cream, anchor="mt")
        frame.save(frames_dir / f"frame_{frame_no:04d}.jpg", quality=91, optimize=True)
    # Puzzle challenge Reels are intentionally silent: no move/capture/check sounds.
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(FPS),
                    "-i", str(frames_dir / "frame_%04d.jpg"), "-t", str(DURATION),
                    "-vf", "format=yuv420p", "-c:v", "libx264", "-preset", "ultrafast",
                    "-crf", "19", "-an", "-movflags", "+faststart", str(target)], check=True)
    shutil.rmtree(frames_dir, ignore_errors=True)


WOOD_CACHE = {}

def wood_tile(light, size=112, seed=0):
    """Create warm, clean wood grain without repetitive horizontal stripe bands."""
    key=(light,size,seed)
    if key in WOOD_CACHE: return WOOD_CACHE[key]
    import random
    rng=random.Random(seed + (1 if light else 97))
    base=(246,194,119) if light else (184,145,109)
    tile=Image.new("RGB",(size,size))
    px=tile.load()
    phase=rng.random()*math.tau
    for y in range(size):
        for x in range(size):
            wave=0.012*math.sin((x*0.72 + y*0.19 + phase)/8.5)
            cloud=0.008*math.sin((x*0.11 - y*0.07 + phase)/5.2)
            noise=rng.uniform(-0.008,0.008)
            shade=1.0+wave+cloud+noise
            px[x,y]=tuple(max(0,min(255,int(c*shade))) for c in base)
    d=ImageDraw.Draw(tile,"RGBA")
    for _ in range(5):
        x=rng.randint(4,size-12); y=rng.randint(5,size-5)
        length=rng.randint(8,max(10,size//3))
        d.line((x,y,min(size-3,x+length),y+rng.choice([-2,-1,0,1,2])),
               fill=(76,39,17,18) if light else (225,160,91,17),width=1)
    d.line((0,0,size-1,0),fill=(255,229,178,105),width=2)
    d.line((0,0,0,size-1),fill=(255,229,178,70),width=2)
    d.line((0,size-1,size-1,size-1),fill=(35,18,10,85),width=3)
    d.line((size-1,0,size-1,size-1),fill=(35,18,10,75),width=3)
    WOOD_CACHE[key]=tile
    return tile

BRAND_LOGO_CACHE = None

def load_brand_logo():
    global BRAND_LOGO_CACHE
    if BRAND_LOGO_CACHE is None:
        path=ROOT/"assets"/"onlinemania_logo.png"
        if not path.exists():
            raise RuntimeError("Official ONLINEMANIA logo asset is missing; refusing to render a substitute logo.")
        BRAND_LOGO_CACHE=Image.open(path).convert("RGB")
    return BRAND_LOGO_CACHE.copy()

def render_board(p, title, target):
    """Render the exact cream/chocolate/caramel reference poster for ONLINEMANIA puzzle Reels."""
    W, H = 1080, 1920
    folder = next((name for name, t, _ in CATEGORIES if t == title), "")
    side = "WHITE" if p["puzzle_side"] == chess.WHITE else "BLACK"
    board = chess.Board(p["fen"])
    cream = "#FFF1DF"
    chocolate = "#351B0D"
    caramel = "#B88B61"
    pale = "#FFEFD6"
    gold = "#F3B91B"
    ink = "#2D170B"

    im = Image.new("RGB", (W, H), "#080808")
    d = ImageDraw.Draw(im)

    # Header: handle with thin horizontal rules.
    d.line((145, 48, 330, 48), fill=gold, width=4)
    d.line((750, 48, 935, 48), fill=gold, width=4)
    d.text((W//2, 20), "@MANIACHESSINDIA", font=font(34, True),
           fill=cream, anchor="mt")

    # Top hook ribbon and oversized challenge headline.
    section_label = (p.get("section_title") or title).upper()
    hook_style, (hook_title, hook_support) = hook_content(p)
    d.rounded_rectangle((105, 92, 975, 180), radius=18, fill=chocolate)
    import textwrap

    def measured_wrap(text, max_width, base_size, min_size, max_lines=2):
        words = text.split()
        for size in range(base_size, min_size-1, -1):
            fnt = font(size, True)
            lines, current = [], ""
            for word in words:
                candidate = f"{current} {word}".strip()
                if d.textbbox((0, 0), candidate, font=fnt)[2] <= max_width:
                    current = candidate
                else:
                    if current:
                        lines.append(current)
                    current = word
            if current:
                lines.append(current)
            if len(lines) <= max_lines and all(
                d.textbbox((0, 0), line, font=fnt)[2] <= max_width for line in lines
            ):
                return lines, fnt
        raise RuntimeError(f"Cover hook cannot fit safely: {text}")

    title_lines, title_font = measured_wrap(hook_title, 810, 43, 27, 2)
    for idx, line in enumerate(title_lines):
        d.text((W//2, 99 + idx*40), line, font=title_font, fill=cream, anchor="mt")
    support_lines, support_font = measured_wrap(hook_support, 900, 29, 20, 2)
    for idx, line in enumerate(support_lines):
        d.text((W//2, 190 + idx*34), line, font=support_font,
               fill=cream, anchor="mt")

    # Plain move-status label: no capsule/outline; the lower CTA panel is the only callout box.
    move_label = f"{side} TO MOVE  •  {section_label}"
    d.text((W//2, 310), move_label,
           font=font(27 if len(move_label) < 34 else 22, True),
           fill=cream, anchor="mt")

    # Public challenge banner: never expose answer/reveal language before the reveal.
    d.polygon([(105, 390), (975, 390), (930, 470), (60, 470)], fill=chocolate)
    banner_label = "YOUR CHALLENGE"
    d.text((W//2, 405), banner_label, font=font(43, True), fill=gold, anchor="mt")

    # Large centered 8x8 board with the same alternating cream/caramel palette.
    board_left, board_top, board_size = 75, 480, 930
    cell = board_size // 8
    d.rectangle((66, 471, 1014, 1420), fill=gold)
    for rank in range(7, -1, -1):
        for file in range(8):
            x = board_left + file*cell
            yy = board_top + (7-rank)*cell
            sq = chess.square(file, rank)
            light = (rank+file) % 2 == 0
            tile = Image.new("RGB", (cell, cell), pale if light else caramel)
            im.paste(tile, (x, yy))
            piece = board.piece_at(sq)
            if piece:
                code = ("w" if piece.color else "b") + {
                    chess.KING:"K", chess.QUEEN:"Q", chess.ROOK:"R",
                    chess.BISHOP:"B", chess.KNIGHT:"N", chess.PAWN:"P"
                }[piece.piece_type]
                sprite = render_piece(code, 100).convert("RGBA")
                px0 = x + (cell-sprite.width)//2
                py0 = yy + (cell-sprite.height)//2
                im.paste(sprite, (px0, py0), sprite)

    d = ImageDraw.Draw(im)
    coord_font = font(31, True)
    for file in range(8):
        xx = board_left + file*cell + cell//2
        d.text((xx, board_top+board_size+12), "abcdefgh"[file],
               font=coord_font, fill=cream, anchor="mt")
    for row in range(8):
        yy = board_top + row*cell + cell//2
        d.text((43, yy), str(8-row), font=coord_font,
               fill=chocolate, anchor="mm")

    # Bottom dark panel, separator text, cream comment CTA, and follow footer.
    d.rounded_rectangle((35, 1450, 1045, 1850), radius=34, fill="#111111", outline=gold, width=3)
    d.line((130, 1495, 245, 1495), fill=cream, width=3)
    d.line((835, 1495, 950, 1495), fill=cream, width=3)
    d.text((W//2, 1467), "CAN YOU FIND THE WINNING MOVE?",
           font=font(34, True), fill=cream, anchor="mt")
    d.rounded_rectangle((78, 1540, 1002, 1660), radius=30, fill="#17120A", outline=gold, width=3)
    d.text((W//2, 1560), "COMMENT YOUR MOVE BELOW",
           font=font(47, True), fill=cream, anchor="mt")
    d.text((W//2, 1690),
           "FOLLOW @MANIACHESSINDIA FOR DAILY CHESS PUZZLES",
           font=font(26, True), fill=cream, anchor="mt")
    d.text((W//2, 1750), "SOLUTION REVEAL IN STORIES",
           font=font(24, True), fill=cream, anchor="mt")
    im.save(target, format="PNG", optimize=True)

def validate_selected_categories(selected):
    """Require exactly one verified puzzle from each main group and a real section match."""
    if len(selected) != 3:
        raise RuntimeError(f"Expected exactly 3 daily puzzles, got {len(selected)}.")
    groups = ("MATE", "TACTICAL", "ENDGAME")
    for group, puzzle in zip(groups, selected):
        section_id = puzzle.get("section_id")
        definitions = {sid: (title, matcher) for sid, title, matcher in SECTION_DEFS[group]}
        if section_id not in definitions:
            raise RuntimeError(f"Unknown {group} section: {section_id!r}")
        title, matcher = definitions[section_id]
        if not matcher(puzzle):
            raise RuntimeError(f"{puzzle['id']} does not satisfy advertised section {title}.")
        if not puzzle.get("engine_verification"):
            raise RuntimeError(f"{puzzle['id']} has no Stockfish verification record.")
    return True


def render_solution_animation(p, target, folder):
    """Animate verified solution moves and sync the creator-supplied chess SFX."""
    W, H, FPS = 1080, 1920, 24
    FRAMES_PER_MOVE = 18
    HOLD_FRAMES = 12
    LEFT, TOP, SIZE = 75, 480, 930
    CELL = SIZE / 8
    frames_dir = target.with_name(target.stem + "_frames")
    frames_dir.mkdir(parents=True, exist_ok=True)
    board = chess.Board(p["fen"])
    moves = [chess.Move.from_uci(u) for u in p["moves_uci"]]
    if not moves:
        raise RuntimeError(f"No solution moves for {p['id']}")
    sans = []
    sound_events = []
    for move_index, mv in enumerate(moves):
        if mv not in board.legal_moves:
            raise RuntimeError(f"Illegal animation move {mv.uci()} for {p['id']}")
        san = board.san(mv)
        move_start = move_index * (FRAMES_PER_MOVE + HOLD_FRAMES) / FPS
        move_end = move_start + FRAMES_PER_MOVE / FPS
        sound_events.append((move_start, "01_move_sound.mp3", 0.78))
        if board.is_capture(mv):
            sound_events.append((move_end, "02_sound.mp3", 0.90))
        is_castle = board.is_castling(mv)
        board.push(mv)
        if is_castle:
            sound_events.append((move_end, "03_sound.mp3", 0.90))
        if board.is_checkmate():
            sound_events.append((move_end + 0.08, "04_sound.mp3", 0.95))
        sans.append(san)
    board = chess.Board(p["fen"])

    frame_no = 0
    def xy(square):
        return (LEFT + (chess.square_file(square) + 0.5) * CELL,
                TOP + (7 - chess.square_rank(square) + 0.5) * CELL)
    def piece_code(piece):
        return ("w" if piece.color else "b") + {
            chess.KING:"K", chess.QUEEN:"Q", chess.ROOK:"R",
            chess.BISHOP:"B", chess.KNIGHT:"N", chess.PAWN:"P"
        }[piece.piece_type]
    def paint_reveal_panel(im, label, line_text, final=False):
        d = ImageDraw.Draw(im)
        # Erase inherited challenge-banner ornaments from render_board before drawing reveal ribbon.
        d.rectangle((45,380,1035,485), fill="#080808")
        d.polygon([(105,390),(975,390),(930,470),(60,470)], fill="#080808", outline="#F3B91B")
        d.text((W//2,405),"SOLUTION REVEAL",font=font(43,True),
               fill="#F3B91B",anchor="mt")
        d.rounded_rectangle((30,1450,1050,1870),radius=30,fill="#111111",outline="#F3B91B",width=3)
        d.text((W//2,1480),"FOLLOW THE BEST LINE",font=font(31,True),
               fill="#F3B91B",anchor="mt")
        d.text((W//2,1550),label,font=font(39,True),
               fill="#FFF1DF",anchor="mt")
        words=line_text.split()
        rows,current=[], ""
        for word in words:
            candidate=f"{current} {word}".strip()
            if d.textbbox((0,0),candidate,font=font(25,True))[2] <= 900:
                current=candidate
            else:
                if current: rows.append(current)
                current=word
        if current: rows.append(current)
        for ri,row in enumerate(rows[:4]):
            d.text((W//2,1620+ri*40),row,font=font(25,True),
                   fill="#FFF1DF",anchor="mt")
        d.text((W//2,1815),"SOLUTION COMPLETE" if final else "WATCH THE PIECE MOVE",
               font=font(27,True),fill="#F3B91B",anchor="mt")
    def save_frame(im):
        nonlocal frame_no
        im.save(frames_dir / f"frame_{frame_no:05d}.jpg",quality=91,optimize=True)
        frame_no += 1

    for move_index, move in enumerate(moves):
        mover = board.piece_at(move.from_square)
        if mover is None:
            raise RuntimeError(f"Animation source square empty: {move.uci()}")
        san = sans[move_index]
        # Build an uncluttered reveal base with the pre-move board and fixed board geometry.
        poster = frames_dir / "base.png"
        render_board(dict(p,fen=board.fen(),section_title=p.get("section_title",folder)),
                     p.get("section_title",folder),poster)
        base = Image.open(poster).convert("RGBA")
        poster.unlink(missing_ok=True)
        # Remove the moving piece from its origin and any captured piece from the destination.
        def square_box(square):
            file, rank = chess.square_file(square), chess.square_rank(square)
            x, y = LEFT + file*(SIZE//8), TOP + (7-rank)*(SIZE//8)
            return (x,y,x+SIZE//8,y+SIZE//8)
        light = (chess.square_file(move.from_square)+chess.square_rank(move.from_square)) % 2 == 0
        tile = "#FFEFD6" if light else "#B88B61"
        ImageDraw.Draw(base).rectangle(square_box(move.from_square),fill=tile)
        # Keep any captured piece visible during the travel animation.
        # The post-move board removes it only after the moving piece reaches the target.
        sprite = render_piece(piece_code(mover),100).convert("RGBA")
        x1,y1=xy(move.from_square); x2,y2=xy(move.to_square)
        # A subtle arrow remains behind the moving piece throughout the travel.
        arrow_draw=ImageDraw.Draw(base)
        arrow_draw.line((x1,y1,x2,y2),fill="#F3B91B",width=7)
        angle=math.atan2(y2-y1,x2-x1)
        head=20
        arrow_draw.polygon([(x2,y2),
            (x2-head*math.cos(angle-math.pi/6),y2-head*math.sin(angle-math.pi/6)),
            (x2-head*math.cos(angle+math.pi/6),y2-head*math.sin(angle+math.pi/6))],
            fill="#F3B91B")
        line_text="  ".join(f"{i+1}. {v}" for i,v in enumerate(sans[:move_index+1]))
        for frame in range(FRAMES_PER_MOVE):
            t=(frame+1)/FRAMES_PER_MOVE
            # Smooth ease-in/ease-out so the piece visibly travels instead of jumping.
            eased=t*t*(3-2*t)
            cx=x1+(x2-x1)*eased
            cy=y1+(y2-y1)*eased
            im=base.copy()
            px=int(round(cx-sprite.width/2))
            py=int(round(cy-sprite.height/2))
            im.alpha_composite(sprite,(px,py))
            paint_reveal_panel(im,f"MOVE {move_index+1}: {san}",line_text)
            save_frame(im.convert("RGB"))
        board.push(move)
        # Hold the exact post-move legal position, including promotions, castling and captures.
        state_png=frames_dir/"post.png"
        render_board(dict(p,fen=board.fen(),section_title=p.get("section_title",folder)),
                     p.get("section_title",folder),state_png)
        post=Image.open(state_png).convert("RGB")
        state_png.unlink(missing_ok=True)
        paint_reveal_panel(post,f"AFTER MOVE {move_index+1}: {san}",line_text,
                           final=(move_index==len(moves)-1))
        for _ in range(HOLD_FRAMES):
            save_frame(post)
    # Deliberate closing beat: keep the final legal board visible and clearly end the reveal.
    final_board = board.copy()
    final_state = frames_dir / "final_state.png"
    render_board(dict(p,fen=final_board.fen(),section_title=p.get("section_title",folder)),
                 p.get("section_title",folder),final_state)
    end_im = Image.open(final_state).convert("RGB")
    final_state.unlink(missing_ok=True)
    end_draw = ImageDraw.Draw(end_im)
    end_draw.rectangle((45,380,1035,485), fill="#FFF1DF")
    end_draw.polygon([(105,390),(975,390),(930,470),(60,470)], fill="#351B0D")
    end_draw.text((W//2,405),"SOLUTION REVEAL",font=font(43,True),
                  fill="#F3B91B",anchor="mt")
    end_draw.rounded_rectangle((30,1450,1050,1870),radius=30,fill="#351B0D")
    final_title = "CHECKMATE — PUZZLE SOLVED" if final_board.is_checkmate() else "SOLUTION COMPLETE"
    end_draw.text((W//2,1500),final_title,font=font(38,True),
                  fill="#F3B91B",anchor="mt")
    end_draw.text((W//2,1580),"THE FINAL POSITION IS ON THE BOARD",
                  font=font(26,True),fill="#FFF1DF",anchor="mt")
    end_draw.text((W//2,1680),"FOLLOW @MANIACHESSINDIA",
                  font=font(30,True),fill="#FFF1DF",anchor="mt")
    end_draw.text((W//2,1770),"@MANIACHESSINDIA",
                  font=font(30,True),fill="#F3B91B",anchor="mt")
    for _ in range(48):  # 2-second closing hold at 24 FPS
        save_frame(end_im)
    silent_video = frames_dir / "solution_silent.mp4"
    subprocess.run([
        "ffmpeg","-y","-loglevel","error","-framerate",str(FPS),
        "-i",str(frames_dir/"frame_%05d.jpg"),
        "-vf","format=yuv420p","-c:v","libx264","-preset","ultrafast",
        "-crf","19","-an","-movflags","+faststart",str(silent_video)
    ],check=True)
    # Use only the creator-supplied MP3 assets already committed in assets/sfx.
    sfx_dir = Path(__file__).resolve().parents[1] / "assets" / "sfx"
    missing = sorted({name for _, name, _ in sound_events if not (sfx_dir / name).is_file()})
    if missing:
        raise FileNotFoundError(f"Creator-supplied SFX missing: {missing}")
    ffmpeg_cmd = ["ffmpeg","-y","-loglevel","error","-i",str(silent_video)]
    for _, name, _ in sound_events:
        ffmpeg_cmd += ["-i",str(sfx_dir/name)]
    filters, labels = [], []
    for idx, (when, _name, volume) in enumerate(sound_events, start=1):
        delay = max(0, int(round(when * 1000)))
        filters.append(f"[{idx}:a]volume={volume},adelay={delay}|{delay}[s{idx}]")
        labels.append(f"[s{idx}]")
    if labels:
        video_duration = frame_no / FPS
        filters.append(f"{''.join(labels)}amix=inputs={len(labels)}:duration=longest:dropout_transition=0,alimiter=limit=0.92,apad,atrim=duration={video_duration:.6f}[aout]")
        ffmpeg_cmd += ["-filter_complex",";".join(filters),"-map","0:v:0","-map","[aout]",
                       "-c:v","copy","-c:a","aac","-b:a","160k",
                       "-t",f"{video_duration:.6f}","-movflags","+faststart",str(target)]
    else:
        ffmpeg_cmd += ["-map","0:v:0","-c:v","copy","-an","-movflags","+faststart",str(target)]
    subprocess.run(ffmpeg_cmd,check=True)
    shutil.rmtree(frames_dir,ignore_errors=True)


def write_pack(selected, engine_name):
    validate_selected_categories(selected)
    OUT.mkdir(parents=True, exist_ok=True)
    now = datetime.now(ZoneInfo("Asia/Kolkata"))
    day = now.strftime("%Y-%m-%d")
    pack_root = f"DAILY_{day}"
    zip_path = OUT / f"ONLINEMANIA_DAILY_{now.strftime('%Y%m%d')}.zip"
    manifest = {
        "project": "ONLINEMANIA INSTAGRAM",
        "date_ist": day,
        "daily_selection_rule": "Exactly one subsection from each main category: MATE, TACTICAL, ENDGAME.",
        "subsections_total": sum(len(v) for v in SECTION_DEFS.values()),
        "engine": engine_name,
        "puzzles": [],
    }
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for idx, ((folder, title, group), p) in enumerate(zip(CATEGORIES, selected), start=1):
            section = p["section_id"]
            puzzle_folder = f"PUZZLE_{idx:02d}_{group}_{section}"
            base = Path(puzzle_folder)
            tmp = OUT / (p["id"] + "_challenge.png")
            render_board(p, title, tmp)
            cover = OUT / (p["id"] + "_cover.png")
            render_cover(p, cover)
            challenge = OUT / (p["id"] + "_challenge.mp4")
            render_reel(p, tmp, challenge, folder)
            solution = OUT / (p["id"] + "_solution.png")
            render_solution_reveal(p, tmp, solution)
            animation = OUT / (p["id"] + "_solution.mp4")
            render_solution_animation(p, animation, folder)

            # Full engine evidence is stored separately from public media.
            evidence = {
                "verified": True,
                "engine": engine_name,
                "depth": DEPTH,
                "verification_summary": p["engine_verification"],
                "puzzle_id": p["id"],
                "section_id": section,
                "main_category": group,
                "fen": p["fen"],
                "original_fen": p["original_fen"],
                "setup_move_uci": p["setup_uci"],
                "solution_uci": p["moves_uci"],
                "solution_san": p["moves_san"],
                "first_move_matches_stockfish_top_move": True,
                "full_solution_legal_replay": True,
                "mate_claim": bool(p.get("is_mate")),
                "themes": p["themes"],
                "rating": p["rating"],
                "popularity": p["popularity"],
                "plays": p["plays"],
            }
            # Validate the evidence against the exact solution before adding to ZIP.
            replay = chess.Board(p["fen"])
            for uci in p["moves_uci"]:
                move = chess.Move.from_uci(uci)
                if move not in replay.legal_moves:
                    raise RuntimeError(f"Legal replay failed before packaging: {p['id']} / {uci}")
                replay.push(move)
            if any(t.startswith("mateIn") or t == "mate" for t in p["themes"]) and not replay.is_checkmate():
                raise RuntimeError(f"Mate claim does not end in checkmate: {p['id']}")
            hook_style, (hook_title, hook_support) = hook_content(p)
            side = "White" if p["puzzle_side"] == chess.WHITE else "Black"
            hashtags = "#OnlinemaniaChessAcademy #ChessPuzzle #DailyChess #ChessChallenge #ChessTactics"
            caption = (
                f"{hook_title}\n\n"
                f"{group} • {p['section_title']} | {side} to play\n"
                "Comment the square 👇\n\n"
                "Answer in pinned comment after 3 hours.\n\n"
                f"{hashtags}\n"
            )
            answer = (
                "PRIVATE ANSWER — DO NOT PUBLISH BEFORE THE REVEAL\n\n"
                f"Puzzle ID: {p['id']}\nFEN: {p['fen']}\n"
                f"Solution UCI: {' '.join(p['moves_uci'])}\n"
                f"Solution SAN: {' '.join(p['moves_san'])}\n"
                f"First move: {p['moves_san'][0]}\n"
            )
            posting = (
                "POSTING GUIDANCE — IST\n"
                "1. Publish puzzle_reel.mp4 with hooked_cover.png.\n"
                "2. Keep the answer hidden for the first 3 hours.\n"
                "3. During the first 3 hours, pin an engagement question, not the answer.\n"
                "4. At +3 hours, publish animated_solution.mp4 to Instagram Stories.\n"
                "5. Replace the initial pinned comment with the answer and solution_image.png.\n"
                "6. Never publish answer.txt or stockfish_verification.json.\n"
            )
            files = {
                "puzzle_reel.mp4": challenge,
                "hooked_cover.png": cover,
                "solution_image.png": solution,
                "animated_solution.mp4": animation,
            }
            for name, path in files.items():
                zf.write(path, (Path(pack_root) / base / name).as_posix())
            zf.writestr((Path(pack_root) / base / "caption.txt").as_posix(), caption)
            zf.writestr((Path(pack_root) / base / "answer.txt").as_posix(), answer)
            zf.writestr((Path(pack_root) / base / "posting_guidance.txt").as_posix(), posting)
            zf.writestr((Path(pack_root) / base / "stockfish_verification.json").as_posix(),
                        json.dumps(evidence, indent=2) + "\n")
            manifest["puzzles"].append({
                "folder": puzzle_folder,
                "category": group,
                "section_id": section,
                "puzzle_id": p["id"],
                "stockfish_verified": True,
                "assets": list(files) + ["caption.txt", "answer.txt",
                                          "posting_guidance.txt", "stockfish_verification.json"],
            })
            for path in (tmp, cover, challenge, solution, animation):
                path.unlink(missing_ok=True)

        if [p["category"] for p in manifest["puzzles"]] != ["MATE", "TACTICAL", "ENDGAME"]:
            raise RuntimeError("Daily manifest category order is invalid.")
        if len({p["section_id"] for p in manifest["puzzles"]}) != 3:
            raise RuntimeError("A subsection was selected more than once today.")
        zf.writestr((Path(pack_root) / "DAILY_MANIFEST.json").as_posix(),
                    json.dumps(manifest, indent=2) + "\n")
    return zip_path

def main():
    ledger = load_ledger()
    pools = collect_candidates()
    section_cycles = ledger.setdefault("section_cycles", {})
    engine = chess.engine.SimpleEngine.popen_uci(shlex.split(ENGINE_PATH))
    try:
        engine.configure({"Hash": 256})
        engine_name = engine.id.get("name", "Stockfish")
        selected = []
        selected_ids, selected_positions, selected_solutions = set(), set(), set()
        target_section = os.getenv("TARGET_SECTION_ID", "").strip()
        for folder, group_title, group in CATEGORIES:
            sections = SECTION_DEFS[group]
            if target_section:
                matching = [section for section in sections if section[0] == target_section]
                if group == "MATE" and not matching:
                    raise RuntimeError(f"TARGET_SECTION_ID {target_section!r} is not a Mate subsection.")
                ordered = matching if matching else sections
            else:
                # Each group has its own shuffled section bag. Every subsection is
                # attempted once per cycle before a fresh random order is created.
                state = section_cycles.setdefault(group, {})
                order = state.get("order", [])
                cursor = int(state.get("cursor", 0))
                section_ids = [item[0] for item in sections]
                if sorted(order) != sorted(section_ids) or cursor >= len(order):
                    cycle = int(state.get("cycle", 0)) + (1 if order else 0)
                    order = section_ids[:]
                    random.Random(f"{datetime.now(ZoneInfo('Asia/Kolkata')).date()}:{group}:{cycle}").shuffle(order)
                    cursor = 0
                    state["cycle"] = cycle
                    state["order"] = order
                section_map = {item[0]: item for item in sections}
                ordered = [section_map[sid] for sid in order[cursor:]]
            accepted = None
            accepted_index = None
            for section_id, section_title, matcher in ordered:
                candidates = list(pools.get(section_id, []))
                day_seed = datetime.now(timezone.utc).strftime("%Y-%m-%d") + section_id
                tie_rng = random.Random(day_seed)
                candidates.sort(key=lambda p: (candidate_quality_score(p), tie_rng.random()), reverse=True)
                for p in candidates:
                    if p["id"] in selected_ids or p["position_sig"] in selected_positions or p["solution_sig"] in selected_solutions:
                        continue
                    if not matcher(p):
                        continue
                    ok, note = engine_verify(p, engine)
                    if ok:
                        accepted = dict(p)
                        accepted["section_id"] = section_id
                        accepted["section_title"] = section_title
                        accepted["main_group"] = group
                        accepted["engine_verification"] = note
                        accepted_index = sections.index((section_id, section_title, matcher))
                        break
                if accepted:
                    break
            if not accepted:
                raise RuntimeError(f"No puzzle passed strict Stockfish checks for any {group} subsection; refusing to publish.")
            selected.append(accepted)
            selected_ids.add(accepted["id"])
            selected_positions.add(accepted["position_sig"])
            selected_solutions.add(accepted["solution_sig"])
            if not target_section:
                state["cursor"] = order.index(accepted["section_id"]) + 1
            print(f"PASS {group} / {accepted['section_title']}: {accepted['id']} — {accepted['engine_verification']}")
    finally:
        engine.quit()

    ids = list(ledger.get("used_ids", []))
    pos = list(ledger.get("used_positions", []))
    sols = list(ledger.get("used_solutions", []))
    for p in selected:
        ids.append(p["id"]); pos.append(p["position_sig"]); sols.append(p["solution_sig"])
    ledger.update({
        "schema_version": 2,
        "used_ids": ids[-50000:],
        "used_positions": pos[-50000:],
        "used_solutions": sols[-50000:],
        "section_cycles": section_cycles,
        "last_generated_utc": datetime.now(timezone.utc).isoformat()
    })
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    LEDGER.write_text(json.dumps(ledger, indent=2) + "\\n", encoding="utf-8")
    zip_path = write_pack(selected, engine_name)
    print(f"SUCCESS: {zip_path} ({zip_path.stat().st_size:,} bytes)")
    print("Exactly three puzzles: one Mate, one Tactical, one Endgame; all Stockfish-verified.")
    print("Subsections are randomly shuffled per group; every subsection is attempted once per cycle. Used IDs, positions and solutions remain excluded.")

if __name__ == "__main__":
    main()