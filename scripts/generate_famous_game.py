#!/usr/bin/env python3
"""Select one complete famous game, replay every move legally and render a 90s Reel (90 seconds)."""
from __future__ import annotations
import hashlib, io, json, math, os, random, subprocess, wave, zipfile, shlex
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from urllib.request import Request, urlopen

import chess
import chess.pgn
from PIL import Image, ImageDraw, ImageFont
import cairosvg

ROOT=Path(__file__).resolve().parents[1]
OUT=Path(os.getenv("OUTPUT_DIR","dist/famous"))
HISTORY=ROOT/"data/famous_games_history.json"
ASSETS=ROOT/"assets/pieces/cburnett.json"
IST=ZoneInfo("Asia/Kolkata")
TODAY=datetime.now(IST).date().isoformat()
# Only events with a meaningful competitive pedigree qualify for the daily
# "Famous Games" series. Online arenas/blitz streams are intentionally excluded.
PRESTIGE_EVENTS={
    "world championship":100, "candidates":95, "world cup":90,
    "chess olympiad":90, "olympiad":88, "grand prix":85,
    "tata steel":85, "norway chess":85, "sinquefield":85,
    "grand chess tour":82, "european championship":78,
    "us championship":78, "u.s. championship":78,
    "russian championship":78, "chess.com global championship":75,
    "grand swiss":82, "rapid championship":70,
}
EXCLUDED_EVENT_TERMS=("titled tuesday", "bullet", "blitz arena", "arena", "banter",
                      "bullet chess", "online blitz", "online rapid", "speed chess")

PLAYERS=[
 ("Carlsen","Magnus Carlsen"),("Anand","Viswanathan Anand"),
 ("Nakamura","Hikaru Nakamura"),("Caruana","Fabiano Caruana"),
 ("Gukesh","D Gukesh"),("Ding","Ding Liren"),
 ("Nepomniachtchi","Ian Nepomniachtchi"),("Praggnanandhaa","R Praggnanandhaa"),
 ("Firouzja","Alireza Firouzja"),("Aronian","Levon Aronian"),
 ("Kasparov","Garry Kasparov"),("Kramnik","Vladimir Kramnik"),
 ("So","Wesley So"),("Keymer","Vincent Keymer"),("Erigaisi","Arjun Erigaisi"),
]
W,H=1080,1920
# Match the approved Daily Puzzle board exactly: 930px board, warm ivory/caramel
# squares and 100px Cburnett pieces. Famous Game typography/frame stays distinct.
BOARD=930
LEFT=(W-BOARD)//2
TOP=480
CELL=BOARD//8
BOARD_LIGHT="#FFEFD6"
BOARD_DARK="#B88B61"
PIECE_SIZE=100
COLORS={"light":BOARD_LIGHT,"dark":BOARD_DARK,"gold":"#D6B46C","ink":"#F7F0E2","muted":"#B7B0A2","bg":"#101B18"}
CACHE={}
CASTLING_ROOK_ARC_PIXELS=125
MOVE_ANIMATION_SECONDS=0.38
CAPTURE_FADE_SECONDS=0.18

def castling_progress(raw_progress):
    """Return king-first, rook-second eased progress for production castling."""
    king_raw=min(1.0,raw_progress/0.55)
    rook_raw=max(0.0,min(1.0,(raw_progress-0.55)/0.45))
    king=king_raw*king_raw*king_raw*(king_raw*(king_raw*6-15)+10)
    rook=rook_raw*rook_raw*rook_raw*(rook_raw*(rook_raw*6-15)+10)
    return king,rook

def font(size,bold=False):
    p="/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    return ImageFont.truetype(p,size) if Path(p).exists() else ImageFont.load_default()

def get_history():
    if HISTORY.exists():
        try:return json.loads(HISTORY.read_text(encoding="utf-8"))
        except Exception:pass
    return {"schema_version":1,"used_games":[],"dates":[]}

