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
BOARD=900
LEFT=(W-BOARD)//2
TOP=465
CELL=BOARD//8
COLORS={"light":"#E7D5B5","dark":"#9A6847","gold":"#D6B46C","ink":"#F7F0E2","muted":"#B7B0A2","bg":"#101B18"}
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
    """Famous Game uses the Daily Puzzle Reveal visual design."""
    cream="#FFF1DF"; chocolate="#351B0D"; caramel="#B88B61"; pale="#FFEFD6"; gold="#F3B91B"; ink="#2D170B"
    BL,BT,BS=75,480,930; C=BS//8
    im=Image.new("RGB",(W,H),cream); d=ImageDraw.Draw(im)
    d.line((145,48,330,48),fill=chocolate,width=4); d.line((750,48,935,48),fill=chocolate,width=4)
    d.text((W//2,20),"@MANIACHESSINDIA",font=font(34,True),fill=chocolate,anchor="mt")
    d.rounded_rectangle((105,92,975,180),radius=18,fill=chocolate)
    d.text((W//2,108),"FAMOUS GAME",font=font(43,True),fill=gold,anchor="mt")
    d.text((W//2,195),f"{white.upper()}  VS  {black.upper()}",font=font(25,True),fill=chocolate,anchor="mt")
    d.text((W//2,250),f"{event[:54]}  •  {year}",font=font(22,True),fill=chocolate,anchor="mt")
    side="WHITE" if board.turn==chess.WHITE else "BLACK"
    d.text((W//2,310),f"MOVE {(ply+1)//2}  •  {side} TO PLAY NEXT",font=font(23,True),fill=chocolate,anchor="mt")
    d.polygon([(105,390),(975,390),(930,470),(60,470)],fill=chocolate)
    d.text((W//2,405),"THE GAME UNFOLDS",font=font(43,True),fill=gold,anchor="mt")
    d.rectangle((66,471,1014,1420),fill=chocolate)
    for rank in range(7,-1,-1):
        for file in range(8):
            x=BL+file*C; y=BT+(7-rank)*C; sq=chess.square(file,rank)
            d.rectangle((x,y,x+C,y+C),fill=pale if (rank+file)%2==0 else caramel)
            if last_move and sq in (last_move.from_square,last_move.to_square): d.rectangle((x+2,y+2,x+C-2,y+C-2),outline=gold,width=5)
            if moving_pieces and any(item[2]==sq for item in moving_pieces): continue
            # During a capture animation the board is still the pre-move
            # position. Hide the stationary victim here and redraw it exactly
            # once in the fading overlay below; otherwise the opaque base
            # sprite remains visible underneath and defeats the fade.
            if capture_effect and sq == capture_effect[1]:
                continue
            piece=board.piece_at(sq)
            if piece:
                sprite=piece_sprite(piece,100); im.paste(sprite,(x+(C-100)//2,y+(C-100)//2),sprite)
    if capture_effect:
        captured,square,progress=capture_effect
        cx=BL+(chess.square_file(square)+0.5)*C; cy=BT+(7-chess.square_rank(square)+0.5)*C
        sprite=piece_sprite(captured,100).convert("RGBA")
        alpha=int(255*(1.0-max(0.0,min(1.0,progress))))
        sprite.putalpha(sprite.getchannel("A").point(lambda value:value*alpha//255))
        im.paste(sprite,(int(cx-50),int(cy-50)),sprite)
    if moving_pieces:
        for item in moving_pieces:
            piece,origin,dest,progress=item[:4]
            x1=BL+(chess.square_file(origin)+0.5)*C; y1=BT+(7-chess.square_rank(origin)+0.5)*C
            x2=BL+(chess.square_file(dest)+0.5)*C; y2=BT+(7-chess.square_rank(dest)+0.5)*C
            arrow=ImageDraw.Draw(im); arrow.line((x1,y1,x2,y2),fill="#C51D2A",width=7)
            angle=math.atan2(y2-y1,x2-x1); head=20
            arrow.polygon([(x2,y2),(x2-head*math.cos(angle-math.pi/6),y2-head*math.sin(angle-math.pi/6)),(x2-head*math.cos(angle+math.pi/6),y2-head*math.sin(angle+math.pi/6))],fill="#C51D2A")
            cx=x1+(x2-x1)*progress; cy=y1+(y2-y1)*progress
            sprite=piece_sprite(piece,100); im.paste(sprite,(int(cx-50),int(cy-50)),sprite)
    d=ImageDraw.Draw(im); cf=font(31,True)
    for file in range(8): d.text((BL+file*C+C//2,BT+BS+12),"abcdefgh"[file],font=cf,fill=chocolate,anchor="mt")
    for row in range(8): d.text((43,BT+row*C+C//2),str(8-row),font=cf,fill=chocolate,anchor="mm")
    d.rounded_rectangle((35,1450,1045,1850),radius=34,fill=chocolate)
    d.line((130,1495,245,1495),fill=cream,width=3); d.line((835,1495,950,1495),fill=cream,width=3)
    d.text((W//2,1467),"FOLLOW THE MASTER MOVES",font=font(34,True),fill=cream,anchor="mt")
    d.rounded_rectangle((78,1540,1002,1660),radius=30,fill=pale)
    d.text((W//2,1560),move_san or "GAME BEGINS",font=font(43 if len(move_san or "")<18 else 34,True),fill=ink,anchor="mt")
    d.text((W//2,1690),f"WHITE  {white}  •  BLACK  {black}",font=font(20,True),fill=cream,anchor="mt")
    d.text((W//2,1750),f"RESULT  {result}  •  {ply} HALF-MOVES",font=font(24,True),fill=gold,anchor="mt")
    return im


def draw_intro_card(white,black,event,year):
    """Premium opening title card in the Daily Puzzle Reveal visual identity."""
    cream="#FFF1DF"; chocolate="#351B0D"; gold="#F3B91B"; caramel="#B88B61"
    im=Image.new("RGB",(W,H),cream); d=ImageDraw.Draw(im)
    d.rounded_rectangle((34,34,W-34,H-34),radius=42,outline=chocolate,width=8)
    d.text((W//2,190),"@MANIACHESSINDIA",font=font(36,True),fill=chocolate,anchor="mt")
    d.rounded_rectangle((105,330,975,465),radius=24,fill=chocolate)
    d.text((W//2,360),"FAMOUS GAME",font=font(64,True),fill=gold,anchor="mt")
    d.text((W//2,570),"A GAME WORTH STUDYING",font=font(36,True),fill=chocolate,anchor="mt")
    d.line((180,660,900,660),fill=caramel,width=5)
    d.text((W//2,770),white.upper(),font=font(43,True),fill=chocolate,anchor="mt")
    d.text((W//2,850),"VS",font=font(32,True),fill=caramel,anchor="mt")
    d.text((W//2,925),black.upper(),font=font(43,True),fill=chocolate,anchor="mt")
    d.rounded_rectangle((100,1110,980,1300),radius=28,fill=chocolate)
    d.text((W//2,1140),event[:52],font=font(31,True),fill=cream,anchor="mt")
    d.text((W//2,1200),year,font=font(28,True),fill=gold,anchor="mt")
    d.text((W//2,1510),"WATCH THE MASTER MOVES",font=font(37,True),fill=chocolate,anchor="mt")
    d.text((W//2,1600),"FULL GAME • REAL TOURNAMENT",font=font(25,True),fill=caramel,anchor="mt")
    return im

def draw_result_card(white,black,event,year,result,plies):
    """Closing result card; reveal the official PGN result only at the end."""
    cream="#FFF1DF"; chocolate="#351B0D"; gold="#F3B91B"; caramel="#B88B61"
    im=Image.new("RGB",(W,H),cream); d=ImageDraw.Draw(im)
    d.rounded_rectangle((34,34,W-34,H-34),radius=42,outline=chocolate,width=8)
    d.text((W//2,180),"@MANIACHESSINDIA",font=font(36,True),fill=chocolate,anchor="mt")
    d.rounded_rectangle((105,310,975,445),radius=24,fill=chocolate)
    d.text((W//2,340),"GAME RESULT",font=font(62,True),fill=gold,anchor="mt")
    d.text((W//2,560),white.upper(),font=font(38,True),fill=chocolate,anchor="mt")
    d.text((W//2,625),"VS",font=font(28,True),fill=caramel,anchor="mt")
    d.text((W//2,690),black.upper(),font=font(38,True),fill=chocolate,anchor="mt")
    d.rounded_rectangle((100,850,980,1080),radius=30,fill=chocolate)
    result_label={"1-0":f"{white} WINS","0-1":f"{black} WINS","1/2-1/2":"DRAW"}.get(result,result)
    d.text((W//2,900),result_label.upper(),font=font(52,True),fill=gold,anchor="mt")
    d.text((W//2,990),f"OFFICIAL RESULT  •  {result}",font=font(27,True),fill=cream,anchor="mt")
    d.text((W//2,1240),event[:55],font=font(30,True),fill=chocolate,anchor="mt")
    d.text((W//2,1300),year,font=font(27,True),fill=caramel,anchor="mt")
    d.text((W//2,1480),f"{plies} HALF-MOVES",font=font(31,True),fill=chocolate,anchor="mt")
    d.text((W//2,1600),"FOLLOW FOR MORE FAMOUS GAMES",font=font(32,True),fill=chocolate,anchor="mt")
    d.text((W//2,1680),"@MANIACHESSINDIA",font=font(30,True),fill=gold,anchor="mt")
    return im

def make_sfx(path,seconds,events):
    """Mix the exact creator-supplied Daily Puzzle Reveal SFX at their authored offsets."""
    if not events:
        subprocess.run(["ffmpeg","-y","-loglevel","error","-f","lavfi","-i",
                        "anullsrc=r=44100:cl=stereo","-t",str(seconds),str(path)],check=True)
        return
    cmd=["ffmpeg","-y","-loglevel","error"]
    for _,name,_ in events:
        asset=ROOT/"assets"/"sfx"/name
        if not asset.is_file():
            raise FileNotFoundError(f"Daily Reveal sound asset missing: {asset}")
        cmd += ["-i",str(asset)]
    filters=[];labels=[]
    for idx,(when,_name,volume) in enumerate(events):
        delay=max(0,int(round(when*1000)))
        # Preserve the creator SFX dynamics. Apply only the authored per-event
        # gain here; do not normalize and massively amplify every individual hit.
        filters.append(f"[{idx}:a]silenceremove=start_periods=1:start_duration=0.02:start_threshold=-30dB,aresample=44100,volume={volume},adelay={delay}|{delay}[s{idx}]")
        labels.append(f"[s{idx}]")
    # Normalize once after the complete timeline is mixed. This keeps quiet
    # gaps natural, avoids flattening every hit, and matches Puzzle Reveal
    # loudness while protecting the final AAC encode from inter-sample clipping.
    filters.append(f"{''.join(labels)}amix=inputs={len(labels)}:duration=longest:dropout_transition=0:normalize=0,loudnorm=I=-16:TP=-1.0:LRA=11,apad,atrim=duration={seconds:.6f}[aout]")
    cmd += ["-filter_complex",";".join(filters),"-map","[aout]","-t",str(seconds),"-ar","44100","-ac","2",str(path)]
    subprocess.run(cmd,check=True)


def build_sound_events(states,fps,total_frames,offset_frames=0):
    """Use creator SFX: move at travel start; capture/castle on landing; mate just after."""
    events=[]
    for idx in range(1,len(states)):
        previous=states[idx-1][0]; current=states[idx][0]; move=states[idx][1]
        start=round(idx*total_frames/len(states))
        end=round((idx+1)*total_frames/len(states))
        travel_frames=max(1,min(18,end-start))
        move_start=(offset_frames+start)/fps
        move_end=(offset_frames+start+travel_frames)/fps
        events.append((move_start,"01_move_sound.mp3",0.78))
        if previous.is_capture(move):
            events.append((move_end,"02_sound.mp3",0.90))
        if previous.is_castling(move):
            events.append((move_end,"03_sound.mp3",0.90))
        if current.is_checkmate():
            events.append((move_end+0.08,"04_sound.mp3",0.95))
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
    # Reserve clean intro/outro beats while preserving the exact 90-second master.
    fps=24
    total_frames=90*fps
    intro_frames=60
    outro_frames=72
    play_frames=total_frames-intro_frames-outro_frames
    frames_dir=OUT/"frames";frames_dir.mkdir(exist_ok=True)
    white=headers.get("White","White");black=headers.get("Black","Black")
    event=headers.get("Event","Recorded tournament game");year=headers.get("Date","????")[:4]
    intro=draw_intro_card(white,black,event,year)
    for frame_no in range(intro_frames):
        intro.save(frames_dir/f"frame_{frame_no:05d}.png")
    for idx,(pos,last,ply,notation) in enumerate(states):
        start=intro_frames+round(idx*play_frames/len(states));end=intro_frames+round((idx+1)*play_frames/len(states))
        if idx == 0:
            frame=draw_board(pos,last,ply,white,black,event,year,result,notation)
            for frame_no in range(start,end):
                frame.save(frames_dir/f"frame_{frame_no:05d}.png")
            continue
        previous=states[idx-1][0]
        mover=previous.piece_at(last.from_square)
        if mover is None:
            raise RuntimeError(f"Animation source square empty at ply {ply}: {last.uci()}")
        moving=[(mover,last.from_square,last.to_square,0.0)]
        captured_piece=previous.piece_at(last.to_square)
        capture_square=last.to_square
        if previous.is_en_passant(last):
            capture_square=chess.square(chess.square_file(last.to_square),chess.square_rank(last.from_square))
            captured_piece=previous.piece_at(capture_square)
        frame_total=max(1,end-start)
        # Exact Daily Reveal choreography: 18 travel frames, 12-frame post-move hold.
        animation_frames=max(1,min(18,frame_total))
        for frame_no in range(start,end):
            raw=min(1.0,(frame_no-start+1)/animation_frames)
            progress=raw*raw*(3-2*raw)
            animated=[(mover,last.from_square,last.to_square,progress)]
            # Victim stays visible during travel, then fades only after landing.
            fade_frames=max(1,round(CAPTURE_FADE_SECONDS*fps))
            capture_progress=(frame_no-start-animation_frames+1)/fade_frames
            capture_effect=(captured_piece,capture_square,max(0.0,min(1.0,capture_progress))) if captured_piece is not None and frame_no < start+animation_frames+fade_frames else None
            frame=draw_board(pos,last,ply,white,black,event,year,result,notation,animated,capture_effect,previous)
            frame.save(frames_dir/f"frame_{frame_no:05d}.png")
    # Use the same frame-indexed timeline as the rendered movement.
    # This keeps move/capture/castling/checkmate cues aligned to the exact
    # travel start and landing frame, including the final position timing.
    sound_events=build_sound_events(states,fps,play_frames,intro_frames)
    outro=draw_result_card(white,black,event,year,result,len(moves))
    for frame_no in range(total_frames-outro_frames,total_frames):
        outro.save(frames_dir/f"frame_{frame_no:05d}.png")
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
    metadata={"date":TODAY,"white":white,"black":black,"event":event,"game_date":headers.get("Date","Unknown"),"result":result,"plies":len(moves),"game_id":key,"source":"PGN Mentor","source_url":"https://www.pgnmentor.com/files.html","video":"famous_game_reel.mp4","duration_seconds":90,"clips":[p.name for p in clips],"clip_duration_seconds":22.5,"validation":engine_note,"audio_source":"Exact Daily Puzzle Solution Reveal creator-supplied SFX and matching per-event gains","audio_files":["01_move_sound.mp3","02_sound.mp3","03_sound.mp3","04_sound.mp3"],"audio_gain":{"move":0.78,"capture":0.90,"castling":0.90,"checkmate":0.95},"intro_card_seconds":2.5,"result_card_seconds":3.0}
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
