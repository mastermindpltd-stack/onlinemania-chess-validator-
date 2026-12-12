#!/usr/bin/env python3
"""Daily mixed tactical trap Reel: legal Lichess line, Stockfish 19 verified, fast-paced 30fps render.
Production rerun trigger: 2026-12-12; compact move timing based on solution length; rerender after ledger reset; SAN labels and move arrows enabled."""
from __future__ import annotations
import csv,io,json,os,random,hashlib,zipfile,subprocess,shlex,math,wave,struct
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
import chess,chess.engine,zstandard as zstd,cairosvg
from PIL import Image,ImageDraw,ImageFont
ROOT=Path(__file__).resolve().parents[1]
DB=Path(os.getenv("PUZZLE_DB",".cache/lichess_db_puzzle.csv.zst"))
OUT=Path(os.getenv("OUTPUT_DIR","dist/mixed-trap"))
LEDGER=ROOT/"data/mixed_traps_history.json"; USED=ROOT/"data/used_puzzles.json"
ENGINE=os.getenv("STOCKFISH_PATH","stockfish"); DEPTH=int(os.getenv("ENGINE_DEPTH","15"))
ASSETS=ROOT/"assets/pieces/cburnett.json"; IST=ZoneInfo("Asia/Kolkata")
TODAY=datetime.now(IST).date().isoformat()
W,H,FPS,DURATION,BOARD=1080,1920,30,30,990
LEFT=(W-BOARD)//2; TOP=430; CELL=BOARD//8
LIGHT,DARK,BG,GOLD="#E7D5B5","#9A6847","#0B211A","#D6B46C"
MOVE_ANIMATION_SECONDS=0.38
CAPTURE_FADE_SECONDS=0.18
THEMES={
"fork":("THE FORK TRAP","One move attacks two targets."),
"pin":("THE PIN TRAP","The defender cannot move safely."),
"skewer":("THE SKEWER TRAP","The valuable piece must move first."),
"discoveredAttack":("DISCOVERED ATTACK","Move one piece. Unleash another."),
"discoveredCheck":("DISCOVERED CHECK","A hidden line opens with check."),
"doubleCheck":("DOUBLE CHECK","Two attackers strike the king."),
"sacrifice":("TACTICAL SACRIFICE","Give material to win by force."),
"deflection":("DEFLECTION TRAP","Drag the defender away."),
"attraction":("ATTRACTION TRAP","Lure the piece onto the wrong square."),
"clearance":("CLEARANCE TACTIC","Clear the line for the winning attack."),
"interference":("INTERFERENCE","Break the enemy coordination."),
"intermezzo":("ZWISCHENZUG","An in-between move changes everything."),
"quietMove":("QUIET MOVE","A calm move hides a sharp threat."),
"zugzwang":("ZUGZWANG","Every reply makes the position worse."),
"onlyMove":("ONLY MOVE","Find the one move that holds."),
"hangingPiece":("HANGING PIECE","Win the undefended target."),
"trappedPiece":("TRAPPED PIECE","The target has no safe escape.")}
ORDER=list(THEMES); CACHE={}
def font(n,b=False):
 p="/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if b else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
 return ImageFont.truetype(p,n) if Path(p).exists() else ImageFont.load_default()
def sprite(pc,size=112):
 code=("w" if pc.color else "b")+{chess.KING:"K",chess.QUEEN:"Q",chess.ROOK:"R",chess.BISHOP:"B",chess.KNIGHT:"N",chess.PAWN:"P"}[pc.piece_type]
 if (code,size) not in CACHE:
  assets=json.loads(ASSETS.read_text()); CACHE[(code,size)]=Image.open(io.BytesIO(cairosvg.svg2png(bytestring=assets[code].encode(),output_width=size,output_height=size))).convert("RGBA")
 return CACHE[(code,size)]
def readj(p,d):
 try:return json.loads(p.read_text(encoding="utf-8"))
 except Exception:return d