def download_games(player):
    slug,name=player
    # PGN Mentor player downloads are ZIP archives under /players/.
    url=f"https://pgnmentor.com/players/{slug}.zip"
    req=Request(url,headers={"User-Agent":"ONLINEMANIA-Chess-Academy/1.0"})
    with urlopen(req,timeout=90) as r:
        archive_data=r.read()
    with zipfile.ZipFile(io.BytesIO(archive_data)) as archive:
        pgn_names=[n for n in archive.namelist() if n.lower().endswith(".pgn")]
        if not pgn_names:
            raise RuntimeError(f"No PGN file inside {slug}.zip")
        text=archive.read(pgn_names[0]).decode("utf-8-sig",errors="replace")
    stream=io.StringIO(text)
    games=[]
    while True:
        try:g=chess.pgn.read_game(stream)
        except Exception:break
        if g is None:break
        if g.errors:continue
        headers=g.headers
        try:year=int(headers.get("Date","0000")[:4])
        except ValueError:year=0
        if not (2006<=year<=2026):continue
        event=headers.get("Event","Unknown event").strip()
        event_lower=event.lower()
        if any(term in event_lower for term in EXCLUDED_EVENT_TERMS):continue
        event_score=max((score for label,score in PRESTIGE_EVENTS.items() if label in event_lower),default=0)
        if event_score==0:continue
        try:
            white_elo=int(headers.get("WhiteElo","0"))
            black_elo=int(headers.get("BlackElo","0"))
        except ValueError:
            continue
        if min(white_elo,black_elo)<2500:continue
        board=g.board()
        san=[]
        legal=True
        for move in g.mainline_moves():
            if move not in board.legal_moves:legal=False;break
            san.append(board.san(move));board.push(move)
        if not legal or len(san)<30:continue
        if headers.get("Result","*") not in ("1-0","0-1","1/2-1/2"):continue
        white=headers.get("White","White")
        black=headers.get("Black","Black")
        # Prefer classical/tournament games with a known event and full score.
        key=hashlib.sha256((slug+"|"+year.__str__()+"|"+event+"|"+white+"|"+black+"|"+" ".join(san)).encode()).hexdigest()
        quality=(event_score,min(white_elo,black_elo),white_elo+black_elo,
                 1 if headers.get("Result") in ("1-0","0-1") else 0,
                 -abs(len(san)-65))
        games.append((key,g,san,slug,name,quality))
        # Keep only the strongest eligible games in memory.
        if len(games)>80:
            games.sort(key=lambda x:x[5],reverse=True)
            del games[40:]
    return games

def choose_game(history):
    used=set(history.get("used_games",[]))
    rng=random.Random(TODAY)
    order=PLAYERS[:]
    rng.shuffle(order)
    best=[]
    for p in order:
        try:
            games=download_games(p)
            fresh=[x for x in games if x[0] not in used]
            best.extend(fresh)
            best.sort(key=lambda x:x[5],reverse=True)
            best=best[:25]
            # A World Championship/Candidates/Olympiad-level game with elite
            # opponents is already a strong daily choice; avoid scanning all archives.
            if best and best[0][5][0]>=90 and best[0][5][1]>=2600:
                break
        except Exception as e:
            print(f"Source unavailable for {p[1]}: {e}",flush=True)
    if best:
        chosen=rng.choice(best[:min(5,len(best))])
        return chosen[:5]
    raise RuntimeError("No new eligible PGN game found; refusing to repeat a game.")

def piece_sprite(piece,size=100):
    assets=json.loads(ASSETS.read_text(encoding="utf-8"))
    code=("w" if piece.color else "b")+{chess.KING:"K",chess.QUEEN:"Q",chess.ROOK:"R",chess.BISHOP:"B",chess.KNIGHT:"N",chess.PAWN:"P"}[piece.piece_type]
    key=(code,size)
    if key not in CACHE:
        CACHE[key]=Image.open(io.BytesIO(cairosvg.svg2png(bytestring=assets[code].encode(),output_width=size,output_height=size))).convert("RGBA")
    return CACHE[key]

