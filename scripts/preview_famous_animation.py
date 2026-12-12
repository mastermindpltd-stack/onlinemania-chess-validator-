#!/usr/bin/env python3
"""Render a non-publishing Famous Game preview with Lichess move sounds."""
from pathlib import Path
import os, subprocess
import chess
from generate_famous_game import draw_board, CASTLING_ROOK_ARC_PIXELS
from lichess_sfx import make_audio_timeline

OUT=Path(os.getenv("PREVIEW_DIR","dist/famous-preview"))
FPS=30
DURATION_PER_MOVE=0.9
MOVE_ANIMATION_SECONDS=0.38
CAPTURE_FADE_SECONDS=0.18
UCI=["e2e4","a7a6","e4e5","d7d5","e5d6","c7d6","g1f3","g8f6","f1b5","a6b5","e1g1"]
board=chess.Board()
states=[(board.copy(),None,"Start")]
audio_events=[]
captures=[]
for ply,uci in enumerate(UCI,1):
    move=chess.Move.from_uci(uci)
    if move not in board.legal_moves:
        raise RuntimeError("Fixture contains illegal move: "+uci)
    san=board.san(move)
    previous=board.copy()
    if previous.is_capture(move):
        captures.append((ply,previous.is_en_passant(move)))
    sound_kind="castle" if previous.is_castling(move) else "capture" if previous.is_capture(move) else "move"
    board.push(move)
    states.append((board.copy(),move,san))
    travel_seconds=0.80 if previous.is_castling(move) else MOVE_ANIMATION_SECONDS
    audio_events.append((0.20+(ply-1)*DURATION_PER_MOVE+travel_seconds,sound_kind))
if not any(ep for _,ep in captures) or not any(not ep for _,ep in captures):
    raise RuntimeError("Fixture must include en-passant and standard captures")
OUT.mkdir(parents=True,exist_ok=True)
frames=OUT/"frames"
frames.mkdir(exist_ok=True)
move_frames=round(DURATION_PER_MOVE*FPS)
hold_frames=max(1,round(.20*FPS))
total=hold_frames+(len(states)-1)*move_frames
for idx,(pos,last,notation) in enumerate(states):
    if idx==0:
        frame=draw_board(pos,last,0,"Preview White","Preview Black","Animation QA Fixture","2026","*",notation)
        for n in range(hold_frames):
            frame.save(frames/f"frame_{n:05d}.png")
        continue
    start=hold_frames+(idx-1)*move_frames
    end=start+move_frames
    previous=states[idx-1][0]
    moving_piece=previous.piece_at(last.from_square)
    moving=[(moving_piece,last.from_square,last.to_square,0.0)]
    if previous.is_castling(last):
        rank=chess.square_rank(last.from_square)
        if chess.square_file(last.to_square)==6:
            rook_from=chess.square(7,rank)
            rook_to=chess.square(5,rank)
        else:
            rook_from=chess.square(0,rank)
            rook_to=chess.square(3,rank)
        rook_piece=previous.piece_at(rook_from)
        if rook_piece is None:
            raise RuntimeError("Castling fixture is missing its rook")
        arc_direction = 1 if rank == 0 else -1
        moving.append((rook_piece,rook_from,rook_to,0.0,arc_direction*CASTLING_ROOK_ARC_PIXELS))
    capture_square=last.to_square
    captured=previous.piece_at(capture_square)
    if previous.is_en_passant(last):
        capture_square=chess.square(chess.square_file(last.to_square),chess.square_rank(last.from_square))
        captured=previous.piece_at(capture_square)
    travel_seconds=0.80 if previous.is_castling(last) else MOVE_ANIMATION_SECONDS
    animation_frames=max(1,min(round(travel_seconds*FPS),move_frames))
    fade_frames=max(1,round(CAPTURE_FADE_SECONDS*FPS))
    for n in range(start,end):
        raw=min(1.0,(n-start+1)/animation_frames)
        eased=raw*raw*raw*(raw*(raw*6-15)+10)
        if previous.is_castling(last):
            # Stage the king first, then slide the rook after the king clears f-file.
            king_raw=min(1.0,raw/0.55)
            rook_raw=max(0.0,min(1.0,(raw-0.55)/0.45))
            king_eased=king_raw*king_raw*king_raw*(king_raw*(king_raw*6-15)+10)
            rook_eased=rook_raw*rook_raw*rook_raw*(rook_raw*(rook_raw*6-15)+10)
            animated=[(moving[0][0],moving[0][1],moving[0][2],king_eased),
                      (moving[1][0],moving[1][1],moving[1][2],rook_eased,moving[1][4])]
        else:
            animated=[(p,a,b,eased) for p,a,b,_ in moving]
        capture_progress=max(0.0,min(1.0,(n-(start+animation_frames)+1)/fade_frames))
        effect=(captured,capture_square,capture_progress) if captured else None
        frame=draw_board(pos,last,idx,"Preview White","Preview Black","Animation QA Fixture","2026","*",notation,animated,effect)
        frame.save(frames/f"frame_{n:05d}.png")
video=OUT/"famous_animation_preview.mp4"
audio=OUT/"famous_soundtrack.wav"
duration=total/FPS
# This fixture is an animation sequence, not a checkmate game. Do not
# inject a synthetic checkmate sound over the final castling landing; the
# separate production_audio_smoke_test validates the checkmate asset.
make_audio_timeline(audio_events,duration,audio)
subprocess.run(["ffmpeg","-y","-loglevel","error","-framerate",str(FPS),"-i",str(frames/"frame_%05d.png"),"-i",str(audio),"-vf","format=yuv420p","-c:v","libx264","-preset","ultrafast","-crf","20","-c:a","aac","-b:a","128k","-shortest","-movflags","+faststart",str(video)],check=True)
print(f"FAMOUS GAME AUDIO PREVIEW PASS: {total} frames, {FPS}fps; captures={len(captures)}; move, capture and castle sounds synchronized to displayed moves; {video}")
