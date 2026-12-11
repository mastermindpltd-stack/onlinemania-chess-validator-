#!/usr/bin/env python3
"""Build six verified daily puzzle folders from the official Lichess puzzle dump."""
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

CATEGORIES = [
    ("01_CHECKMATE", "Checkmate Challenge", lambda t: any(x in t for x in ("mateIn1", "mateIn2", "mateIn3"))),
    ("02_FORK_PUZZLE", "Fork & Double Attack", lambda t: "fork" in t or "doubleCheck" in t),
    ("03_PIN_SKEWER", "Pin & Skewer", lambda t: "pin" in t or "skewer" in t),
    ("04_BRILLIANT_ATTACK", "Brilliant Sacrifice & Attack", lambda t: any(x in t for x in ("sacrifice", "discoveredAttack", "discoveredCheck", "brilliantMove"))),
    ("05_ENDGAME_QUIET", "Endgame Technique & Quiet Move", lambda t: any(x in t for x in ("endgame", "rookEndgame", "pawnEndgame", "bishopEndgame", "knightEndgame", "queenEndgame", "zugzwang", "promotion", "quietMove", "defensiveMove", "onlyMove"))),
    ("06_TRICK_MATE", "Trick Mate & Special Mates", lambda t: bool(t & SPECIAL_MATE_THEMES)),
]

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
                    if matcher(themes):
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


def render_solution_reveal(p, puzzle_image, target):
    im = Image.open(puzzle_image).convert("RGB")
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((54, 260, 1026, 340), radius=24, fill="#0D1B3D", outline="#D4AF37", width=4)
    d.text((540, 270), "SOLUTION REVEAL", font=font(25, True), fill="#D4AF37", anchor="mt")
    moves = "  ".join(p["moves_san"])
    d.text((540, 310), moves[:70], font=font(19, True), fill="#F7F8FC", anchor="mt")
    im.save(target, format="PNG", optimize=True)


