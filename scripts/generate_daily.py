#!/usr/bin/env python3
"""Build three verified daily puzzle folders from the official Lichess puzzle dump."""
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
    left, top, size = 28, 320, 1024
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
        sprite = render_piece(code, 104).convert("RGBA")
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
    """Premium editorial challenge Reel; preserves the position and hides every solution move."""
    W, H, FPS, DURATION = 720, 1280, 12, 15
    hooks = {
        "01_MATE_IN_2_SACRIFICE": ("THE SACRIFICE", "MATE IN 2"),
        "02_QUEEN_SACRIFICE": ("WOULD YOU GIVE UP", "YOUR QUEEN?"),
        "03_ENDGAME": ("IT LOOKS DRAWN.", "CAN YOU WIN?"),
    }
    eyebrow, hook = hooks.get(folder, ("ONLINEMANIA CHESS", "FIND THE BEST MOVE"))
    side_to_play = "WHITE" if p["puzzle_side"] == chess.WHITE else "BLACK"
    source = Image.open(puzzle_image).convert("RGB")
    # Preserve the poster board geometry and pieces; redesign only the Reel composition.
    board = source.crop((18, 310, 1062, 1390))  # Board frame and coordinates only; excludes hook and CTA.
    board.thumbnail((650, 650), Image.Resampling.LANCZOS)
    frames_dir = target.with_name(target.stem + "_frames")
    frames_dir.mkdir(parents=True, exist_ok=True)
    import shutil, math
    logo = load_brand_logo().convert("RGBA")
    logo.thumbnail((150, 66), Image.Resampling.LANCZOS)
    for frame_no in range(FPS * DURATION):
        t = frame_no / FPS
        frame = Image.new("RGB", (W, H), "#071B16")
        d = ImageDraw.Draw(frame)
        for y in range(H):
            glow = max(0, 12 - int(abs(y - 610) / 80))
            d.line((0, y, W, y), fill=(7, 27 + glow, 22 + glow // 2))
        d.rounded_rectangle((14, 14, W-14, H-14), radius=25, outline="#8F713D", width=2)
        d.rounded_rectangle((22, 22, W-22, H-22), radius=20, outline="#D6B46C", width=1)
        frame.paste(logo, (34, 34), logo)
        d.text((W-34, 52), "DAILY CHESS CHALLENGE", font=font(12, True), fill="#C9B98E", anchor="rt")
        d.line((34, 112, W-34, 112), fill="#806A42", width=2)
        d.text((W//2, 144), eyebrow.upper(), font=font(17, True), fill="#D6B46C", anchor="mt")
        d.text((W//2, 180), hook, font=font(37, True), fill="#FFF1D0", anchor="mt",
               stroke_width=1, stroke_fill="#5B4625")
        # Prominent, data-driven side-to-play label; never infer the side from a fixed default.
        d.rounded_rectangle((W//2-190, 226, W//2+190, 274), radius=18,
                            fill="#183F73" if side_to_play == "WHITE" else "#781D12",
                            outline="#FFD977", width=2)
        d.text((W//2, 234), f"{side_to_play} TO PLAY", font=font(27, True),
               fill="#FFFFFF", anchor="mt")
        bw, bh = board.size
        bx, by = (W-bw)//2, 292
        d.rounded_rectangle((bx-9, by-9, bx+bw+9, by+bh+9), radius=12,
                            fill="#101F19", outline="#D6B46C", width=3)
        frame.paste(board, (bx, by))
        pulse = 2 + int(2 * (0.5 + 0.5 * math.sin(t * math.pi * 1.4)))
        d.rounded_rectangle((bx-15, by-15, bx+bw+15, by+bh+15),
                            radius=16, outline="#9B7A43", width=pulse)
        d.line((34, 1000, W-34, 1000), fill="#806A42", width=2)
        if t < 3:
            primary, secondary = "STUDY THE POSITION", f"{side_to_play} TO PLAY  •  FIND THE MOVE"
        elif t < 10:
            primary, secondary = "WHAT WOULD YOU PLAY?", "COMMENT YOUR MOVE BELOW"
        elif t < 14:
            countdown = max(1, 5 - int(t - 10))
            primary, secondary = f"REVEAL IN  {countdown}", "LOCK IN YOUR ANSWER"
        else:
            primary, secondary = "FOLLOW FOR THE ANSWER", "@maniachessindia  •  DAILY PUZZLES"
        d.rounded_rectangle((34, 1040, W-34, 1170), radius=20,
                            fill="#102D22", outline="#D6B46C", width=2)
        d.text((W//2, 1063), primary, font=font(27, True), fill="#FFF1D0", anchor="mt")
        d.text((W//2, 1120), secondary, font=font(16, True), fill="#D6B46C", anchor="mt")
        d.text((W//2, 1202), "ONLINEMANIA CHESS ACADEMY",
               font=font(11, True), fill="#9C9A84", anchor="mt")
        frame.save(frames_dir / f"frame_{frame_no:04d}.jpg", quality=92, optimize=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(FPS),
                    "-i", str(frames_dir / "frame_%04d.jpg"), "-t", str(DURATION),
                    "-vf", "format=yuv420p", "-c:v", "libx264", "-preset", "ultrafast",
                    "-crf", "19", "-movflags", "+faststart", str(target)], check=True)
    shutil.rmtree(frames_dir, ignore_errors=True)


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
    """Three deliberately different meme-led 9:16 puzzle covers; board stays the hero."""
    W, H = 1080, 1920
    folder = next((name for name, t, _ in CATEGORIES if t == title), "")
    side = "WHITE" if p["puzzle_side"] == chess.WHITE else "BLACK"
    board = chess.Board(p["fen"])
    palettes = {
        "01_MATE_IN_2_SACRIFICE": ("#171719", "#FFE7A3", "#F4C400", "#E53935"),
        "02_QUEEN_SACRIFICE": ("#211438", "#F3E8FF", "#B96CFF", "#FF4D79"),
        "03_ENDGAME": ("#14221F", "#F6E9CF", "#D9A441", "#2F9C83"),
    }
    bg, paper, gold, red = palettes.get(folder, ("#171719", "#FFF0D2", "#E9B96D", "#D71928"))
    im = Image.new("RGB", (W, H), bg)
    d = ImageDraw.Draw(im)

    # Subtle comic rays and category-specific visual framing.
    for i in range(18):
        x = (i * 137) % W
        d.line((x, 0, max(0, x-180), 315), fill=gold, width=2)
    d.text((540, 24), "ONLINEMANIA CHESS ACADEMY", font=font(27, True),
           fill=paper, anchor="mt")

    if folder == "01_MATE_IN_2_SACRIFICE":
        # Queen sacrifice: an oversized fallen queen and a shocked human-style reaction face.
        d.rounded_rectangle((28, 70, 1052, 296), radius=30, fill="#282321", outline=gold, width=5)
        d.text((55, 88), "BRO JUST SACRIFICED", font=font(43, True), fill=paper)
        d.text((55, 140), "HIS QUEEN?!", font=font(64, True), fill=gold)
        # Shocked face
        d.ellipse((760, 88, 990, 286), fill="#F0C39A", outline="#FFFFFF", width=8)
        d.arc((805, 124, 866, 190), 180, 355, fill="#2B1B17", width=9)
        d.arc((885, 124, 946, 190), 180, 355, fill="#2B1B17", width=9)
        d.ellipse((820, 165, 851, 205), fill="#171719")
        d.ellipse((899, 165, 930, 205), fill="#171719")
        d.ellipse((860, 218, 905, 269), fill="#7D2525")
        d.text((875, 277), "NO WAY!", font=font(20, True), fill=paper, anchor="mt")
        d.text((55, 232), "ONE SACRIFICE. MATE IN 2.", font=font(27, True), fill=red)
    elif folder == "02_QUEEN_SACRIFICE":
        # Facepalm / mind-blown tactical meme in a contrasting purple comic panel.
        d.rounded_rectangle((28, 70, 1052, 296), radius=30, fill="#38204D", outline=gold, width=5)
        d.text((540, 86), "99% WILL MISS THIS MOVE!", font=font(47, True),
               fill=paper, anchor="mt")
        # Facepalm character
        d.ellipse((92, 140, 246, 286), fill="#D9A47D", outline=paper, width=7)
        d.arc((120, 166, 175, 213), 190, 340, fill="#24152D", width=8)
        d.arc((170, 166, 224, 213), 190, 340, fill="#24152D", width=8)
        d.line((116, 205, 216, 250), fill="#F4D5B8", width=25)
        d.line((130, 246, 221, 174), fill="#F4D5B8", width=23)
        d.text((285, 160), "WAIT…", font=font(48, True), fill=gold)
        d.text((285, 215), "THAT'S THE BRILLIANT MOVE?!", font=font(29, True), fill=paper)
        d.text((850, 255), "FACEPALM!", font=font(21, True), fill=red, anchor="mt")
    else:
        # Endgame: two contrasting king reactions, with a draw claim overturned.
        d.rounded_rectangle((28, 70, 1052, 296), radius=30, fill="#203A33", outline=gold, width=5)
        d.text((540, 88), "THIS POSITION LOOKS DRAWN…", font=font(39, True),
               fill=paper, anchor="mt")
        # Relaxed king
        d.ellipse((112, 145, 258, 282), fill="#E8C49A", outline=paper, width=6)
        d.arc((145, 188, 190, 221), 190, 345, fill="#26332D", width=7)
        d.arc((194, 188, 235, 221), 190, 345, fill="#26332D", width=7)
        d.arc((158, 220, 220, 260), 5, 170, fill="#26332D", width=6)
        d.text((185, 276), "EASY DRAW!", font=font(18, True), fill=paper, anchor="mt")
        # Shocked king
        d.ellipse((818, 145, 964, 282), fill="#E8C49A", outline=paper, width=6)
        d.ellipse((850, 184, 874, 216), fill="#18251F")
        d.ellipse((908, 184, 932, 216), fill="#18251F")
        d.ellipse((879, 226, 907, 261), fill="#7D2525")
        d.text((890, 276), "WHAT?!", font=font(18, True), fill=paper, anchor="mt")
        d.text((540, 181), "THINK AGAIN.", font=font(45, True), fill=gold, anchor="mt")
        d.text((540, 237), "THE ENDGAME IS NOT OVER!", font=font(25, True),
               fill=red, anchor="mt")

    d.rounded_rectangle((35, 310, 1045, 1375), radius=22, fill="#3A281B", outline=gold, width=7)
    left, top, size = 56, 330, 968
    cell = size // 8
    light, dark = ("#F8E7C5", "#A66A3D") if folder != "02_QUEEN_SACRIFICE" else ("#F6E7D1", "#8A5B49")
    for rank in range(7, -1, -1):
        for file in range(8):
            x, y = left + file*cell, top + (7-rank)*cell
            sq = chess.square(file, rank)
            d.rectangle((x, y, x+cell, y+cell),
                        fill=light if (rank+file) % 2 == 0 else dark)
            piece = board.piece_at(sq)
            if piece:
                code = ("w" if piece.color else "b") + {
                    chess.KING: "K", chess.QUEEN: "Q", chess.ROOK: "R",
                    chess.BISHOP: "B", chess.KNIGHT: "N", chess.PAWN: "P"
                }[piece.piece_type]
                sprite = render_piece(code, 116).convert("RGBA")
                px, py = x+(cell-sprite.width)//2, y+(cell-sprite.height)//2
                im.paste(sprite, (px, py), sprite)
    d = ImageDraw.Draw(im)
    coord_font = font(21, True)
    for file in range(8):
        d.text((left+file*cell+cell-23, top+size+7), "abcdefgh"[file],
               font=coord_font, fill=paper)
    for row in range(8):
        d.text((left-24, top+row*cell+7), str(8-row),
               font=coord_font, fill=paper)

    # Different lower challenge labels reinforce each category's identity.
    if folder == "01_MATE_IN_2_SACRIFICE":
        challenge = "FIND THE FORCING SACRIFICE"
    elif folder == "02_QUEEN_SACRIFICE":
        challenge = "FIND THE BRILLIANT TACTIC"
    else:
        challenge = "CAN WHITE OR BLACK STILL WIN?"
    d.rounded_rectangle((42, 1400, 1038, 1718), radius=28, fill="#111111", outline=gold, width=4)
    d.text((540, 1422), f"{side} TO MOVE", font=font(32, True), fill=gold, anchor="mt")
    d.text((540, 1480), challenge, font=font(29, True), fill=paper, anchor="mt")
    d.rounded_rectangle((125, 1540, 955, 1615), radius=18, fill=gold)
    d.text((540, 1552), "COMMENT YOUR MOVE", font=font(35, True), fill="#17120D", anchor="mt")
    d.text((540, 1640), "LIKE  •  SAVE  •  CHALLENGE A FRIEND", font=font(23, True),
           fill=paper, anchor="mt")
    d.text((540, 1680), "FOLLOW @MANIACHESSINDIA", font=font(25, True),
           fill=gold, anchor="mt")
    d.text((540, 1790), "NEW CHESS CHALLENGE EVERY DAY", font=font(21, True),
           fill=paper, anchor="mt")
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