def draw_check_attack(board, im):
    """Overlay the live checking ray(s), including discovered and double checks."""
    if not board.is_check():
        return
    king_sq = board.king(board.turn)
    if king_sq is None:
        return
    attackers = list(board.attackers(not board.turn, king_sq))
    if not attackers:
        return
    d = ImageDraw.Draw(im)
    kx = LEFT + (chess.square_file(king_sq) + 0.5) * CELL
    ky = TOP + (7 - chess.square_rank(king_sq) + 0.5) * CELL
    for source in attackers:
        sx = LEFT + (chess.square_file(source) + 0.5) * CELL
        sy = TOP + (7 - chess.square_rank(source) + 0.5) * CELL
        d.line((sx, sy, kx, ky), fill=(255, 213, 105), width=7)
        import math as _math
        angle = _math.atan2(ky-sy, kx-sx)
        size = 22
        left = (kx-size*_math.cos(angle-0.55), ky-size*_math.sin(angle-0.55))
        right = (kx-size*_math.cos(angle+0.55), ky-size*_math.sin(angle+0.55))
        d.polygon(((kx,ky),left,right), fill=(255, 213, 105))
    x = LEFT + chess.square_file(king_sq)*CELL
    y = TOP + (7-chess.square_rank(king_sq))*CELL
    d.rectangle((x+3,y+3,x+CELL-3,y+CELL-3), outline=(255, 225, 130), width=6)