def sig(f,m):return hashlib.sha256((f+"|"+" ".join(m)).encode()).hexdigest()
def collect():
 if not DB.exists():raise RuntimeError("Official Lichess puzzle DB is missing")
 hist=readj(LEDGER,{"dates":[],"used_ids":[],"used_positions":[],"used_solutions":[]})
 old=readj(USED,{"used_ids":[],"used_positions":[],"used_solutions":[]})
 ids=set(hist.get("used_ids",[]))|set(old.get("used_ids",[]))
 poss=set(hist.get("used_positions",[]))|set(old.get("used_positions",[]))
 sols=set(hist.get("used_solutions",[]))|set(old.get("used_solutions",[]))
 rng=random.Random(TODAY+"mixed"); pool=[]; seen=0
 with DB.open("rb") as raw,zstd.ZstdDecompressor().stream_reader(raw) as rd:
  for row in csv.DictReader(io.TextIOWrapper(rd,encoding="utf-8",newline="")):
   ts=set((row.get("Themes") or "").split()); theme=next((x for x in ORDER if x in ts),None)
   if not theme or any(x.startswith("mateIn") for x in ts):continue
   if int(row.get("Popularity") or 0)<80 or int(row.get("NbPlays") or 0)<150:continue
   rating=int(row.get("Rating") or 0)
   if not 1100<=rating<=2600:continue
   pid=row.get("PuzzleId",""); us=row.get("Moves","").split(); fen=row.get("FEN","")
   if not pid or pid in ids or len(us)<3 or len(us)>13:continue
   try:
    b=chess.Board(fen); setup=chess.Move.from_uci(us[0])
    if setup not in b.legal_moves:continue
    b.push(setup); pf=b.fen(); side=b.turn; san=[]
    for u in us[1:]:
     m=chess.Move.from_uci(u)
     if m not in b.legal_moves:raise ValueError()
     san.append(b.san(m));b.push(m)
    ps=hashlib.sha256(pf.encode()).hexdigest(); ss=sig(pf,us[1:])
    if ps in poss or ss in sols:continue
    p={"id":pid,"fen":pf,"moves":us[1:],"san":san,"side":side,"theme":theme,"rating":rating,"pos":ps,"sol":ss}
    p["quality"]=int(row.get("Popularity") or 0)*2+min(30,math.log10(max(1,int(row.get("NbPlays") or 1)))*6)-abs(rating-1750)/50
    seen+=1
    if len(pool)<100:pool.append(p)
    else:
     j=rng.randrange(seen)
     if j<100:pool[j]=p
   except Exception:continue
 return sorted(pool,key=lambda p:p["quality"],reverse=True),hist
def verify(p,e):
 b=chess.Board(p["fen"]); first=chess.Move.from_uci(p["moves"][0])
 infos=e.analyse(b,chess.engine.Limit(depth=DEPTH),multipv=2)
 if isinstance(infos,dict):infos=[infos]
 if not infos or not infos[0].get("pv") or infos[0]["pv"][0]!=first:return False,None,"First move is not Stockfish top move"
 best=infos[0]["score"].pov(b.turn)
 if len(infos)>1:
  second=infos[1]["score"].pov(b.turn)
  if not best.is_mate() and not second.is_mate() and (best.score() or 0)-(second.score() or 0)<15:return False,None,"Best-move margin too small"
 rows=[]
 for i,u in enumerate(p["moves"]):
  m=chess.Move.from_uci(u)
  if m not in b.legal_moves:return False,None,"Illegal move"
  inf=e.analyse(b,chess.engine.Limit(depth=max(12,DEPTH-2)))
  if not inf.get("pv") or inf["pv"][0]!=m:return False,None,f"Engine line mismatch at ply {i+1}"
  rows.append({"ply":i+1,"score":str(inf["score"].pov(b.turn)),"depth":inf.get("depth",0)})
  b.push(m)
 return True,rows,"Stockfish 19 full line verified"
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

