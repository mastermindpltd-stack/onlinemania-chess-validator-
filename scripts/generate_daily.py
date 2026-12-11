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
    ("02_QUEEN_SACRIFICE", "Queen 
…[1 chars truncated — re-run with head/grep/tail for full output]…
link(missing_ok=True)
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
            "08:00 PM — Famous Full Game Reel (separate workflow)\n\n"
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