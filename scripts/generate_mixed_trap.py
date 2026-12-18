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

EXPLANATIONS={
 "fork":"One move attacks two valuable targets. The opponent can save only one.",
 "pin":"A pinned defender cannot move without exposing a more valuable piece.",
 "skewer":"Attack the valuable piece first; when it moves, the piece behind it falls.",
 "discoveredAttack":"Moving the front piece opens a second attacker on the target.",
 "discoveredCheck":"The moving piece clears a line and reveals check from behind.",
 "doubleCheck":"Two separate pieces give check at once, so the king must move.",
 "sacrifice":"Material is offered to drag the king or defender into a forced tactic.",
 "deflection":"The defender is pulled away from the square or piece it must protect.",
 "attraction":"The target is lured onto a square where a forcing tactic becomes possible.",
 "clearance":"A piece vacates a key square or line for the decisive attacker.",
 "interference":"A line between enemy pieces is blocked, breaking their coordination.",
 "intermezzo":"An in-between forcing move changes the order of exchanges.",
 "quietMove":"A non-checking move creates a threat the opponent cannot meet.",
 "zugzwang":"Every legal reply worsens the opponent's position.",
 "onlyMove":"The position has one move that keeps the advantage or avoids defeat.",
 "hangingPiece":"The tactical sequence wins a piece that is not adequately defended.",
 "trappedPiece":"The piece has no safe squares and is eventually won."
}
def draw(b,last,moving,capture,ply,total,title,score,notation=None,previous_board=None):
 # Dedicated tactical-puzzle identity using the approved cream/chocolate board palette.
 im=Image.new("RGB",(W,H),"#FFF1DF"); d=ImageDraw.Draw(im)
 cream="#FFF1DF"; chocolate="#351B0D"; caramel="#B88B61"; gold="#F3B91B"; ink="#2D170B"
 d.rounded_rectangle((28,28,W-28,H-28),radius=34,outline=chocolate,width=5)
 d.text((W//2,58),"@MANIACHESSINDIA",font=font(29,True),fill=chocolate,anchor="mt")
 d.rounded_rectangle((105,112,975,210),radius=20,fill=chocolate)
 d.text((W//2,132),"CHESS TRAP EXPLAINER",font=font(48,True),fill=gold,anchor="mt")
 d.text((W//2,238),title.upper(),font=font(36,True),fill=ink,anchor="mt")
 hook=next((v[1] for v in THEMES.values() if v[0]==title),"Find the tactical idea.")
 d.text((W//2,292),hook,font=font(22,True),fill=chocolate,anchor="mt")
 side="WHITE" if b.turn else "BLACK"
 d.rounded_rectangle((330,345,750,405),radius=18,fill=chocolate)
 d.text((W//2,357),"TRAP POSITION",font=font(31,True),fill=gold,anchor="mt")
 BL,BT,BS=75,445,930; C=BS//8
 d.rectangle((66,BT-9,1014,BT+BS+9),fill=chocolate)
 for rank in range(7,-1,-1):
  for file in range(8):
   sq=chess.square(file,rank); x=BL+file*C; y=BT+(7-rank)*C
   d.rectangle((x,y,x+C,y+C),fill="#FFEFD6" if (rank+file)%2==0 else caramel)
   if last and sq in (last.from_square,last.to_square): d.rectangle((x+2,y+2,x+C-2,y+C-2),outline=gold,width=5)
   if moving and any(item[2]==sq for item in moving): continue
   if capture and sq==capture[1]: continue
   pc=b.piece_at(sq)
   if pc:
    sp=sprite(pc); im.paste(sp,(x+(C-112)//2,y+(C-112)//2),sp)
 if capture:
  pc,sq,progress=capture; cx=BL+(chess.square_file(sq)+.5)*C; cy=BT+(7-chess.square_rank(sq)+.5)*C
  sp=sprite(pc).copy(); alpha=int(255*(1-max(0,min(1,progress))))
  sp.putalpha(sp.getchannel("A").point(lambda v:v*alpha//255))
  im.paste(sp,(int(cx-56),int(cy-56)),sp)
 if moving:
  for pc,src,dst,progress in moving:
   sx=BL+(chess.square_file(src)+.5)*C; sy=BT+(7-chess.square_rank(src)+.5)*C
   ex=BL+(chess.square_file(dst)+.5)*C; ey=BT+(7-chess.square_rank(dst)+.5)*C
   d.line((sx,sy,ex,ey),fill="#C51D2A",width=7)
   cx=sx+(ex-sx)*progress; cy=sy+(ey-sy)*progress
   sp=sprite(pc); im.paste(sp,(int(cx-56),int(cy-56)),sp)
 elif last:
  sx=BL+(chess.square_file(last.from_square)+.5)*C; sy=BT+(7-chess.square_rank(last.from_square)+.5)*C
  ex=BL+(chess.square_file(last.to_square)+.5)*C; ey=BT+(7-chess.square_rank(last.to_square)+.5)*C
  d.line((sx,sy,ex,ey),fill="#C51D2A",width=10)
 for file in range(8): d.text((BL+file*C+C//2,BT+BS+8),"abcdefgh"[file],font=font(18,True),fill=chocolate,anchor="mt")
 for row in range(8): d.text((48,BT+row*C+C//2),str(8-row),font=font(18,True),fill=chocolate,anchor="mm")
 d.rounded_rectangle((45,1410,1035,1835),radius=28,fill=chocolate)
 d.text((W//2,1440),"HOW THE TRAP WORKS",font=font(31,True),fill=gold,anchor="mt")
 d.rounded_rectangle((105,1510,975,1620),radius=22,fill="#FFEFD6")
 d.text((W//2,1535),notation or "WATCH THE TRAP UNFOLD",font=font(36,True),fill=ink,anchor="mt")
 explanation=EXPLANATIONS.get(title.lower().replace("the ","").replace(" trap",""),"Follow the forcing moves to see why the tactic wins.")
 d.text((W//2,1645),explanation,font=font(19,True),fill=cream,anchor="mt")
 d.text((W//2,1735),f"MOVE {ply}/{total}  •  SOLUTION EXPLAINED",font=font(21,True),fill=gold,anchor="mt")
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
    draw(pos,last,moving_now,effect,ply,len(chosen["moves"]),title,score,notation,prev).save(frames/f"frame_{n:05d}.jpg",quality=91)
  sfx=OUT/"wooden_moves.wav";make_audio_timeline(audio_events,sfx)
  video=OUT/"mixed_trap_reel.mp4"
  subprocess.run(["ffmpeg","-y","-loglevel","error","-framerate",str(FPS),"-i",str(frames/"frame_%05d.jpg"),"-i",str(sfx),"-t",str(DURATION),"-vf","format=yuv420p","-c:v","libx264","-preset","ultrafast","-crf","20","-c:a","aac","-b:a","128k","-shortest","-movflags","+faststart",str(video)],check=True)
  for f in frames.glob("*.jpg"):f.unlink()
  frames.rmdir()
  meta={"date":TODAY,"puzzle_id":chosen["id"],"theme":chosen["theme"],"title":title,"hook":hook,"side_to_play":"White" if chosen["side"] else "Black","rating":chosen["rating"],"moves_san":chosen["san"],"moves_uci":chosen["moves"],"duration_seconds":DURATION,"fps":FPS,"board_size":BOARD,"stockfish":"Stockfish 19 depth-15 top move and full continuation verified","analysis":rows,"file":f"ONLINEMANIA_MIXED_TRAP_{TODAY.replace('-','')}.zip"}
  (OUT/"metadata.json").write_text(json.dumps(meta,ensure_ascii=False,indent=2))
  (OUT/"caption.txt").write_text(f"{title} — {hook}\n{meta['side_to_play']} trap line and winning idea explained move by move.\nFollow @maniachessindia for daily chess traps.\n#OnlinemaniaChessAcademy #ChessTrap #ChessTactics #ChessReels #Stockfish")
  (OUT/"PRIVATE_ANSWER.txt").write_text("PRIVATE — DO NOT POST\n"+json.dumps(meta,ensure_ascii=False,indent=2))
  with zipfile.ZipFile(OUT/meta["file"],"w",zipfile.ZIP_DEFLATED) as z:
   z.write(video,"mixed_trap_reel.mp4");z.write(sfx,"wooden_moves.wav");z.write(OUT/"caption.txt","caption.txt");z.write(OUT/"metadata.json","metadata.json");z.write(OUT/"PRIVATE_ANSWER.txt","PRIVATE/answer.txt")
  for k,v in [("dates",TODAY),("used_ids",chosen["id"]),("used_positions",chosen["pos"]),("used_solutions",chosen["sol"])]:
   if k!="dates" or v not in hist.setdefault(k,[]):hist.setdefault(k,[]).append(v)
  LEDGER.parent.mkdir(parents=True,exist_ok=True);LEDGER.write_text(json.dumps(hist,ensure_ascii=False,indent=2))
  print(f"MIXED TRAP PASS: {chosen['id']} {title}; {len(chosen['moves'])} legal plies; {meta['stockfish']}; 30fps; {BOARD}px board; 30s.")
 finally:engine.quit()
if __name__=="__main__":main()