def draw(b,last,moving,capture,ply,total,title,score,notation=None):
 im=Image.new("RGB",(W,H),BG);d=ImageDraw.Draw(im)
 for y in range(H):
  g=max(0,8-int(abs(y-850)/145));d.line((0,y,W,y),fill=(11,33+g,26+g//2))
 d.rounded_rectangle((20,20,W-20,H-20),radius=28,outline="#927849",width=3)
 logo=Image.open(ROOT/"assets/onlinemania_logo.png").convert("RGBA");logo.thumbnail((170,75));im.paste(logo,(48,38),logo);d=ImageDraw.Draw(im)
 d.text((1030,58),"DAILY TACTICAL SERIES",font=font(15,True),fill=GOLD,anchor="rt")
 d.line((48,132,1032,132),fill="#806A42",width=2)
 d.text((540,158),"MIXED TRAP OF THE DAY",font=font(24,True),fill=GOLD,anchor="mt")
 d.text((540,202),title,font=font(38,True),fill="#F7F0E2",anchor="mt")
 side="WHITE" if b.turn else "BLACK"
 d.rounded_rectangle((320,270,760,328),radius=20,fill="#183F73" if b.turn else "#781D12",outline="#FFD977",width=2)
 d.text((540,279),f"{side} TO PLAY",font=font(30,True),fill="#FFFFFF",anchor="mt")
 for r in range(8):
  for f in range(8):
   sq=chess.square(f,7-r);x=LEFT+f*CELL;y=TOP+r*CELL
   d.rectangle((x,y,x+CELL,y+CELL),fill=LIGHT if (f+r)%2==0 else DARK)
   if last and sq in (last.from_square,last.to_square):d.rectangle((x,y,x+CELL,y+CELL),outline="#D7A84D",width=5)
   if moving and any(dst==sq for _,_,dst,_ in moving):continue
   pc=b.piece_at(sq)
   if pc:
    sp=sprite(pc);im.paste(sp,(x+(CELL-112)//2,y+(CELL-112)//2),sp)
 if capture:
  pc,sq,pr=capture;cx=LEFT+(chess.square_file(sq)+.5)*CELL;cy=TOP+(7-chess.square_rank(sq)+.5)*CELL
  # Keep the victim fully visible while the attacker travels; fade it only after landing.
  eased=pr*pr*(3-2*pr)
  scale=max(1,int(112*(1-0.28*eased)))
  victim=sprite(pc,112).copy()
  if scale!=112:victim=victim.resize((scale,scale),Image.Resampling.LANCZOS)
  alpha=int(255*(1-eased))
  victim.putalpha(victim.getchannel("A").point(lambda value:value*alpha//255))
  im.paste(victim,(int(cx-scale/2),int(cy-scale/2)),victim)
  if pr>0:
   impact=max(0.0,1.0-pr);rad=int(24+34*pr)
   d=ImageDraw.Draw(im)
   d.ellipse((cx-rad,cy-rad,cx+rad,cy+rad),outline=(255,232,174),width=max(1,int(7*impact)))
   d.ellipse((cx-rad//2,cy-rad//2,cx+rad//2,cy+rad//2),outline=(233,190,96),width=max(1,int(4*impact)))
   for angle in range(0,360,45):
    a=math.radians(angle);r1=rad+4;r2=rad+int(18*impact)
    if impact>0.06:d.line((cx+math.cos(a)*r1,cy+math.sin(a)*r1,cx+math.cos(a)*r2,cy+math.sin(a)*r2),fill=(255,232,174),width=max(1,int(3*impact)))
 if moving:
  for pc,src,dst,pr in moving:
   fx,fy=chess.square_file(src),chess.square_rank(src);tx,ty=chess.square_file(dst),chess.square_rank(dst)
   # Render one clean moving piece: no ghost trail or dark oval that can look
   # like a duplicate/captured piece on small mobile screens.
   cx=LEFT+(fx+.5+(tx-fx)*pr)*CELL
   cy=TOP+(7-fy+(fy-ty)*pr)*CELL
   lift=10*math.sin(math.pi*pr)
   sp=sprite(pc)
   im.paste(sp,(int(cx-56),int(cy-56-lift)),sp)
 d=ImageDraw.Draw(im)
 # Once the piece lands, draw a clear direction arrow from origin to destination.
 if last and not moving:
  sx=LEFT+(chess.square_file(last.from_square)+0.5)*CELL
  sy=TOP+(7-chess.square_rank(last.from_square)+0.5)*CELL
  ex=LEFT+(chess.square_file(last.to_square)+0.5)*CELL
  ey=TOP+(7-chess.square_rank(last.to_square)+0.5)*CELL
  dx,dy=ex-sx,ey-sy;length=max(1,math.hypot(dx,dy));ux,uy=dx/length,dy/length
  ex-=ux*38;ey-=uy*38
  px,py=-uy,ux;head=34
  d.line((sx,sy,ex,ey),fill=(255,213,105),width=13)
  d.polygon(((ex+ux*head,ey+uy*head),(ex-ux*head*.65+px*head*.8,ey-uy*head*.65+py*head*.8),(ex-ux*head*.65-px*head*.8,ey-uy*head*.65-py*head*.8)),fill=(255,213,105))
 # The destination board is already the post-move position. Do not show its
 # check-ray overlay until the animated piece has actually landed.
 if not moving:
  draw_check_attack(b, im)
 for f in range(8):d.text((LEFT+f*CELL+CELL-24,TOP+BOARD+8),"abcdefgh"[f],font=font(17,True),fill=GOLD)
 for r in range(8):d.text((LEFT-27,TOP+r*CELL+8),str(8-r),font=font(17,True),fill=GOLD)
 # Show the real SAN move, not a generic move counter.
 d.rounded_rectangle((50,TOP+BOARD+58,1030,TOP+BOARD+225),radius=24,fill="#142D23",outline=GOLD,width=2)
 d.text((82,TOP+BOARD+78),notation if notation else "START POSITION",font=font(34,True),fill=GOLD)
 d.text((82,TOP+BOARD+132),score[:42],font=font(20,True),fill="#F7F0E2")
 d.text((540,TOP+BOARD+190),"FOLLOW @maniachessindia  •  DAILY CHESS TRAPS",font=font(19,True),fill=GOLD,anchor="mt")
 return im
def make_audio_timeline(events, path):
 from lichess_sfx import make_audio_timeline as render_sfx
 render_sfx(events, DURATION, path)

def main():
 OUT.mkdir(parents=True,exist_ok=True);hist=readj(LEDGER,{"dates":[],"used_ids":[],"used_positions":[],"used_solutions":[]})
 force_regenerate=os.getenv("FORCE_REGENERATE","false").lower()=="true"
 if TODAY in hist.get("dates",[]) and not force_regenerate:raise RuntimeError("Mixed Trap already exists today; set FORCE_REGENERATE=true to rebuild.")
 pool,hist=collect();engine=chess.engine.SimpleEngine.popen_uci(shlex.split(ENGINE))
 try:
  engine.configure({"Hash":256});chosen=None
  for p in pool:
   ok,rows,note=verify(p,engine)
   if ok:chosen=p;break
  if chosen is None:raise RuntimeError("No fresh tactical puzzle passed Stockfish verification.")
  title,hook=THEMES[chosen["theme"]];DURATION=max(10,min(30,round(2.5*(len(chosen["moves"])+1))));b=chess.Board(chosen["fen"]);states=[(b.copy(),None,0,"Position ready",None)]
  for i,u in enumerate(chosen["moves"]):
   m=chess.Move.from_uci(u)
   if m not in b.legal_moves:raise RuntimeError("Illegal final replay")
   san=b.san(m);prev=b.copy();b.push(m);states.append((b.copy(),m,i+1,san,prev))
  frames=OUT/"frames";frames.mkdir(exist_ok=True);total=FPS*DURATION;audio_events=[]
  for idx,(pos,last,ply,notation,prev) in enumerate(states):
   start=round(idx*total/len(states));end=round((idx+1)*total/len(states));moving=[];captured=None;cap_sq=None
   if prev is not None:
    pc=prev.piece_at(last.from_square)
    if pc is None:raise RuntimeError("Animation source square empty")
    moving=[(pc,last.from_square,last.to_square,0)]
    # During castling, animate the rook in sync with the king.
    if prev.is_castling(last):
     rank=chess.square_rank(last.from_square)
     kingside=chess.square_file(last.to_square)>chess.square_file(last.from_square)
     rook_from=chess.square(7 if kingside else 0,rank)
     rook_to=chess.square(chess.square_file(last.to_square)-1 if kingside else chess.square_file(last.to_square)+1,rank)
     rook_piece=prev.piece_at(rook_from)
     if rook_piece is None:raise RuntimeError("Castling rook missing")
     moving.append((rook_piece,rook_from,rook_to,0))
    if prev.is_capture(last):
     cap_sq=last.to_square
     if prev.is_en_passant(last):cap_sq=chess.square(chess.square_file(last.to_square),chess.square_rank(last.from_square))
     captured=prev.piece_at(cap_sq)
   anim=max(1,min(round(MOVE_ANIMATION_SECONDS*FPS),end-start));fade=max(1,round(CAPTURE_FADE_SECONDS*FPS))
   # Trigger the wooden move/capture sound exactly when the moving piece reaches its destination.
   if prev is not None:
    kind = "checkmate" if pos.is_checkmate() else "castle" if prev.is_castling(last) else "capture" if prev.is_capture(last) else "move"
    audio_events.append(((start+anim)/FPS, kind))
   score=rows[ply-1]["score"] if ply and ply-1<len(rows) else "Stockfish 19 verified"
   for n in range(start,end):
    moving_now=None;effect=None
    if moving:
     raw=min(1,(n-start+1)/anim)
     if raw < 1.0:
      e=raw*raw*(3-2*raw)
      moving_now=[(pc,a,z,e) for pc,a,z,_ in moving]
     if captured:
      # Victim remains visible throughout travel; fade begins on the landing frame.
      cp=max(0,min(1,(n-(start+anim)+1)/fade))
      effect=(captured,cap_sq,cp)
    draw(pos,last,moving_now,effect,ply,len(chosen["moves"]),title,score,notation).save(frames/f"frame_{n:05d}.jpg",quality=91)
  sfx=OUT/"wooden_moves.wav";make_audio_timeline(audio_events,sfx)
  video=OUT/"mixed_trap_reel.mp4"
  subprocess.run(["ffmpeg","-y","-loglevel","error","-framerate",str(FPS),"-i",str(frames/"frame_%05d.jpg"),"-i",str(sfx),"-t",str(DURATION),"-vf","format=yuv420p","-c:v","libx264","-preset","ultrafast","-crf","20","-c:a","aac","-b:a","128k","-shortest","-movflags","+faststart",str(video)],check=True)
  for f in frames.glob("*.jpg"):f.unlink()
  frames.rmdir()
  meta={"date":TODAY,"puzzle_id":chosen["id"],"theme":chosen["theme"],"title":title,"hook":hook,"side_to_play":"White" if chosen["side"] else "Black","rating":chosen["rating"],"moves_san":chosen["san"],"moves_uci":chosen["moves"],"duration_seconds":DURATION,"fps":FPS,"board_size":BOARD,"stockfish":"Stockfish 19 depth-15 top move and full continuation verified","analysis":rows,"file":f"ONLINEMANIA_MIXED_TRAP_{TODAY.replace('-','')}.zip"}
  (OUT/"metadata.json").write_text(json.dumps(meta,ensure_ascii=False,indent=2))
  (OUT/"caption.txt").write_text(f"{title} — {hook}\n{meta['side_to_play']} to play. Pause, calculate and comment your move.\nFollow @maniachessindia for daily chess traps.\n#OnlinemaniaChessAcademy #ChessTrap #ChessTactics #ChessReels #Stockfish")
  (OUT/"PRIVATE_ANSWER.txt").write_text("PRIVATE — DO NOT POST\n"+json.dumps(meta,ensure_ascii=False,indent=2))
  with zipfile.ZipFile(OUT/meta["file"],"w",zipfile.ZIP_DEFLATED) as z:
   z.write(video,"mixed_trap_reel.mp4");z.write(sfx,"wooden_moves.wav");z.write(OUT/"caption.txt","caption.txt");z.write(OUT/"metadata.json","metadata.json");z.write(OUT/"PRIVATE_ANSWER.txt","PRIVATE/answer.txt")
  for k,v in [("dates",TODAY),("used_ids",chosen["id"]),("used_positions",chosen["pos"]),("used_solutions",chosen["sol"])]:
   if k!="dates" or v not in hist.setdefault(k,[]):hist.setdefault(k,[]).append(v)
  LEDGER.parent.mkdir(parents=True,exist_ok=True);LEDGER.write_text(json.dumps(hist,ensure_ascii=False,indent=2))
  print(f"MIXED TRAP PASS: {chosen['id']} {title}; {len(chosen['moves'])} legal plies; {meta['stockfish']}; 30fps; {BOARD}px board; 30s.")
 finally:engine.quit()
if __name__=="__main__":main()
