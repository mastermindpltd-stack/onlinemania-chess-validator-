#!/usr/bin/env python3
"""Four isolated legal castling directions, rendered with production choreography."""
from pathlib import Path
import os, subprocess, wave, array
import chess
from generate_famous_game import draw_board, CASTLING_ROOK_ARC_PIXELS
from lichess_sfx import make_audio_timeline
OUT=Path(os.getenv("CASTLING_PREVIEW_DIR","dist/castling-preview")); FPS=30; SEG=1.25
CASES=[("White kingside","w","e1g1"),("White queenside","w","e1c1"),("Black kingside","b","e8g8"),("Black queenside","b","e8c8")]
OUT.mkdir(parents=True,exist_ok=True); frames=OUT/"frames"; frames.mkdir(exist_ok=True); events=[]
for i,(label,turn,uci) in enumerate(CASES):
    board=chess.Board(f"r3k2r/8/8/8/8/8/8/R3K2R {turn} KQkq - 0 1"); move=chess.Move.from_uci(uci)
    if move not in board.legal_moves or not board.is_castling(move): raise RuntimeError(f"Illegal fixture {label}")
    prev=board.copy(); king=prev.piece_at(move.from_square); rank=chess.square_rank(move.from_square)
    ks=chess.square_file(move.to_square)>chess.square_file(move.from_square)
    rf=chess.square(7 if ks else 0,rank); rt=chess.square(chess.square_file(move.to_square)-1 if ks else chess.square_file(move.to_square)+1,rank); rook=prev.piece_at(rf)
    if king is None or rook is None: raise RuntimeError("Missing castle piece")
    board.push(move); start=i*round(SEG*FPS); count=round(SEG*FPS); hold=5; anim=24
    for n in range(count):
        if n<hold: frame=draw_board(prev,None,0,"Castling QA","Legal Fixture",label,"2026","*","Ready")
        elif n<hold+anim:
            t=min(1,(n-hold+1)/anim); kr=min(1,t/.55); rr=max(0,min(1,(t-.55)/.45))
            ke=kr**3*(kr*(kr*6-15)+10); re=rr**3*(rr*(rr*6-15)+10)
            arc=(1 if rank==0 else -1)*CASTLING_ROOK_ARC_PIXELS
            moving=[(king,move.from_square,move.to_square,ke),(rook,rf,rt,re,arc)]
            frame=draw_board(board,move,i+1,"Castling QA","Legal Fixture",label,"2026","*",uci,moving,None,prev)
        else: frame=draw_board(board,move,i+1,"Castling QA","Legal Fixture",label,"2026","*",uci,None,None,prev)
        frame.save(frames/f"frame_{start+n:05d}.png")
    events.append(((start+hold+anim)/FPS,"castle"))
total=round(SEG*FPS)*len(CASES); duration=total/FPS; audio=OUT/"castling_audio.wav"; make_audio_timeline(events,duration,audio)
with wave.open(str(audio),"rb") as w:
    rate=w.getframerate(); channels=w.getnchannels(); samples=array.array("h"); samples.frombytes(w.readframes(w.getnframes()))
if rate != 44100 or channels != 2:
    raise RuntimeError(f"Unexpected shared soundtrack format: {rate}Hz/{channels}ch")
for when,_ in events:
    start=int(when*rate*channels); end=int((when+.12)*rate*channels)
    if max(abs(v) for v in samples[start:end])<150:
        raise RuntimeError(f"Missing castle sound at {when:.3f}s")
video=OUT/"four_castling_directions.mp4"
subprocess.run(["ffmpeg","-y","-loglevel","error","-framerate",str(FPS),"-i",str(frames/"frame_%05d.png"),"-i",str(audio),"-vf","format=yuv420p","-c:v","libx264","-preset","ultrafast","-crf","20","-c:a","aac","-b:a","128k","-shortest","-movflags","+faststart",str(video)],check=True)
print(f"FOUR CASTLING DIRECTIONS PASS: 4 legal cases, 4 landing sounds; {video}")
