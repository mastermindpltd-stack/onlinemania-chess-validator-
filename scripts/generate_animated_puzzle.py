#!/usr/bin/env python3
"""Create an isolated, Stockfish-verified animated Lichess puzzle sample."""
from __future__ import annotations
import hashlib, importlib.util, json, os, random, shlex, subprocess, tempfile, zipfile
from datetime import datetime, timezone
from pathlib import Path
import chess, chess.engine
from PIL import Image, ImageDraw, ImageFont
import cairosvg

ROOT=Path(__file__).resolve().parents[1]
OUT=Path(os.getenv("OUTPUT_DIR","dist/animated-puzzle"))
DB=Path(os.getenv("PUZZLE_DB",".cache/lichess_db_puzzle.csv.zst"))
ENGINE=os.getenv("STOCKFISH_PATH","node scripts/stockfish_bridge.cjs")
DEPTH=int(os.getenv("ENGINE_DEPTH","17"))
LEDGER=ROOT/"data"/"animated_puzzles_used.json"
EXISTING=ROOT/"data"/"used_puzzles.json"
ASSETS=ROOT/"assets"/"pieces"/"cburnett.json"
W,H=1080,1920
BOARD_X,BOARD_Y,SIZE=90,450,900
CELL=SIZE//8
FPS=30
BG=(13,42,32); LIGHT=(222,216,190); DARK=(111,145,117); GOLD=(226,194,105); WHITE=(248,247,238)

def load_module():
    spec=importlib.util.spec_from_file_location("daily_generator",ROOT/"scripts"/"generate_daily.py")
    mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); return mod

def read_json(path):
    if not path.exists(): return {}
    try: return json.loads(path.read_text(encoding="utf-8"))
    except Exception: return {}

def hashes(fen,moves):
    return hashlib.sha256(fen.encode()).hexdigest(),hashlib.sha256((fen+"|"+" ".join(moves)).encode()).hexdigest()

def piece_images():
    raw=json.loads(ASSETS.read_text(encoding="utf-8")); result={}
    for color in "wb":
        for kind in "KQRBNP":
            key=color+kind
            svg=raw.get(key)
            if svg:
                png=cairosvg.svg2png(bytestring=svg.encode(),output_width=104,output_height=104)
                import io
                from PIL import Image
                result[key]=Image.open(io.BytesIO(png)).convert("RGBA")
    return result

def font(size,bold=False):
    p="/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    return ImageFont.truetype(p,size)

def sqxy(square):
    return BOARD_X+chess.square_file(square)*CELL, BOARD_Y+(7-chess.square_rank(square))*CELL

def draw_arrow(draw,src,dst):
    x1,y1=sqxy(src); x2,y2=sqxy(dst)
    x1+=CELL//2; y1+=CELL//2; x2+=CELL//2; y2+=CELL//2
    draw.line((x1,y1,x2,y2),fill=GOLD,width=13)
    import math
    a=math.atan2(y2-y1,x2-x1); L=34
    pts=[(x2,y2),(x2-L*math.cos(a-0.55),y2-L*math.sin(a-0.55)),(x2-L*math.cos(a+0.55),y2-L*math.sin(a+0.55))]
    draw.polygon(pts,fill=GOLD)

