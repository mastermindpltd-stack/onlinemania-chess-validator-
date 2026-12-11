#!/usr/bin/env python3
"""Render a non-publishing fixture preview of Famous Game move/capture animation."""
from pathlib import Path
import os, subprocess
import chess
from PIL import Image
from generate_famous_game import draw_board, W, H

OUT=Path(os.getenv("PREVIEW_DIR","dist/famous-preview"))
FPS=30
# Keep a readable per-move preview slot; production piece travel is capped at 0.50s.
DURATION_PER_MOVE=0.9
# Includes ordinary capture, en-passant capture, and a second capture sequence.
UCI=["e2e4","a7a6","e4e5","d7d5","e5d6","c7d6","g1f3","g8f6","f1b5","a6b5"]
board=chess.Board()
states=[(board.copy(),None,"Start")]
for uci in UCI:
    move=chess.Move.from_uci(uci)
    if move not in board.legal_moves:
        raise RuntimeError("Fixture contains illegal move: "+uci)
    board.push(move)
    states.append((board.copy(),move,board.san(move) if False else uci))
# Verify fixture has both standard and en-passant captures.
check=chess.Board()
captures=[]
for ply,uci in enumerate(UCI,1):
    move=chess.Move.from_uci(uci)
    if check.is_capture(move):
        captures.append((ply,check.is_en_passant(move)))
    check.push(move)
if not any(ep for _,ep in captures) or not any(not ep for _,ep in captures):
    raise RuntimeError("Fixture must include en-passant and standard captures")
OUT.mkdir(parents=True,exist_ok=True)
frames=OUT/"frames"
frames.mkdir(exist_ok=True)
move_frames=round(DURATION_PER_MOVE*FPS)
hold_frames=max(1,round(0.20*FPS))
total=hold_frames+(len(states)-1)*move_frames
for idx,(pos,last,notation) in enumerate(states):
    if idx==0:
        frame=draw_board(pos,last,0,"Preview White","Preview Black","Animation QA Fixture","2026","*",notation)
        for n in range(hold_frames): frame.save(frames/f"frame_{n:05d}.png")
        continue
    start=hold_frames+(idx-1)*move_frames
    end=start+move_frames
    previous=states[idx-1][0]
    moving_piece=previous.piece_at(last.from_square)
    moving=[(moving_piece,last.from_square,last.to_square,0.0)]
    capture_square=last.to_square
    captured=previous.piece_at(capture_square)
    if previous.is_en_passant(last):
        capture_square=chess.square(chess.square_file(last.to_square),chess.square_rank(last.from_square))
        captured=previous.piece_at(capture_square)
    animation_frames=max(1,min(round(.50*FPS),move_frames))
    fade_frames=max(1,round(.24*FPS))
    for n in range(start,end):
        raw=min(1.0,(n-start+1)/animation_frames)
        eased=raw*raw*raw*(raw*(raw*6-15)+10)
        animated=[(p,a,b,eased) for p,a,b,_ in moving]
        capture_progress=max(0.0,min(1.0,(n-(start+animation_frames)+1)/fade_frames))
        effect=(captured,capture_square,capture_progress) if captured and capture_progress>0 else None
        frame=draw_board(pos,last,idx,"Preview White","Preview Black","Animation QA Fixture","2026","*",notation,animated,effect)
        frame.save(frames/f"frame_{n:05d}.png")
video=OUT/"famous_animation_preview.mp4"
subprocess.run(["ffmpeg","-y","-loglevel","error","-framerate",str(FPS),"-i",str(frames/"frame_%05d.png"),"-vf","format=yuv420p","-c:v","libx264","-preset","ultrafast","-crf","20","-movflags","+faststart",str(video)],check=True)
print(f"PREVIEW PASS: {total} frames at {FPS}fps; captures={len(captures)}; en_passant={sum(ep for _,ep in captures)}; video={video}")
