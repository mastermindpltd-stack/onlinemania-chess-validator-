#!/usr/bin/env python3
"""Build four verified daily puzzle folders from the official Lichess puzzle dump."""
from __future__ import annotations
import csv, io, json, os, random, sys, hashlib, zipfile, shlex, subprocess, math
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
DEPTH = int(os.getenv("ENGINE_DEPTH", "15"))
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
    ("01_MATE_IN_2_SACRIFICE", "Mate in 2",
     lambda t: "mateIn2" in t and "sacrifice" in t),
    ("02_QUEEN_SACRIFICE", "Queen Sacrifice",
     lambda t: "sacrifice" in t),
    ("03_ENDGAME", "Endgame Puzzle", endgame_eligible),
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
    pools = {name: [] for name, _, _ in CATEGORIES}
    rng = random.Random(datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    dctx = zstd.ZstdDecompressor()
    count = 0
    category_seen = {name: 0 for name, _, _ in CATEGORIES}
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
                for name, _, matcher in CATEGORIES:
                    if matcher(themes) and (name != "02_QUEEN_SACRIFICE" or queen_sacrifice_eligible(p)):
                        pool = pools[name]
                        category_seen[name] += 1
                        if len(pool) < POOL_PER_CATEGORY:
                            pool.append(p)
                        else:
                            j = rng.randrange(category_seen[name])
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
        # Verify the complete principal variation, including opponent replies.
        for idx, uci in enumerate(p["moves_uci"]):
            expected_move = chess.Move.from_uci(uci)
            if expected_move not in board.legal_moves:
                return False, "Illegal move found during replay"
            line_info = engine.analyse(board, chess.engine.Limit(depth=max(12, DEPTH - 2)))
            if not line_info.get("pv") or line_info["pv"][0] != expected_move:
                return False, f"Engine line mismatch at ply {idx + 1}"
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

    # Match the public poster's board geometry. Use a slim red arrow and repaint pieces above it.
    left, top, size = 78, 505, 924
    cell = size // 8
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
    d.line((sx,sy,ex,ey), fill="#A30D18", width=7)
    head = 18
    p1 = (ex-head*math.cos(angle-math.pi/6), ey-head*math.sin(angle-math.pi/6))
    p2 = (ex-head*math.cos(angle+math.pi/6), ey-head*math.sin(angle+math.pi/6))
    d.polygon([(ex,ey),p1,p2], fill="#D71928", outline="#FFE0A6")
    for sq in (first.from_square, first.to_square):
        sf, sr = chess.square_file(sq), chess.square_rank(sq)
        bx, by = left+sf*cell, top+(7-sr)*cell
        d.rounded_rectangle((bx+5,by+5,bx+cell-5,by+cell-5),
                            radius=8, outline="#D71928", width=3)

    # Restore every piece on top of the arrow: the visual cue can never cover a piece.
    for sq, piece in board.piece_map().items():
        sf, sr = chess.square_file(sq), chess.square_rank(sq)
        x, y = left+sf*cell, top+(7-sr)*cell
        code = ("w" if piece.color else "b") + {
            chess.KING:"K", chess.QUEEN:"Q", chess.ROOK:"R",
            chess.BISHOP:"B", chess.KNIGHT:"N", chess.PAWN:"P"
        }[piece.piece_type]
        sprite = render_piece(code, 116).convert("RGBA")
        px, py = x+(cell-sprite.width)//2, y+(cell-sprite.height)//2-2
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

    # Format the complete verified SAN continuation in normal chess notation.
    line_board = board.copy()
    line_parts = []
    for idx, (mv, move_san) in enumerate(zip(moves[:8], sans[:8])):
        if line_board.turn == chess.WHITE:
            line_parts.append(f"{line_board.fullmove_number}. {move_san}")
        else:
            if idx == 0:
                line_parts.append(f"{line_board.fullmove_number}... {move_san}")
            else:
                line_parts.append(move_san)
        line_board.push(mv)
    move_line = " ".join(line_parts)

    # Cover the old CTA/handle completely in the reveal version; no ghost text behind panels.
    d = ImageDraw.Draw(im)
    d.rectangle((0,1470,W,H), fill="#022418")
    d.rounded_rectangle((70,1490,1010,1585), radius=22,
                        fill="#8E111B", outline="#E6B94F", width=4)
    d.text((112,1537),"KEY MOVE",font=font(28,True),fill="#FFFFFF",anchor="lm")
    d.text((968,1537),san,font=font(40,True),fill="#FFE5A6",anchor="rm")

    # Teaching panel: one clear reason, then the actual forcing line.
    d.rounded_rectangle((55,1605,1025,1888), radius=26,
                        fill="#052A1E", outline="#E6B94F", width=4)
    d.rounded_rectangle((82,1624,350,1680), radius=18,
                        fill="#8E111B", outline="#E6B94F", width=2)
    d.text((216,1635),"WHY IT WORKS",font=font(25,True),fill="#FFFFFF",anchor="mt")
    import textwrap
    wrapped = textwrap.wrap(reason, width=66) or [reason]
    yy = 1700
    for line in wrapped[:3]:
        d.text((88,yy),line,font=font(22,True),fill="#FFFFFF",anchor="lt")
        yy += 31
    d.text((88,1800),"BEST PLAY:",font=font(20,True),fill="#FFD66B",anchor="lt")
    line_wrapped = textwrap.wrap(move_line, width=75) or [move_line]
    for idx, line in enumerate(line_wrapped[:2]):
        d.text((235,1798+idx*27),line,font=font(19,True),fill="#FFFFFF",anchor="lt")
    im.save(target,format="PNG",optimize=True)

def render_reel(p, puzzle_image, target, folder):
    """Render a hook-led public challenge Reel; never reveal the solution in the video."""
    W, H, FPS, DURATION = 720, 1280, 12, 15
    hooks = {
        "01_MATE_IN_2_SACRIFICE": "ONLY ONE MOVE FORCES MATE IN 2!",
        "02_QUEEN_SACRIFICE": "WOULD YOU SACRIFICE YOUR QUEEN?",
        "03_ENDGAME": "THIS ENDGAME LOOKS DRAWN… FIND THE WIN!",
    }
    hook = hooks.get(folder, "CAN YOU FIND THE WINNING MOVE?")
    source = Image.open(puzzle_image).convert("RGB")
    # Use the supplied approved wooden puzzle artwork as the central visual.
    source.thumbnail((680, 1000), Image.Resampling.LANCZOS)
    base = Image.new("RGB", (W, H), "#06291D")
    base.paste(source, ((W-source.width)//2, 155))
    frames_dir = target.with_name(target.stem + "_frames")
    frames_dir.mkdir(parents=True, exist_ok=True)
    import textwrap
    for frame_no in range(FPS*DURATION):
        frame = base.copy()
        d = ImageDraw.Draw(frame)
        d.rounded_rectangle((18, 12, W-18, 142), radius=22, fill="#082F22", outline="#D7AD54", width=3)
        lines = textwrap.wrap(hook, width=35)[:2]
        for line_no, line in enumerate(lines):
            d.text((W//2, 35+line_no*42), line, font=font(29 if len(lines)==1 else 25, True), fill="#FFE2A0", anchor="mt")
        d.rounded_rectangle((30, 1165, W-30, 1260), radius=20, fill="#082F22", outline="#D7AD54", width=3)
        elapsed = frame_no / FPS
        if elapsed < 3:
            prompt = "PAUSE — STUDY THE POSITION"
        elif elapsed < 10:
            prompt = "COMMENT YOUR MOVE BELOW"
        elif elapsed < 14:
            prompt = f"{max(1, 5-int(elapsed-10))}  •  THINK FAST!"
        else:
            prompt = "FOLLOW @maniachessindia"
        d.text((W//2, 1194), prompt, font=font(24, True), fill="#FFFFFF", anchor="mt")
        frame.save(frames_dir/f"frame_{frame_no:04d}.jpg", quality=88)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(FPS),
                    "-i", str(frames_dir/"frame_%04d.jpg"), "-t", str(DURATION),
                    "-vf", "format=yuv420p", "-c:v", "libx264", "-preset", "ultrafast",
                    "-crf", "21", "-movflags", "+faststart", str(target)], check=True)
    import shutil
    shutil.rmtree(frames_dir, ignore_errors=True)
    return

    W, H, FPS = 720, 1280, 12
    board_left, board_top, board_size = 44, 248, 632
    cell = board_size // 8
    gold, navy, light, dark = "#D7AD54", "#06291D", "#E8EDF7", "#536B96"
    source_board = chess.Board(p["fen"])
    moves = [chess.Move.from_uci(u) for u in p["moves_uci"]]
    # Re-check the entire line immediately before rendering. Never animate an illegal move.
    check = source_board.copy()
    for move in moves:
        if move not in check.legal_moves:
            raise RuntimeError(f"Refusing to render illegal solution move: {move.uci()}")
        check.push(move)
    if len(moves) != len(p["moves_san"]):
        raise RuntimeError("Solution SAN/UCI lengths differ; refusing to render.")
    silent_path = target.with_name(target.stem + "_silent.mp4")
    audio_path = target.with_suffix(".wav")
    proc = subprocess.Popen(
        ["ffmpeg", "-y", "-f", "rawvideo", "-vcodec", "rawvideo", "-pix_fmt", "rgb24",
         "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-an", "-c:v", "libx264",
         "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(silent_path)],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
    )

    def draw_frame(board, move_no, total, san, moving=None, highlight=None, header="SOLUTION REVEAL"):
        frame = Image.new("RGB", (W, H), navy)
        d = ImageDraw.Draw(frame)
        logo=load_brand_logo()
        logo.thumbnail((235,156),Image.Resampling.LANCZOS)
        frame.paste(logo,((W-logo.width)//2,10))
        d = ImageDraw.Draw(frame)
        d.text((W//2, 168), header, font=font(32, True), fill="#F4E4BF", anchor="mt")
        d.rounded_rectangle((board_left-14, board_top-14, board_left+board_size+14, board_top+board_size+14), radius=18, fill="#8A4D20", outline=gold, width=5)
        d.rounded_rectangle((board_left-7, board_top-7, board_left+board_size+7, board_top+board_size+7), radius=13, fill="#3A1D0D", outline="#E8BD73", width=3)
        for rank in range(7, -1, -1):
            for file in range(8):
                x = board_left + file*cell
                y = board_top + (7-rank)*cell
                sq = chess.square(file, rank)
                is_light=(rank+file)%2==1
                tile=wood_tile(is_light,cell,rank*8+file).copy()
                if highlight and sq in highlight:
                    overlay=Image.new("RGB",(cell,cell),"#D9B34D")
                    tile=Image.blend(tile,overlay,0.48)
                frame.paste(tile,(x,y))
                piece = board.piece_at(sq)
                if piece:
                    if moving and sq == moving["from_sq"]:
                        continue
                    code = ("w" if piece.color else "b") + {chess.KING:"K",chess.QUEEN:"Q",chess.ROOK:"R",chess.BISHOP:"B",chess.KNIGHT:"N",chess.PAWN:"P"}[piece.piece_type]
                    sprite = render_piece(code, 88)
                    px = x+(cell-sprite.width)//2
                    py = y+(cell-sprite.height)//2+2
                    frame.paste(sprite,(px,py),sprite)
        if moving:
            piece = moving["piece"]
            code = ("w" if piece.color else "b") + {chess.KING:"K",chess.QUEEN:"Q",chess.ROOK:"R",chess.BISHOP:"B",chess.KNIGHT:"N",chess.PAWN:"P"}[piece.piece_type]
            sprite = render_piece(code, 88)
            px = int(moving["x"]-sprite.width/2)
            py = int(moving["y"]-sprite.height/2+2)
            frame.paste(sprite,(px,py),sprite)
        for file in range(8):
            d.text((board_left+file*cell+cell//2, board_top+board_size+9), "abcdefgh"[file], font=font(17,True), fill="#F7F8FC", anchor="mt")
        for row in range(8):
            d.text((board_left-18, board_top+row*cell+cell//2), str(8-row), font=font(17,True), fill="#F7F8FC", anchor="mm")
        d.rounded_rectangle((35, 1005, 685, 1218), radius=24, fill="#0A3A28", outline=gold, width=3)
        d.text((W//2, 1024), f"MOVE {move_no} / {total}" if total else "FIND THE BEST MOVE", font=font(20,True), fill=gold, anchor="mt")
        # Wrap long challenge/solution labels into centered lines inside the panel.
        # Keep the full gambit prompt readable on narrow mobile screens.
        label = san or "Watch the solution"
        label_size = 29
        wrapped = []
        while label_size >= 19:
            label_font = font(label_size, True)
            wrapped = []
            current = ""
            for word in label.split():
                candidate = f"{current} {word}".strip()
                if current and d.textbbox((0, 0), candidate, font=label_font)[2] > 610:
                    wrapped.append(current)
                    current = word
                else:
                    current = candidate
            if current:
                wrapped.append(current)
            if len(wrapped) <= 2 and all(d.textbbox((0, 0), line, font=label_font)[2] <= 610 for line in wrapped):
                break
            label_size -= 1
        line_gap = label_size + 7
        first_y = 1074 - ((len(wrapped)-1) * line_gap // 2)
        for line_no, line in enumerate(wrapped):
            d.text((W//2, first_y + line_no*line_gap), line, font=font(label_size,True),
                   fill="#FFFFFF", anchor="mt")
        d.text((W//2, 1152), "FOLLOW @maniachessindia", font=font(20,True), fill=gold, anchor="mt")
        return frame

    def write(frame):
        proc.stdin.write(frame.tobytes())

    try:
        # Public challenge hold first: keep the solution hidden before the reveal.
        side_to_play = "WHITE" if source_board.turn == chess.WHITE else "BLACK"
        # Use the pack category, not incidental overlapping Lichess themes.
        # This prevents a fork/endgame/gambit puzzle carrying a mate theme from
        # being mislabeled as a checkmate challenge.
        challenge_by_folder = {
            "01_MATE_IN_2_SACRIFICE": "MATE IN 2 — CAN YOU FIND IT?",
            "02_QUEEN_SACRIFICE": "WOULD YOU SACRIFICE YOUR QUEEN?",
            "03_ENDGAME": "THIS ENDGAME LOOKS DRAWN — FIND THE WIN!",
        }
        category_label = challenge_by_folder.get(folder, "BEST MOVE")
        if folder == "01_MATE_IN_2_SACRIFICE":
            if "mateIn2" not in p["themes"] or "sacrifice" not in p["themes"]:
                raise RuntimeError("Mate-in-2 sacrifice category tags do not match the selected puzzle.")
        if folder == "02_QUEEN_SACRIFICE" and not queen_sacrifice_eligible(p):
            raise RuntimeError("Queen-sacrifice category requires a sacrifice-tagged queen offer that can be captured.")
        if folder == "03_ENDGAME" and not endgame_eligible(set(p["themes"])):
            raise RuntimeError("Endgame category requires an explicit Lichess endgame theme.")
        challenge_text = f"{side_to_play} TO PLAY — FIND THE {category_label}"
        # Hold the untouched puzzle position for three seconds before any solution move.
        for _ in range(FPS*3):
            write(draw_frame(source_board, 0, len(moves), challenge_text,
                             header="CAN YOU SOLVE THIS?"))
        board = source_board.copy()
        for idx, move in enumerate(moves):
            moving_piece = board.piece_at(move.from_square)
            if moving_piece is None:
                raise RuntimeError("Missing moving piece while rendering verified line.")
            san = board.san(move)
            from_file, from_rank = chess.square_file(move.from_square), chess.square_rank(move.from_square)
            to_file, to_rank = chess.square_file(move.to_square), chess.square_rank(move.to_square)
            x1 = board_left + (from_file+0.5)*cell
            y1 = board_top + (7-from_rank+0.5)*cell
            x2 = board_left + (to_file+0.5)*cell
            y2 = board_top + (7-to_rank+0.5)*cell
            # Smooth interpolation: the actual piece sprite travels between the two square centers.
            for frame_idx in range(10):
                t = frame_idx/9
                eased = t*t*(3-2*t)
                moving = {"from_sq":move.from_square,"piece":moving_piece,
                          "x":x1+(x2-x1)*eased,"y":y1+(y2-y1)*eased}
                write(draw_frame(board, idx+1, len(moves), san, moving,
                                 {move.from_square,move.to_square}, header="SOLUTION REVEAL"))
            board.push(move)
            for _ in range(5):
                write(draw_frame(board, idx+1, len(moves), san,
                                 highlight={move.from_square,move.to_square}, header="PIECE IN MOTION"))
        for _ in range(FPS*2):
            write(draw_frame(board, len(moves), len(moves), " ".join(p["moves_san"]),
                             header="SOLUTION COMPLETE"))
        proc.stdin.close()
        err = proc.stderr.read().decode("utf-8", "replace")
        code = proc.wait()
        if code != 0:
            raise RuntimeError("ffmpeg animated solution render failed: " + err[-1200:])
        # Locally generated wooden-style chess-piece movement and capture SFX.
        move_sfx = os.environ.get("CHESS_MOVE_SFX", "assets/sfx/chess-move.wav")
        capture_sfx = os.environ.get("CHESS_CAPTURE_SFX", "assets/sfx/chess-capture.wav")
        if not Path(move_sfx).is_file() or not Path(capture_sfx).is_file():
            raise RuntimeError("Required local chess movement/capture SFX assets are missing.")
        # Place the sound at the landing frame of each animated move (10 travel + 5 hold frames).
        inputs = ["-i", str(silent_path)]
        filters = []
        labels = []
        for idx, move in enumerate(moves):
            board_at_move = source_board.copy()
            for previous in moves[:idx]:
                board_at_move.push(previous)
            is_capture = board_at_move.is_capture(move)
            asset = capture_sfx if is_capture else move_sfx
            inputs += ["-i", asset]
            input_no = idx + 1
            delay_ms = int((2.0 + (idx * 15 + 10) / FPS) * 1000)
            label = f"a{idx}"
            filters.append(f"[{input_no}:a]adelay={delay_ms}|{delay_ms},volume=0.92[{label}]")
            labels.append(f"[{label}]")
        # Pad the mixed SFX track so a short final sound cannot truncate the
        # video; -shortest will then end on the full video duration.
        filters.append("".join(labels) + f"amix=inputs={len(labels)}:duration=longest:normalize=0,alimiter=limit=0.95,apad[aout]")
        mux = subprocess.run(
            ["ffmpeg", "-y", *inputs, "-filter_complex", ";".join(filters),
             "-map", "0:v:0", "-map", "[aout]", "-c:v", "copy", "-c:a", "aac",
             "-b:a", "160k", "-shortest", "-movflags", "+faststart", str(target)],
            capture_output=True, text=True
        )
        if mux.returncode != 0:
            raise RuntimeError("ffmpeg real SFX mux failed: " + mux.stderr[-1600:])
        silent_path.unlink(missing_ok=True)
    finally:
        if proc.poll() is None:
            proc.kill()

WOOD_CACHE = {}

def wood_tile(light, size=112, seed=0):
    """Create warm, clean wood grain without repetitive horizontal stripe bands."""
    key=(light,size,seed)
    if key in WOOD_CACHE: return WOOD_CACHE[key]
    import random
    rng=random.Random(seed + (1 if light else 97))
    base=(246,194,119) if light else (111,52,24)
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
    """Render the approved ONLINEMANIA premium poster: centered brand, bold turn prompt, 3D wood board."""
    W, H = 1080, 1920
    forest = (2, 34, 24)
    gold = "#E6B94F"
    gold_hi = "#FFD977"
    sand = "#F6E7BD"
    im = Image.new("RGB", (W, H), forest)
    d = ImageDraw.Draw(im)

    # Rich forest-green background and double gold frame.
    for y in range(H):
        t = abs(y - H * 0.48) / (H * 0.60)
        shade = max(0, int(17 * (1 - min(1, t))))
        d.line((0, y, W, y), fill=(forest[0], forest[1] + shade, forest[2] + shade // 2))
    d.rounded_rectangle((18, 18, W-18, H-18), radius=32, outline=gold, width=4)
    d.rounded_rectangle((28, 28, W-28, H-28), radius=27, outline="#805B22", width=2)

    # Center the official, untouched academy logo as in the approved preview.
    logo = load_brand_logo().convert("RGB")
    logo.thumbnail((500, 205), Image.Resampling.LANCZOS)
    im.paste(logo, ((W-logo.width)//2, 28))
    d = ImageDraw.Draw(im)

    folder = next((name for name, t, _ in CATEGORIES if t == title), "")
    category_titles = {
        "01_MATE_IN_2_SACRIFICE": "MATE IN 2  •  FIND THE FIRST MOVE",
        "02_QUEEN_SACRIFICE": "WOULD YOU SACRIFICE YOUR QUEEN?",
        "03_ENDGAME": "THIS ENDGAME LOOKS DRAWN…",
    }
    label = category_titles.get(folder, title.upper())
    # Category remains, but the separate puzzle-number badge is intentionally removed.
    d.rounded_rectangle((112, 245, 968, 330), radius=30, fill="#071F18", outline=gold_hi, width=5)
    d.rounded_rectangle((123, 255, 957, 320), radius=23, outline="#8D6427", width=2)
    d.text((540, 263), label, font=font(36, True), fill=gold_hi, anchor="mt")

    # Make the actual side-to-play instruction the strongest, unmistakable callout.
    side = "WHITE" if p["puzzle_side"] == chess.WHITE else "BLACK"
    prompt_box = (55, 355, 1025, 465)
    d.rounded_rectangle(prompt_box, radius=34, fill="#071F18", outline=gold_hi, width=6)
    d.rounded_rectangle((66, 366, 1014, 454), radius=27, fill="#0B2B20", outline="#A8792D", width=2)
    d.rounded_rectangle((72, 372, 530, 448), radius=20, fill="#781D12" if side == "BLACK" else "#183F73")
    d.text((300, 382), f"{side} TO PLAY", font=font(47, True), fill="#FFFFFF", anchor="mt")
    d.text((770, 382), "FIND THE BEST MOVE", font=font(37, True), fill=gold_hi, anchor="mt")

    # Large framed wooden board; retain enough space for coordinates and CTA.
    left, top, size = 78, 505, 924
    cell = size // 8
    d.rounded_rectangle((left-45, top-45, left+size+45, top+size+45),
                        radius=38, fill="#160A04", outline="#A76525", width=10)
    d.rounded_rectangle((left-31, top-31, left+size+31, top+size+31),
                        radius=30, fill="#5A2B10", outline=gold, width=7)
    d.rounded_rectangle((left-19, top-19, left+size+19, top+size+19),
                        radius=23, fill="#261006", outline="#F0C875", width=4)
    board = chess.Board(p["fen"])
    for rank in range(7, -1, -1):
        for file in range(8):
            x = left + file * cell
            y = top + (7-rank) * cell
            sq = chess.square(file, rank)
            tile = wood_tile((rank+file) % 2 == 1, cell, rank*8+file)
            im.paste(tile, (x, y))
            piece = board.piece_at(sq)
            if piece:
                code = ("w" if piece.color else "b") + {
                    chess.KING:"K", chess.QUEEN:"Q", chess.ROOK:"R",
                    chess.BISHOP:"B", chess.KNIGHT:"N", chess.PAWN:"P"
                }[piece.piece_type]
                sprite = render_piece(code, 116).convert("RGBA")
                # Build a stronger raised Staunton treatment from the piece silhouette:
                # deep offset contact shadow, dark lower bevel, bright upper rim and a soft gloss.
                from PIL import ImageFilter, ImageChops
                mask = sprite.getchannel("A")
                px = x + (cell-sprite.width)//2
                py = y + (cell-sprite.height)//2 - 2

                shadow = Image.new("RGBA", sprite.size, (18, 8, 3, 0))
                shadow.putalpha(mask.point(lambda a: int(a * 0.72)))
                shadow = shadow.filter(ImageFilter.GaussianBlur(5))
                im.paste(shadow, (px+5, py+8), shadow)

                expanded = mask.filter(ImageFilter.MaxFilter(9))
                contracted = mask.filter(ImageFilter.MinFilter(5))
                bevel = ImageChops.subtract(expanded, contracted)
                dark_rim = Image.new("RGBA", sprite.size, (27, 13, 5, 0))
                dark_rim.putalpha(bevel.point(lambda a: int(a * 0.82)))
                im.paste(dark_rim, (px+1, py+3), dark_rim)

                # Directional edge lighting: light from upper-left, deeper shade at lower-right.
                upper = ImageChops.subtract(mask, ImageChops.offset(mask, 0, 3))
                lower = ImageChops.subtract(mask, ImageChops.offset(mask, 0, -3))
                hi = Image.new("RGBA", sprite.size, (255, 245, 218, 0))
                hi.putalpha(upper.point(lambda a: int(a * 0.72)))
                lo = Image.new("RGBA", sprite.size, (12, 8, 5, 0))
                lo.putalpha(lower.point(lambda a: int(a * 0.55)))
                im.paste(lo, (px+1, py+2), lo)
                im.paste(sprite, (px, py), sprite)
                im.paste(hi, (px-2, py-2), hi)

                # Small glossy highlight across the crown makes the silhouette read as polished wood/ivory.
                gloss = Image.new("RGBA", sprite.size, (255, 255, 255, 0))
                gloss_mask = mask.filter(ImageFilter.GaussianBlur(1)).point(lambda a: int(a * 0.10))
                gloss.putalpha(gloss_mask)
                im.paste(gloss, (px-3, py-3), gloss)

    d = ImageDraw.Draw(im)
    # Standard chess coordinates only: files along the bottom, ranks on the left.
    coord_font = font(34, True)
    for file in range(8):
        cx = left + file*cell + cell//2
        d.text((cx, top+size+12), "abcdefgh"[file], font=coord_font, fill=sand,
               anchor="mt", stroke_width=2, stroke_fill="#071F18")
    for row in range(8):
        cy = top + row*cell + cell//2
        d.text((left-24, cy), str(8-row), font=coord_font, fill=sand,
               anchor="mm", stroke_width=2, stroke_fill="#071F18")

    # Strong, simple CTA; public puzzle image never contains the solution.
    d.rounded_rectangle((92, 1510, 988, 1635), radius=32, fill="#061F18", outline=gold_hi, width=5)
    d.text((540, 1548), "CAN YOU SOLVE THIS POSITION?", font=font(36, True), fill="#FFFFFF", anchor="mt")
    d.text((540, 1595), "COMMENT YOUR MOVE  •  FOLLOW FOR DAILY CHESS",
           font=font(22, True), fill=gold_hi, anchor="mt")
    d.text((540, 1685), "@maniachessindia", font=font(25, True), fill=sand, anchor="mt")
    im.save(target, format="PNG", optimize=True)

def validate_selected_categories(selected):
    """Fail closed when a selected puzzle cannot prove its advertised category."""
    if len(selected) != len(CATEGORIES):
        raise RuntimeError(f"Expected {len(CATEGORIES)} category puzzles, got {len(selected)}.")
    by_folder = {folder: puzzle for (folder, _, _), puzzle in zip(CATEGORIES, selected)}
    p1 = set(by_folder["01_MATE_IN_2_SACRIFICE"].get("themes", []))
    if not {"mateIn2", "sacrifice"}.issubset(p1):
        raise RuntimeError("Category 01 requires explicit mateIn2 and sacrifice themes.")
    p2 = by_folder["02_QUEEN_SACRIFICE"]
    if not queen_sacrifice_eligible(p2):
        raise RuntimeError("Category 02 requires a verifiable queen sacrifice.")
    p3 = set(by_folder["03_ENDGAME"].get("themes", []))
    if not endgame_eligible(p3):
        raise RuntimeError("Category 03 requires an explicit endgame theme.")
    return True


def write_pack(selected, engine_name):
    validate_selected_categories(selected)
    OUT.mkdir(parents=True,exist_ok=True)
    day = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%Y-%m-%d")
    zip_path = OUT / f"OMDP{datetime.now(ZoneInfo('Asia/Kolkata')).strftime('%d%m%y')}.zip"
    with zipfile.ZipFile(zip_path,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=6) as zf:
        for (folder,title,_),p in zip(CATEGORIES,selected):
            base = Path(folder)
            tmp = OUT / (p["id"] + ".png")
            render_board(p,title,tmp)
            zf.write(tmp, (base/"puzzle_image.png").as_posix())
            solution_path = OUT / (p["id"] + "_solution.png")
            render_solution_reveal(p, tmp, solution_path)
            zf.write(solution_path, (base/"solution_reveal.png").as_posix())
            reel_path = OUT / (p["id"] + "_reel.mp4")
            render_reel(p, tmp, reel_path, folder)
            zf.write(reel_path, (base/"reel.mp4").as_posix())
            solution_path.unlink(missing_ok=True)
            reel_path.unlink(missing_ok=True)
            tmp.unlink(missing_ok=True)
            posting = {
                "01_MATE_IN_2_SACRIFICE": {
                    "time": "09:00 AM IST",
                    "cover": "MATE IN 2 — FIND THE FIRST MOVE",
                    "hook": "ONLY ONE FIRST MOVE FORCES MATE IN TWO!",
                    "prompt": "Find the first move that forces checkmate in two."
                },
                "02_QUEEN_SACRIFICE": {
                    "time": "01:00 PM IST",
                    "cover": "WOULD YOU SACRIFICE YOUR QUEEN?",
                    "hook": "GIVE UP YOUR QUEEN — BUT CAN YOU SEE WHY?",
                    "prompt": "Find the queen offer and calculate the winning continuation."
                },
                "03_ENDGAME": {
                    "time": "05:00 PM IST",
                    "cover": "THIS ENDGAME LOOKS DRAWN…",
                    "hook": "ONE PRECISE MOVE CAN CHANGE EVERYTHING.",
                    "prompt": "Find the best endgame move. Calculate the king and pawn structure carefully."
                },
            }.get(folder, {"time": "07:00 PM IST", "cover": title.upper(), "hook": "CAN YOU FIND THE BEST MOVE?", "prompt": "Find the best move."})
            side = "White" if p["puzzle_side"] == chess.WHITE else "Black"
            hashtags = "#OnlinemaniaChessAcademy #ChessPuzzle #DailyChess #ChessChallenge #ChessTactics #ChessTraining #ChessReels #LearnChess #ChessCommunity"
            caption = (
                f"ONLINEMANIA CHESS ACADEMY | DAILY PUZZLE\n"
                f"COVER TITLE: {posting['cover']}\n"
                f"POST TIME: {posting['time']}\n"
                f"HOOK: {posting['hook']}\n\n"
                f"{side} to play. {posting['prompt']}\n\n"
                "Pause the Reel and calculate before commenting.\n"
                "Comment your move (not just the piece name).\n"
                "Challenge a friend and compare your answers!\n\n"
                "FOLLOW @maniachessindia for daily chess challenges.\n\n"
                f"HASHTAGS: {hashtags}\n\n"
                "REVEAL PLAN: Keep the solution hidden in the Reel and public cover. "
                "After 3 hours, post the solution reveal image to Instagram Stories; "
                "share the full line only in the reveal. Pin a comment asking viewers to explain their calculation.\n"
            )
            zf.writestr((base/"caption.txt").as_posix(),caption)
            zf.writestr((base/"cover_title.txt").as_posix(), posting["cover"] + "\n")
            zf.writestr((base/"reveal_timing.txt").as_posix(),
                f"Suggested post time: {posting['time']}\n"
                "Keep the solution hidden for the first 3 hours.\n"
                "At +3 hours: publish solution_reveal.png to Instagram Stories.\n"
                "Do not put the answer in the public Reel caption or cover.\n")
            answer = (
                "PRIVATE ANSWER — DO NOT POST WITH THE PUBLIC IMAGE\n\n"
                f"Puzzle ID: {p['id']}\nOriginal Lichess FEN: {p['original_fen']}\n"
                f"Puzzle FEN (after opponent setup move): {p['fen']}\n"
                f"Opponent setup move (UCI): {p['setup_uci']}\n"
                f"Solution UCI: {' '.join(p['moves_uci'])}\n"
                f"Solution SAN: {' '.join(p['moves_san'])}\n"
                f"Themes: {' '.join(p['themes'])}\nRating: {p['rating']}\n"
                f"Popularity: {p['popularity']}\nPlays: {p['plays']}\n"
                f"Verification: {p['engine_verification']}\n"
            )
            zf.writestr((base/"answer.txt").as_posix(),answer)
            source = (
                "Source: Official Lichess open puzzle database (CC0)\n"
                f"Puzzle ID: {p['id']}\nGame: {p['game_url']}\n"
                f"Engine: {engine_name}\nVerification: {p['engine_verification']}\n"
            )
            zf.writestr((base/"source.txt").as_posix(),source)
        zf.writestr("00_DAILY_POSTING_GUIDE.txt",
            "ONLINEMANIA CHESS ACADEMY — DAILY POSTING GUIDE\n"
            f"Pack date: {day}\n\n"
            "Suggested Instagram schedule (IST):\n"
            "09:00 AM — Mate in 2\n"
            "01:00 PM — Queen Sacrifice\n"
            "05:00 PM — Endgame Puzzle\n"
            "09:30 PM — Famous Full Game Reel (separate 09:00 PM generation)\n\n"
            "For each category, use caption.txt, cover_title.txt and reveal_timing.txt.\n"
            "Keep answer.txt private. Do not publish it.\n"
            "Use puzzle_image.png and reel.mp4 for the public challenge; use solution_reveal.png only at reveal time.\n"
            "Suggested reveal: 3 hours after each post, via Instagram Stories.\n"
            "Every puzzle is selected from the Lichess database and checked by the configured Stockfish validation pipeline.\n"
        )
    return zip_path

def main():
    ledger = load_ledger()
    pools = collect_candidates()
    engine = chess.engine.SimpleEngine.popen_uci(shlex.split(ENGINE_PATH))
    try:
        engine.configure({"Hash": 256})
        engine_name = engine.id.get("name","Stockfish")
        selected = []
        selected_ids = set()
        selected_positions = set()
        selected_solutions = set()
        for name,title,_ in CATEGORIES:
            candidates = pools[name]
            day_seed = datetime.now(timezone.utc).strftime("%Y-%m-%d") + name
            tie_rng = random.Random(day_seed)
            candidates.sort(key=lambda p: (candidate_quality_score(p), tie_rng.random()), reverse=True)
            accepted = None
            for p in candidates:
                if p["id"] in selected_ids or p["position_sig"] in selected_positions or p["solution_sig"] in selected_solutions:
                    continue
                ok, note = engine_verify(p,engine)
                if ok:
                    p["engine_verification"] = note
                    accepted = p
                    break
            if not accepted:
                raise RuntimeError(f"No puzzle passed strict engine checks for {name}; refusing to publish an unverified puzzle.")
            selected.append(accepted)
            selected_ids.add(accepted["id"])
            selected_positions.add(accepted["position_sig"])
            selected_solutions.add(accepted["solution_sig"])
            print(f"PASS {name}: {accepted['id']} — {accepted['engine_verification']}")
    finally:
        engine.quit()
    ids = list(ledger.get("used_ids",[]))
    pos = list(ledger.get("used_positions",[]))
    sols = list(ledger.get("used_solutions",[]))
    for p in selected:
        ids.append(p["id"]); pos.append(p["position_sig"]); sols.append(p["solution_sig"])
    ledger.update({"schema_version":1,"used_ids":ids[-50000:],"used_positions":pos[-50000:],"used_solutions":sols[-50000:],"last_generated_utc":datetime.now(timezone.utc).isoformat()})
    LEDGER.parent.mkdir(parents=True,exist_ok=True)
    LEDGER.write_text(json.dumps(ledger,indent=2)+"\n",encoding="utf-8")
    zip_path = write_pack(selected,engine_name)
    print(f"SUCCESS: {zip_path} ({zip_path.stat().st_size:,} bytes)")
    print("Exactly three folders; all three puzzles passed legal replay and Stockfish top-move checks.")
    print("Selection ranks popularity, logarithmic plays, accessible rating, and tactical-theme bonuses.")

if __name__ == "__main__":
    main()