def draw_board(board,last_move,ply,white,black,event,year,result,move_san,moving_pieces=None,capture_effect=None,previous_board=None):
    # Premium frame treatment only. Board geometry, square colours, coordinates,
    # piece sprites and game positions are unchanged; movement effects are visual-only.
    im=Image.new("RGB",(W,H),COLORS["bg"])
    d=ImageDraw.Draw(im)
    for y in range(H):
        glow=max(0,7-int(abs(y-H*0.48)/115))
        d.line((0,y,W,y),fill=(16,27+glow,24+glow//2))
    d.rounded_rectangle((18,18,W-18,H-18),radius=28,outline="#8D7445",width=2)
    d.rounded_rectangle((27,27,W-27,H-27),radius=23,outline="#443D2B",width=1)
    logo_path=ROOT/"assets"/"onlinemania_logo.png"
    if not logo_path.exists():
        raise RuntimeError("Official ONLINEMANIA logo asset is missing.")
    logo=Image.open(logo_path).convert("RGB")
    logo.thumbnail((150,72),Image.Resampling.LANCZOS)
    im.paste(logo,(52,42))
    d=ImageDraw.Draw(im)
    d.text((220,49),"ONLINEMANIA",font=font(25,True),fill=COLORS["gold"])
    d.text((220,83),"CHESS ACADEMY  /  LEGENDARY GAMES",font=font(13,True),fill=COLORS["muted"])
    d.text((1025,62),"DAILY SERIES",font=font(12,True),fill=COLORS["gold"],anchor="rt")
    d.line((52,132,1028,132),fill="#806A42",width=2)
    if ply == 0:
        d.text((540,158),"A MASTERPIECE IN 90 SECONDS",font=font(25,True),fill=COLORS["ink"],anchor="mt")
        d.text((540,197),f"{white}  VS  {black}",font=font(17,True),fill=COLORS["muted"],anchor="mt")
    else:
        d.text((70,164),f"{white}  vs  {black}",font=font(29,True),fill=COLORS["ink"])
    d.text((70,225),f"{event[:52]}  ·  {year}",font=font(16),fill=COLORS["muted"])
    d.rounded_rectangle((70,278,1010,382),radius=18,fill="#1B2C25",outline="#9B7D48",width=2)
    d.text((95,299),f"FULL GAME  /  MOVE {((ply+1)//2)}",font=font(23,True),fill=COLORS["gold"])
    d.text((95,340),f"{'WHITE' if board.turn==chess.WHITE else 'BLACK'} TO MOVE NEXT",font=font(14,True),fill=COLORS["muted"])
    d.text((985,318),f"{ply:03d}",font=font(34,True),fill=COLORS["ink"],anchor="rm")
    # Shared Daily Puzzle board frame and square geometry.
    d.rectangle((66,471,1014,1420),fill="#351B0D")
    for rank in range(8):
        for file in range(8):
            x=LEFT+file*CELL;y=TOP+rank*CELL
            sq=chess.square(file,7-rank)
            fill=COLORS["light"] if (file+rank)%2==0 else COLORS["dark"]
            d.rectangle((x,y,x+CELL,y+CELL),fill=fill)
            if last_move and sq in (last_move.from_square,last_move.to_square):
                d.rectangle((x,y,x+CELL,y+CELL),outline="#E9BE60",width=7)
            if moving_pieces and any(item[2] == sq for item in moving_pieces):
                continue
            p=board.piece_at(sq)
            if p:
                sprite=piece_sprite(p,PIECE_SIZE)
                im.paste(sprite,(x+(CELL-PIECE_SIZE)//2,y+(CELL-PIECE_SIZE)//2),sprite)
    # Match Mixed Trap capture choreography: keep the victim full-size and visible
    # throughout travel; only fade it after the attacker has landed. Avoid spin/lift
    # so the attacker cleanly replaces the captured piece instead of visually merging.
    if capture_effect:
        captured_piece, capture_square, progress = capture_effect
        cx = LEFT + (chess.square_file(capture_square) + 0.5) * CELL
        cy = TOP + (7 - chess.square_rank(capture_square) + 0.5) * CELL
        eased = progress*progress*(3-2*progress)
        scale = max(1, int(PIECE_SIZE * (1.0 - 0.28 * eased)))
        sprite = piece_sprite(captured_piece, PIECE_SIZE)
        if scale != 104:
            sprite = sprite.resize((scale, scale), Image.Resampling.LANCZOS)
        alpha = int(255 * (1.0 - eased))
        sprite.putalpha(sprite.getchannel("A").point(lambda value: value * alpha // 255))
        im.paste(sprite, (int(cx-scale/2), int(cy-scale/2)), sprite)
        if progress > 0:
            impact = max(0.0, 1.0-progress)
            radius = int(24 + 34*progress)
            d = ImageDraw.Draw(im)
            d.ellipse((cx-radius, cy-radius, cx+radius, cy+radius),
                      outline=(255,232,174), width=max(1, int(7*impact)))
            d.ellipse((cx-radius//2, cy-radius//2, cx+radius//2, cy+radius//2),
                      outline=(233,190,96), width=max(1, int(4*impact)))
            for angle in range(0,360,45):
                angle_rad = math.radians(angle)
                r1, r2 = radius+4, radius+int(18*impact)
                if impact > 0.06:
                    d.line((cx+math.cos(angle_rad)*r1, cy+math.sin(angle_rad)*r1,
                            cx+math.cos(angle_rad)*r2, cy+math.sin(angle_rad)*r2),
                           fill=(255,232,174), width=max(1, int(3*impact)))
    if moving_pieces:
        for item in moving_pieces:
            moving_piece, from_sq, to_sq, progress = item[:4]
            arc_pixels = item[4] if len(item) > 4 else 0
            fx, fy = chess.square_file(from_sq), chess.square_rank(from_sq)
            tx, ty = chess.square_file(to_sq), chess.square_rank(to_sq)
            # Match Mixed Trap: one clean sprite, no ghost trails or dark
            # contact oval. Keep the piece visually crisp on the 900px board.
            cx = LEFT + (fx + 0.5 + (tx-fx)*progress) * CELL
            cy = TOP + (7-fy + (fy-ty)*progress) * CELL
            lift = 10 * math.sin(math.pi * progress)
            sprite = piece_sprite(moving_piece,PIECE_SIZE)
            half=PIECE_SIZE//2
            im.paste(sprite,(int(cx-half),int(cy-half-lift)),sprite)
    # Show the move direction only after the piece has landed; keep it off during travel.
    if last_move and not moving_pieces:
        sx = LEFT + (chess.square_file(last_move.from_square) + 0.5) * CELL
        sy = TOP + (7 - chess.square_rank(last_move.from_square) + 0.5) * CELL
        ex = LEFT + (chess.square_file(last_move.to_square) + 0.5) * CELL
        ey = TOP + (7 - chess.square_rank(last_move.to_square) + 0.5) * CELL
        dx, dy = ex-sx, ey-sy
        length = max(1.0, math.hypot(dx,dy))
        ux, uy = dx/length, dy/length
        ex -= ux*38; ey -= uy*38
        px, py = -uy, ux
        head = 30
        d.line((sx,sy,ex,ey), fill=(255,213,105), width=11)
        d.polygon(((ex+ux*head,ey+uy*head),
                   (ex-ux*head*.65+px*head*.8,ey-uy*head*.65+py*head*.8),
                   (ex-ux*head*.65-px*head*.8,ey-uy*head*.65-py*head*.8)),
                  fill=(255,213,105))
    # Like Mixed Trap, defer tactical overlays until the moving piece lands.
    if not moving_pieces:
        draw_check_attack(board, im)
    # Highlight newly created tactical attacks: direct attacks and discovered lines.
    # Compare with the position before the move so old, unrelated attacks stay hidden.
    if last_move and not moving_pieces:
        before = previous_board
        after = board
        if before is not None:
            tactical = ImageDraw.Draw(im)
            moved = after.piece_at(last_move.to_square)
            sources = set()
            for target, victim in after.piece_map().items():
                if victim.color != after.turn or victim.piece_type == chess.KING:
                    continue
                old_attackers = set(before.attackers(not after.turn, target))
                new_attackers = set(after.attackers(not after.turn, target)) - old_attackers
                for source in new_attackers:
                    sources.add((source, target))
            # Lines to two or more targets from one source read as a fork.
            for source, target in sorted(sources):
                sx = LEFT + (chess.square_file(source) + 0.5) * CELL
                sy = TOP + (7 - chess.square_rank(source) + 0.5) * CELL
                tx = LEFT + (chess.square_file(target) + 0.5) * CELL
                ty = TOP + (7 - chess.square_rank(target) + 0.5) * CELL
                tactical.line((sx, sy, tx, ty), fill=(255, 213, 105), width=6)
                radius = CELL * 0.28
                tactical.ellipse((tx-radius, ty-radius, tx+radius, ty+radius),
                                 outline=(255, 225, 130), width=6)
            # A newly created absolute pin is shown through the pinned piece to its king.
            for target, victim in after.piece_map().items():
                if victim.color != after.turn or victim.piece_type == chess.KING:
                    continue
                if after.is_pinned(victim.color, target) and not before.is_pinned(victim.color, target):
                    king_sq = after.king(victim.color)
                    pinners = [sq for sq in after.attackers(not victim.color, target)
                               if after.is_pinned(victim.color, target)]
                    if king_sq is not None and pinners:
                        pinner = pinners[0]
                        pts = []
                        for sq in (pinner, target, king_sq):
                            pts.extend((LEFT + (chess.square_file(sq)+0.5)*CELL,
                                        TOP + (7-chess.square_rank(sq)+0.5)*CELL))
                        tactical.line(pts, fill=(255, 180, 85), width=7)
                        for sq in (target, king_sq):
                            x = LEFT + (chess.square_file(sq)+0.5)*CELL
                            y = TOP + (7-chess.square_rank(sq)+0.5)*CELL
                            tactical.ellipse((x- CELL*.25,y-CELL*.25,x+CELL*.25,y+CELL*.25),
                                             outline=(255,180,85),width=6)
    # Coordinate labels follow the same large, legible treatment as Daily Puzzles.
    for f in range(8):
        d.text((LEFT+f*CELL+CELL//2,TOP+BOARD+10),"abcdefgh"[f],
               font=font(25,True),fill=COLORS["ink"],anchor="mt")
    for r in range(8):
        d.text((LEFT-27,TOP+r*CELL+CELL//2),str(8-r),
               font=font(25,True),fill=COLORS["ink"],anchor="mm")
    d.rounded_rectangle((70,TOP+BOARD+55,1010,TOP+BOARD+210),radius=22,fill="#1B2C25",outline="#9B7D48",width=2)
    d.text((100,TOP+BOARD+77),"LAST MOVE",font=font(14,True),fill=COLORS["gold"])
    d.text((100,TOP+BOARD+111),move_san or "Game begins",font=font(38,True),fill=COLORS["ink"])
    d.text((100,TOP+BOARD+170),f"WHITE  {white}     ·     BLACK  {black}",font=font(14),fill=COLORS["muted"])
    d.line((70,1744,1010,1744),fill="#806A42",width=2)
    d.text((70,1770),"A COMPLETE GAME  /  EVERY MOVE SHOWN",font=font(17,True),fill=COLORS["gold"])
    d.text((70,1810),"Follow @maniachessindia for daily chess stories",font=font(15),fill=COLORS["muted"])
    d.text((70,1865),f"RESULT  {result}",font=font(17,True),fill=COLORS["ink"])
    return im


def make_sfx(path,seconds,events):
    from lichess_sfx import make_audio_timeline as render_sfx
    render_sfx(events, seconds, path)


def build_sound_events(states, fps=30, total_frames=2700):
    """Schedule shared Lichess SFX on the exact frame each animated move lands."""
    events=[]
    if len(states)<2:
        return events
    for state_index in range(1,len(states)):
        previous=states[state_index-1][0]
        current=states[state_index][0]
        move=states[state_index][1]
        start=round(state_index*total_frames/len(states))
        end=round((state_index+1)*total_frames/len(states))
        frame_total=max(1,end-start)
        travel_seconds=0.80 if previous.is_castling(move) else MOVE_ANIMATION_SECONDS
        animation_frames=max(1,min(round(travel_seconds*fps),frame_total))
        kind="castle" if previous.is_castling(move) else "capture" if previous.is_capture(move) else "move"
        if current.is_checkmate():
            kind="checkmate"
        # Rendering uses (frame_no-start+1)/animation_frames; this is the
        # timestamp of its first fully-landed frame, not a guessed interval.
        landing_frame=start+animation_frames-1
        events.append((landing_frame/fps,kind))
    return events


def main():
    OUT.mkdir(parents=True,exist_ok=True)
    history=get_history()
    force_regenerate=os.getenv("FORCE_REGENERATE","false").lower()=="true"
    if TODAY in history.get("dates",[]) and not force_regenerate:
        raise RuntimeError("A famous-game reel already exists for today; set FORCE_REGENERATE=true to rebuild.")
    key,game,san,slug,player=choose_game(history)
    headers=game.headers
    moves=list(game.mainline_moves())
    board=game.board()
    # Revalidate complete game, collect every intermediate position and all move metadata.
    states=[(board.copy(),None,0,"Game begins")]
    for idx,mv in enumerate(moves):
        if mv not in board.legal_moves:raise RuntimeError(f"Illegal move at ply {idx+1}")
        notation=board.san(mv)
        board.push(mv)
        states.append((board.copy(),mv,idx+1,notation))
    result=headers.get("Result","*")
    if result not in ("1-0","0-1","1/2-1/2"):raise RuntimeError("Game result is incomplete.")
    # Stockfish 19 evaluates every position in the complete mainline.
    # Legal move replay remains the authoritative legality check; engine scores
    # are recorded for review and do not reject historically played moves.
    engine_cmd=os.getenv("STOCKFISH_PATH","")
    engine_note="Legal PGN replay passed; Stockfish position analysis not configured."
    stockfish_rows=[]
    if engine_cmd:
        try:
            with chess.engine.SimpleEngine.popen_uci(shlex.split(engine_cmd),timeout=45) as engine:
                engine.configure({"Threads":1})
                for ply,(position,last_move,move_no,notation) in enumerate(states):
                    info=engine.analyse(position,chess.engine.Limit(depth=7))
                    score=info["score"].white()
                    cp=score.score(mate_score=100000)
                    stockfish_rows.append({"ply":ply,"move":notation,"score_cp_white":cp,"depth":info.get("depth",7)})
            engine_note=f"Stockfish 19 depth-7 analysis completed on all {len(states)} positions; every PGN move replayed legally."
        except Exception as exc:
            raise RuntimeError(f"Stockfish 19 full-position analysis failed: {exc}") from exc
    if stockfish_rows:
        (OUT/"stockfish_position_analysis.json").write_text(json.dumps(stockfish_rows,ensure_ascii=False,indent=2),encoding="utf-8")
    # All moves get equal screen time; exact 90s duration even for long games.
    fps=30
    frames_per_state=max(1,round(90*fps/len(states)))
    total_frames=frames_per_state*len(states)
    # Keep the final position visible at the end of the 90-second master.
    total_frames=90*fps
    sound_events=build_sound_events(states,fps,total_frames)
    frames_dir=OUT/"frames";frames_dir.mkdir(exist_ok=True)
    white=headers.get("White","White");black=headers.get("Black","Black")
    event=headers.get("Event","Recorded tournament game");year=headers.get("Date","????")[:4]
    for idx,(pos,last,ply,notation) in enumerate(states):
        # Allocate an equal interval to each PGN position. The initial position
        # holds; every subsequent move is animated smoothly across its interval.
        start=round(idx*total_frames/len(states));end=round((idx+1)*total_frames/len(states))
        if idx == 0:
            frame=draw_board(pos,last,ply,white,black,event,year,result,notation)
            for frame_no in range(start,end):
                frame.save(frames_dir/f"frame_{frame_no:05d}.png")
            continue
        previous=states[idx-1][0]
        moving=[]
        moved_piece=previous.piece_at(last.from_square)
        if moved_piece is None:
            raise RuntimeError(f"Animation source square empty at ply {ply}: {last.uci()}")
        moving.append((moved_piece,last.from_square,last.to_square,0.0))
        captured_piece = previous.piece_at(last.to_square)
        capture_square = last.to_square
        if previous.is_en_passant(last):
            capture_square = chess.square(chess.square_file(last.to_square),
                                          chess.square_rank(last.from_square))
            captured_piece = previous.piece_at(capture_square)
        # Animate the rook as well during castling instead of snapping it.
        if previous.is_castling(last):
            rank=chess.square_rank(last.from_square)
            kingside=chess.square_file(last.to_square)>chess.square_file(last.from_square)
            rook_from=chess.square(7 if kingside else 0,rank)
            rook_to=chess.square(chess.square_file(last.to_square)-1 if kingside else chess.square_file(last.to_square)+1,rank)
            rook_piece=previous.piece_at(rook_from)
            if rook_piece is None:
                raise RuntimeError(f"Castling rook missing at ply {ply}")
            # The rook travels on a lifted inner arc, passing above/below the king sprite.
            arc_direction = 1 if rank == 0 else -1
            moving.append((rook_piece,rook_from,rook_to,0.0,arc_direction*CASTLING_ROOK_ARC_PIXELS))
        frame_total=max(1,end-start)
        # 30fps movement with quintic smootherstep easing. The captured piece
        # remains fully present until the attacker reaches its destination.
        travel_seconds = 0.80 if previous.is_castling(last) else MOVE_ANIMATION_SECONDS
        animation_frames=max(1,min(round(travel_seconds*fps),frame_total))
        capture_fade_frames=max(1,round(CAPTURE_FADE_SECONDS*fps))
        for frame_no in range(start,end):
            raw_progress=min(1.0,(frame_no-start+1)/animation_frames)
            # Quintic smootherstep: zero velocity/acceleration at both endpoints.
            progress=raw_progress*raw_progress*raw_progress*(raw_progress*(raw_progress*6-15)+10)
            if previous.is_castling(last):
                # Production castling choreography: king clears the path before rook starts.
                king_progress,rook_progress=castling_progress(raw_progress)
                animated=[(moving[0][0],moving[0][1],moving[0][2],king_progress),
                          (moving[1][0],moving[1][1],moving[1][2],rook_progress,moving[1][4])]
            else:
                animated=[(item[0],item[1],item[2],progress,item[4] if len(item)>4 else 0) for item in moving]
            # Begin the capture impact only AFTER the attacker has arrived.
            capture_progress=max(0.0,min(1.0,(frame_no-(start+animation_frames)+1)/capture_fade_frames))
            capture_effect=(captured_piece,capture_square,capture_progress) if captured_piece is not None else None
            frame=draw_board(pos,last,ply,white,black,event,year,result,notation,animated,capture_effect,previous)
            frame.save(frames_dir/f"frame_{frame_no:05d}.png")
    sfx=OUT/"wooden_moves.wav"
    make_sfx(sfx,90,sound_events)
    video=OUT/"famous_game_reel.mp4"
    subprocess.run(["ffmpeg","-y","-loglevel","error","-framerate",str(fps),"-i",str(frames_dir/"frame_%05d.png"),"-i",str(sfx),"-t","90","-vf","scale=1080:1920:flags=lanczos,format=yuv420p","-c:v","libx264","-preset","ultrafast","-crf","22","-c:a","aac","-b:a","160k","-shortest",str(video)],check=True)
    # Keep the full master and export four continuous 22.5-second parts.
    clips=[]
    for clip_index in range(4):
        clip=OUT/f"famous_game_part_{clip_index+1}.mp4"
        subprocess.run(["ffmpeg","-y","-loglevel","error","-ss",str(clip_index*22.5),"-i",str(video),"-t","22.5","-map","0:v:0","-map","0:a:0","-c:v","libx264","-preset","ultrafast","-crf","22","-c:a","aac","-b:a","160k","-movflags","+faststart",str(clip)],check=True)
        clips.append(clip)
    pgn_path=OUT/"full_game.pgn"
    with pgn_path.open("w",encoding="utf-8") as f:game.accept(chess.pgn.FileExporter(f))
    move_text=" ".join(f"{i//2+1}{'.' if i%2==0 else '...'}{v}" for i,v in enumerate(san))
    (OUT/"game_details.txt").write_text(
        f"ONLINEMANIA CHESS ACADEMY — DAILY FAMOUS GAME\nDate: {TODAY}\nWhite: {white}\nBlack: {black}\nEvent: {event}\nDate played: {headers.get('Date','Unknown')}\nResult: {result}\nTotal plies: {len(moves)}\nTotal moves: {len(moves)} half-moves\nSource: PGN Mentor player archive https://www.pgnmentor.com/files.html\nPGN source file: {slug}.pgn\nGame ID: {key}\n\nFULL VERIFIED MOVE LIST\n{move_text}\n",encoding="utf-8")
    metadata={"date":TODAY,"white":white,"black":black,"event":event,"game_date":headers.get("Date","Unknown"),"result":result,"plies":len(moves),"game_id":key,"source":"PGN Mentor","source_url":"https://www.pgnmentor.com/files.html","video":"famous_game_reel.mp4","duration_seconds":90,"clips":[p.name for p in clips],"clip_duration_seconds":22.5,"validation":engine_note,"audio_source":"assets/sfx/*.mp3 via scripts/lichess_sfx.py","audio_files":__import__("lichess_sfx").SOUND_FILES}
    (OUT/"metadata.json").write_text(json.dumps(metadata,ensure_ascii=False,indent=2),encoding="utf-8")
    guide=f"DAILY FAMOUS GAME REEL\n{white} vs {black}\n{event} ({year})\nResult: {result}\nDuration: 90 seconds total, split into four continuous 22.5-second clips.\nAll {len(moves)} plies replayed legally.\nPost the four parts in order (Part 1–4); the 90-second master is also included.\nCredit/source: PGN Mentor player archive.\n"
    (OUT/"POSTING_GUIDE.txt").write_text(guide,encoding="utf-8")
    zip_path=OUT/f"ONLINEMANIA_FAMOUS_GAME_{TODAY.replace('-','')}.zip"
    with zipfile.ZipFile(zip_path,"w",zipfile.ZIP_DEFLATED) as z:
        for name in ("famous_game_reel.mp4","famous_game_part_1.mp4","famous_game_part_2.mp4","famous_game_part_3.mp4","famous_game_part_4.mp4","full_game.pgn","game_details.txt","metadata.json","POSTING_GUIDE.txt"):
            z.write(OUT/name,name)
        if (OUT/"stockfish_position_analysis.json").exists():z.write(OUT/"stockfish_position_analysis.json","stockfish_position_analysis.json")
        z.write(sfx,"wooden_move_sounds.wav")
    history.setdefault("used_games",[]).append(key)
    if TODAY not in history.setdefault("dates",[]):history["dates"].append(TODAY)
    HISTORY.parent.mkdir(parents=True,exist_ok=True)
    HISTORY.write_text(json.dumps(history,ensure_ascii=False,indent=2),encoding="utf-8")
    print(f"SUCCESS: {white} vs {black} | {len(moves)} plies | 90s | {zip_path}")

if __name__=="__main__":main()
