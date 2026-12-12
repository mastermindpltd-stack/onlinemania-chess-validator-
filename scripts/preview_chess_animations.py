#!/usr/bin/env python3
"""Render production-style chess movement previews with the four Lichess sounds."""
from pathlib import Path
import os, subprocess
import chess
from generate_mixed_trap import draw as draw_mixed
from generate_famous_game import draw_board as draw_famous
from lichess_sfx import make_audio_timeline

OUT=Path(os.getenv("PREVIEW_DIR","dist/chess-animation-preview"))
FPS=30
TRAVEL=round(.80*FPS)
FADE=round(.24*FPS)
HOLD=round(.25*FPS)
UCI=["e2e4","a7a6","e4e5","d7d5","e5d6","c7d6","g1f3","g8f6","f1b5","a6b5","e1g1"]

def easing(t):
    return t*t*t*(t*(t*6-15)+10)

def checkmate_fixture():
    board=chess.Board()
    for u in ["f2f3","e7e5","g2g4","d8h4"]:
        move=chess.Move.from_uci(u)
        if move not in board.legal_moves:
            raise RuntimeError("Illegal checkmate sound fixture")
        board.push(move)
    if not board.is_checkmate():
        raise RuntimeError("Checkmate sound fixture failed")

def render_one(kind, draw):
    board=chess.Board()
    states=[(board.copy(),None,"Start",None)]
    for u in UCI:
        mv=chess.Move.from_uci(u)
        if mv not in board.legal_moves:
            raise RuntimeError("Illegal QA fixture move: "+u)
        san=board.san(mv)
        previous=board.copy()
        board.push(mv)
        states.append((board.copy(),mv,san,previous))
    flags=[(prev.is_en_passant(mv),prev.is_capture(mv),prev.is_castling(mv)) for _,mv,_,prev in states[1:]]
    assert any(x[0] for x in flags) and any(x[1] and not x[0] for x in flags) and any(x[2] for x in flags)
    frames=OUT/(kind+"_frames")
    frames.mkdir(parents=True,exist_ok=True)
    cursor=0
    audio_events=[]
    first=states[0][0]
    if kind=="mixed":
        im=draw(first,None,None,None,0,len(UCI),"ANIMATION QA","Stockfish preview")
    else:
        im=draw(first,None,0,"Preview White","Preview Black","Animation QA Fixture","2026","*","Start")
    for _ in range(HOLD):
        im.save(frames/f"frame_{cursor:05d}.png"); cursor+=1
    for idx,(pos,mv,san,prev) in enumerate(states[1:],1):
        start=cursor
        sound_kind="castle" if prev.is_castling(mv) else "capture" if prev.is_capture(mv) else "move"
        audio_events.append(((start+min(TRAVEL,round(1.15*FPS)))/FPS,sound_kind))
        mover=prev.piece_at(mv.from_square)
        if mover is None:
            raise RuntimeError("Missing moving piece")
        moving=[(mover,mv.from_square,mv.to_square,0.0)]
        if prev.is_castling(mv):
            rank=chess.square_rank(mv.from_square)
            king_side=chess.square_file(mv.to_square)>chess.square_file(mv.from_square)
            rf=chess.square(7 if king_side else 0,rank)
            rt=chess.square(chess.square_file(mv.to_square)-1 if king_side else chess.square_file(mv.to_square)+1,rank)
            rook=prev.piece_at(rf)
            if rook is None:
                raise RuntimeError("Castling rook missing")
            moving.append((rook,rf,rt,0.0))
        cap_sq=mv.to_square
        captured=prev.piece_at(cap_sq)
        if prev.is_en_passant(mv):
            cap_sq=chess.square(chess.square_file(mv.to_square),chess.square_rank(mv.from_square))
            captured=prev.piece_at(cap_sq)
        slot=round(1.15*FPS)
        travel=min(TRAVEL,slot)
        for j in range(slot):
            eased=easing(min(1.0,(j+1)/travel))
            animated=[(p,a,b,eased) for p,a,b,_ in moving]
            cp=max(0.0,min(1.0,(j-travel+1)/FADE))
            effect=(captured,cap_sq,cp) if captured is not None and cp>0 else None
            if kind=="mixed":
                im=draw(pos,mv,animated,effect,idx,len(UCI),"ANIMATION QA",san)
            else:
                im=draw(pos,mv,idx,"Preview White","Preview Black","Animation QA Fixture","2026","*",san,animated,effect)
            im.save(frames/f"frame_{cursor:05d}.png"); cursor+=1
    checkmate_fixture()
    duration=cursor/FPS
    audio_events.append((max(0.0,duration-0.45),"checkmate"))
    audio=OUT/(kind+"_soundtrack.wav")
    make_audio_timeline(audio_events,duration,audio)
    video=OUT/(kind+"_movement_preview.mp4")
    subprocess.run(["ffmpeg","-y","-loglevel","error","-framerate",str(FPS),"-i",str(frames/"frame_%05d.png"),"-i",str(audio),"-vf","format=yuv420p","-c:v","libx264","-preset","ultrafast","-crf","20","-c:a","aac","-b:a","128k","-shortest","-movflags","+faststart",str(video)],check=True)
    for p in frames.glob("*.png"):
        p.unlink()
    frames.rmdir()
    print(f"{kind.upper()} AUDIO PREVIEW PASS: {cursor} frames, {FPS}fps; move/capture/castle/checkmate sounds; {video}")

OUT.mkdir(parents=True,exist_ok=True)
render_one("mixed",draw_mixed)
render_one("famous",draw_famous)