def render_frame(board,images,heading,caption,arrow=None,move_anim=None):
    im=Image.new("RGB",(W,H),BG); d=ImageDraw.Draw(im)
    d.text((90,150),heading,font=font(44,True),fill=WHITE)
    d.text((90,222),caption,font=font(27),fill=(220,226,211))
    for rank in range(8):
        for file in range(8):
            x=BOARD_X+file*CELL; y=BOARD_Y+rank*CELL
            d.rectangle((x,y,x+CELL,y+CELL),fill=LIGHT if (rank+file)%2==0 else DARK)
    if arrow: draw_arrow(d,arrow[0],arrow[1])
    for sq,piece in board.piece_map().items():
        if move_anim and sq==move_anim["from"] and move_anim["progress"]<1: continue
        x,y=sqxy(sq); key=("w" if piece.color else "b")+piece.symbol().upper()
        im.paste(images[key],(x+8,y+8),images[key])
    if move_anim:
        p=move_anim["piece"]; key=("w" if p.color else "b")+p.symbol().upper()
        x1,y1=sqxy(move_anim["from"]); x2,y2=sqxy(move_anim["to"]); t=move_anim["progress"]
        x=int(x1+(x2-x1)*t)+8; y=int(y1+(y2-y1)*t)+8
        im.paste(images[key],(x,y),images[key])
    return im

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    mod=load_module()
    pools=mod.collect_candidates()
    own=read_json(LEDGER); old=read_json(EXISTING)
    used_ids=set(own.get("used_ids",[]))|set(old.get("used_ids",[]))
    used_pos=set(own.get("used_positions",[]))|set(old.get("used_positions",[]))
    used_sol=set(own.get("used_solutions",[]))|set(old.get("used_solutions",[]))
    candidates=[]
    for pool in pools.values():
        candidates.extend(pool)
    random.Random(datetime.now(timezone.utc).strftime("%Y-%m-%d")+"animated").shuffle(candidates)
    engine=chess.engine.SimpleEngine.popen_uci(shlex.split(ENGINE))
    accepted=None; note=""
    try:
        engine.configure({"Hash":256})
        for p in candidates:
            ph,sh=hashes(p["fen"],p["moves_uci"])
            if p["id"] in used_ids or ph in used_pos or sh in used_sol: continue
            ok,why=mod.engine_verify(p,engine)
            if ok:
                accepted=p; note=why; p["position_sig"]=ph; p["solution_sig"]=sh; break
    finally: engine.quit()
    if not accepted: raise RuntimeError("No fresh Lichess puzzle passed Stockfish verification; refusing reuse.")
    p=accepted
    board=chess.Board(p["fen"]); replay=board.copy()
    moves=[chess.Move.from_uci(x) for x in p["moves_uci"]]
    sans=[]
    for mv in moves:
        if mv not in replay.legal_moves: raise RuntimeError("Illegal solution move after verification")
        sans.append(replay.san(mv)); replay.push(mv)
    if any(t.startswith("mateIn") for t in p["themes"]) and not replay.is_checkmate():
        raise RuntimeError("Mate-tagged puzzle does not end in checkmate")
    images=piece_images()
    frame_dir=OUT/"frames"; frame_dir.mkdir(exist_ok=True)
    idx=0
    def save(im):
        nonlocal idx
        im.save(frame_dir/f"frame_{idx:06d}.png"); idx+=1
    # Challenge opening: no answer, no move arrow.
    for _ in range(FPS*2):
        save(render_frame(board,images,"CAN YOU FIND THE BEST MOVE?","Pause the Reel. Calculate before you comment."))
    # Reveal one verified move at a time with clean minimal overlays.
    current=board.copy()
    for i,mv in enumerate(moves):
        moving=current.piece_at(mv.from_square)
        if moving is None: raise RuntimeError("Source square empty during animation")
        heading=f"STEP {i+1}"
        caption=f"Look at {sans[i]}." if len(sans[i])<18 else "Follow the forcing line."
        for _ in range(FPS//2):
            save(render_frame(current,images,heading,caption,(mv.from_square,mv.to_square)))
        # interpolate piece; board destination remains pre-move until landing
        for k in range(FPS//2):
            t=(k+1)/(FPS//2)
            save(render_frame(current,images,heading,caption,move_anim={"from":mv.from_square,"to":mv.to_square,"piece":moving,"progress":t}))
        current.push(mv)
        for _ in range(FPS//3):
            save(render_frame(current,images,"CHECKMATE" if current.is_checkmate() else heading,
                              "The position is won." if current.is_checkmate() else "The move is complete."))
    for _ in range(FPS*2):
        save(render_frame(current,images,"SOLUTION REVEALED","Follow ONLINEMANIA for more chess challenges."))
    mp4=OUT/"animated-puzzle-preview.mp4"
    subprocess.run(["ffmpeg","-y","-loglevel","error","-framerate",str(FPS),"-i",str(frame_dir/"frame_%06d.png"),"-c:v","libx264","-pix_fmt","yuv420p","-r",str(FPS),"-movflags","+faststart",str(mp4)],check=True)
    # Private answer and manifest are stored outside the public preview video.
    manifest={"schema":"onlinemania.animated-puzzle.v1","source":"Official Lichess puzzle database","puzzle_id":p["id"],"original_fen":p["original_fen"],"puzzle_fen":p["fen"],"setup_move_uci":p["setup_uci"],"solution_uci":p["moves_uci"],"solution_san":sans,"themes":p["themes"],"rating":p["rating"],"engine":"Stockfish.js 19.0.1 single-threaded WASM","depth":DEPTH,"best_move":p["moves_uci"][0],"verification":note,"verified":True,"verified_at":datetime.now(timezone.utc).isoformat(),"duration_seconds":round(idx/FPS,2),"video":"animated-puzzle-preview.mp4"}
    (OUT/"private-manifest.json").write_text(json.dumps(manifest,indent=2)+"\n",encoding="utf-8")
    answer={"puzzle_id":p["id"],"fen":p["fen"],"solution_uci":p["moves_uci"],"solution_san":sans,"verification":note}
    (OUT/"PRIVATE_ANSWER.json").write_text(json.dumps(answer,indent=2)+"\n",encoding="utf-8")
    # Persist only after successful rendering and MP4 creation.
    own.setdefault("used_ids",[]).append(p["id"]); own.setdefault("used_positions",[]).append(p["position_sig"]); own.setdefault("used_solutions",[]).append(p["solution_sig"])
    own.update({"schema_version":1,"last_generated_utc":datetime.now(timezone.utc).isoformat()})
    LEDGER.parent.mkdir(parents=True,exist_ok=True); LEDGER.write_text(json.dumps(own,indent=2)+"\n",encoding="utf-8")
    import subprocess as sp
    probe=sp.check_output(["ffprobe","-v","error","-show_entries","stream=width,height,r_frame_rate","-show_entries","format=duration","-of","json",str(mp4)],text=True)
    info=json.loads(probe); v=next(s for s in info["streams"] if s.get("codec_type","video")=="video")
    if v["width"]!=1080 or v["height"]!=1920 or v["r_frame_rate"]!="30/1": raise RuntimeError("Video QA failed")
    report={"status":"PASS","width":v["width"],"height":v["height"],"fps":v["r_frame_rate"],"duration":float(info["format"]["duration"]),"stockfish_verified":True,"lichess_puzzle_id":p["id"],"no_repeat_check":"PASS"}
    (OUT/"qa-report.json").write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(report,indent=2))

if __name__=="__main__": main()