def render_reel(p, puzzle_image, target, folder):
    """Render a vertical solution Reel with the verified UCI line animated on the board."""
    W, H, FPS = 720, 1280, 12
    board_left, board_top, board_size = 44, 260, 632
    cell = board_size // 8
    gold, navy, light, dark = "#D4AF37", "#0D1B3D", "#E8EDF7", "#536B96"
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
        d.text((W//2, 48), "ONLINEMANIA CHESS ACADEMY", font=font(22, True), fill=gold, anchor="mt")
        d.text((W//2, 112), header, font=font(36, True), fill="#F7F8FC", anchor="mt")
        d.rounded_rectangle((board_left-8, board_top-8, board_left+board_size+8, board_top+board_size+8), radius=12, fill=gold)
        for rank in range(7, -1, -1):
            for file in range(8):
                x = board_left + file*cell
                y = board_top + (7-rank)*cell
                sq = chess.square(file, rank)
                color = light if (rank+file)%2 else dark
                if highlight and sq in highlight:
                    color = "#E8C85A" if color == light else "#8B7B35"
                d.rectangle((x,y,x+cell,y+cell), fill=color)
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
        d.rounded_rectangle((35, 1005, 685, 1218), radius=24, fill="#14294B", outline=gold, width=3)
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
            "01_CHECKMATE": "CHECKMATE",
            "02_FORK_PUZZLE": "FORK",
            "03_PIN_SKEWER": "PIN / SKEWER",
            "04_BRILLIANT_ATTACK": "BRILLIANT SACRIFICE",
            "05_ENDGAME_QUIET": "ENDGAME / QUIET MOVE",
            "06_TRICK_MATE": "TRICK MATE",
        }
        category_label = challenge_by_folder.get(folder, "BEST MOVE")
        if folder == "01_CHECKMATE":
            mate_theme = next((t for t in p["themes"] if t.startswith("mateIn")), None)
            if not mate_theme:
                raise RuntimeError("Checkmate category puzzle is missing a mateIn theme.")
            category_label = f"CHECKMATE IN {mate_theme.replace('mateIn', '')}"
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

def render_board(p, title, target):
    # Premium ONLINEMANIA editorial layout: royal navy / white / metallic gold.
    W, H = 1080, 1350
    forest, deep, sand, gold = "#17366B", "#0D1B3D", "#F7F8FC", "#D4AF37"
    im = Image.new("RGB", (W, H), deep)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((24, 24, W-24, H-24), radius=28, outline=gold, width=4)
    # Use the supplied original academy logo when present; preserve its artwork.
    logo_path = ROOT / "assets" / "onlinemania_logo.png"
    if logo_path.exists():
        logo = Image.open(logo_path).convert("RGBA")
        logo.thumbnail((112, 112), Image.Resampling.LANCZOS)
        im.paste(logo, ((W-logo.width)//2, 30), logo)
        d.text((W//2, 150), "ONLINEMANIA CHESS ACADEMY", font=font(24, True), fill=gold, anchor="mt")
    else:
        d.text((W//2, 52), "♞  ONLINEMANIA", font=font(46, True), fill=sand, anchor="mt")
        d.text((W//2, 111), "CHESS ACADEMY", font=font(25, True), fill=gold, anchor="mt")
    d.line((150, 184, W-150, 184), fill=gold, width=3)
    d.rounded_rectangle((185, 202, W-185, 270), radius=18, fill=forest, outline=gold, width=2)
    d.text((W//2, 212), title.upper(), font=font(32, True), fill=sand, anchor="mt")
    side = "WHITE" if p["puzzle_side"] == chess.WHITE else "BLACK"
    mate_theme = next((x for x in p["themes"] if x in ("mateIn1", "mateIn2", "mateIn3")), None)
    if mate_theme and title == "Checkmate Challenge":
        mate_count = mate_theme.replace("mateIn", "")
        challenge = f"{side} TO PLAY  •  CHECKMATE IN {mate_count}"
    else:
        challenge = {
            "02_FORK_PUZZLE": f"{side} TO PLAY  •  FIND THE FORK",
            "03_PIN_SKEWER": f"{side} TO PLAY  •  FIND THE PIN / SKEWER",
            "04_BRILLIANT_ATTACK": f"{side} TO PLAY  •  FIND THE BRILLIANT SACRIFICE",
            "05_ENDGAME_QUIET": f"{side} TO PLAY  •  FIND THE ENDGAME PLAN",
            "06_TRICK_MATE": f"{side} TO PLAY  •  FIND THE TRICK MATE",
        }.get(next((n for n,t,_ in CATEGORIES if t == title), ""), f"{side} TO PLAY  •  FIND THE BEST MOVE")
    d.text((W//2, 282), challenge, font=font(23, True), fill=gold, anchor="mt")
    d.text((W//2, 314), "YOU HAVE 10 SECONDS  •  CAN YOU SOLVE IT?", font=font(17, True), fill=sand, anchor="mt")
    d.text((W//2, 329), f"{difficulty_label(p['rating'])}  •  RATING {p['rating']}", font=font(13, True), fill=gold, anchor="mt")

    board = chess.Board(p["fen"])
    left, top, size = 120, 346, 840
    cell = size // 8
    d.rounded_rectangle((left-10, top-10, left+size+10, top+size+10), radius=12, fill=gold)
    for rank in range(7, -1, -1):
        for file in range(8):
            x, y = left + file*cell, top + (7-rank)*cell
            d.rectangle((x, y, x+cell, y+cell), fill="#E8EDF7" if (rank+file)%2 else "#536B96")
            piece = board.piece_at(chess.square(file, rank))
            if piece:
                code = ("w" if piece.color else "b") + {chess.KING:"K",chess.QUEEN:"Q",chess.ROOK:"R",chess.BISHOP:"B",chess.KNIGHT:"N",chess.PAWN:"P"}[piece.piece_type]
                sprite = render_piece(code, 100)
                alpha = sprite.getchannel("A")
                shadow = Image.new("RGBA", sprite.size, (12, 9, 5, 0))
                shadow.putalpha(alpha.point(lambda a: int(a * 0.24)))
                px = x + (cell-sprite.width)//2
                py = y + (cell-sprite.height)//2 + 3
                im.paste(shadow, (px+2, py+3), shadow)
                im.paste(sprite, (px, py), sprite)
    d = ImageDraw.Draw(im)
    for file in range(8):
        d.text((left+file*cell+cell//2, top+size+11), "abcdefgh"[file], font=font(21, True), fill=sand, anchor="mt")
    for row in range(8):
        d.text((left-30, top+row*cell+cell//2), str(8-row), font=font(21, True), fill=sand, anchor="mm")

    d.line((110, 1212, W-110, 1212), fill=gold, width=2)
    d.text((W//2, 1224), "SAVE THIS CHALLENGE  •  TAG A FRIEND", font=font(20, True), fill=sand, anchor="mt")
    d.rounded_rectangle((215, 1252, W-215, 1306), radius=27, fill=gold)
    d.text((W//2, 1263), "FOLLOW FOR DAILY CHESS PUZZLES", font=font(20, True), fill=deep, anchor="mt")
    d.text((W//2, 1310), "@maniachessindia", font=font(14, True), fill=gold, anchor="mt")
    im.save(target, format="PNG", optimize=True)

def write_pack(selected, engine_name):
    OUT.mkdir(parents=True,exist_ok=True)
    day = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%Y-%m-%d")
    zip_path = OUT / f"ONLINEMANIA_DAILY_6_PUZZLES_{day}.zip"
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
            category_prompt = {
                "01_CHECKMATE": "Can you find the forced checkmate? Name the mating move or line.",
                "02_FORK_PUZZLE": "Can you spot the fork and win material?",
                "03_PIN_SKEWER": "Find the pin or skewer. Which move wins?",
                "04_BRILLIANT_ATTACK": "Can you spot the brilliant sacrifice or discovered attack?",
                "05_ENDGAME_QUIET": "Find the endgame technique, quiet move, only move, or zugzwang idea.",
                "06_TRICK_MATE": "Can you spot the special mating pattern and force the finish?",
            }.get(folder, "Find the best move.")
            caption = (
                f"♞ ONLINEMANIA CHESS ACADEMY\n"
                f"DAILY PUZZLE | {title.upper()}\n\n"
                f"{category_prompt}\n\n"
                "Pause, calculate, and comment your answer below.\n"
                "Challenge a friend and see who solves it first!\n\n"
                "Follow @maniachessindia for a fresh chess challenge every day.\n\n"
                "#OnlinemaniaChessAcademy #ChessPuzzle #DailyChess #ChessChallenge #LearnChess #ChessTactics #ChessTraining"
            )
            zf.writestr((base/"caption.txt").as_posix(),caption)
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
    print("Exactly six folders; all six puzzles passed legal replay and Stockfish top-move checks.")
    print("Selection ranks popularity, logarithmic plays, accessible rating, and tactical-theme bonuses.")

if __name__ == "__main__":
    main()
