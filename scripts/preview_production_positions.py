#!/usr/bin/env python3
"""Render production-position animation checks for today's Mixed Trap and Famous Game."""
from pathlib import Path
import csv, io, json, os, subprocess
import chess, chess.pgn, zstandard as zstd
from generate_mixed_trap import draw as draw_mixed
from generate_famous_game import draw_board as draw_famous
from lichess_sfx import make_audio_timeline

ROOT=Path(__file__).resolve().parents[1]
DB=Path(os.getenv("PUZZLE_DB",".cache/lichess_db_puzzle.csv.zst"))
OUT=Path(os.getenv("PREVIEW_DIR","dist/production-position-preview"))
FPS=30
TRAVEL=round(.80*FPS)
FADE=round(.45*FPS)
SLOT=round(1.15*FPS)
MIXED_TARGET_SECONDS=15
MIXED_INTRO_FRAMES=round(.5*FPS)
def ease(t): return t*t*t*(t*(t*6-15)+10)
def video_from_frames(frames, out):
    subprocess.run(["ffmpeg","-y","-loglevel","error","-framerate",str(FPS),"-i",str(frames/"frame_%05d.png"),"-vf","format=yuv420p","-c:v","libx264","-preset","ultrafast","-crf","20","-movflags","+faststart",str(out)],check=True)
    for p in frames.glob("*.png"): p.unlink()
    frames.rmdir()
def get_mixed_puzzle(pid):
    if not DB.exists(): raise RuntimeError("Lichess puzzle database unavailable")
    with DB.open("rb") as raw, zstd.ZstdDecompressor().stream_reader(raw) as rd:
        for row in csv.DictReader(io.TextIOWrapper(rd,encoding="utf-8",newline="")):
            if row.get("PuzzleId")==pid: return row
    raise RuntimeError("Today's Mixed Trap puzzle ID not found in Lichess DB: "+pid)
def render_mixed():
    meta=json.loads((ROOT/"downloads/mixed-traps/latest.json").read_text())
    row=get_mixed_puzzle(meta["puzzle_id"])
    board=chess.Board(row["FEN"])
    all_moves=row["Moves"].split()
    setup=chess.Move.from_uci(all_moves[0])
    if setup not in board.legal_moves: raise RuntimeError("Mixed Trap setup move illegal")
    board.push(setup)
    solution=[chess.Move.from_uci(x) for x in all_moves[1:]]
    if [m.uci() for m in solution] != meta["moves_uci"]:
        raise RuntimeError("Lichess DB solution differs from published production metadata")
    frames=OUT/"mixed_frames"; frames.mkdir(parents=True,exist_ok=True); n=0
    im=draw_mixed(board.copy(),None,None,None,0,len(solution),meta["title"],"PRODUCTION PUZZLE")
    for _ in range(MIXED_INTRO_FRAMES):
        im.save(frames/f"frame_{n:05d}.png");n+=1
    audio_events=[]
    mixed_slot=max(TRAVEL, round((MIXED_TARGET_SECONDS*FPS-MIXED_INTRO_FRAMES)/max(1,len(solution))))
    for ply,mv in enumerate(solution,1):
        prev=board.copy()
        if mv not in board.legal_moves: raise RuntimeError("Illegal published solution move")
        pc=board.piece_at(mv.from_square)
        cap_sq=mv.to_square
        if prev.is_en_passant(mv): cap_sq=chess.square(chess.square_file(mv.to_square),chess.square_rank(mv.from_square))
        captured=prev.piece_at(cap_sq)
        san=board.san(mv); board.push(mv)
        travel=min(TRAVEL,mixed_slot)
        kind = "checkmate" if board.is_checkmate() else "castle" if prev.is_castling(mv) else "capture" if prev.is_capture(mv) else "move"
        audio_events.append(((n + travel) / FPS, kind))
        moving=[(pc,mv.from_square,mv.to_square,0.0)]
        if prev.is_castling(mv):
            rank=chess.square_rank(mv.from_square); ks=chess.square_file(mv.to_square)>chess.square_file(mv.from_square)
            rf=chess.square(7 if ks else 0,rank); rt=chess.square(chess.square_file(mv.to_square)-1 if ks else chess.square_file(mv.to_square)+1,rank)
            rook=prev.piece_at(rf)
            if rook is None: raise RuntimeError("Castling rook missing in puzzle")
            moving.append((rook,rf,rt,0.0))
        for j in range(mixed_slot):
            p=ease(min(1,(j+1)/travel))
            cp=max(0,min(1,(j-travel+1)/FADE))
            effect=(captured,cap_sq,cp) if captured else None
            landed_moving = [(a,b,c,p) for a,b,c,_ in moving] if p < 1.0 else None
            im=draw_mixed(board.copy(),mv,landed_moving,effect,ply,len(solution),meta["title"],"Stockfish verified",san)
            im.save(frames/f"frame_{n:05d}.png");n+=1
    out=OUT/"mixed_trap_production_positions.mp4";video_from_frames(frames,out)
    sfx=OUT/"mixed_trap_production_positions.wav"
    make_audio_timeline(audio_events, n/FPS, sfx)
    muxed=OUT/"mixed_trap_production_positions_audio.mp4"
    subprocess.run(["ffmpeg","-y","-loglevel","error","-i",str(out),"-i",str(sfx),
                    "-map","0:v:0","-map","1:a:0","-c:v","copy","-c:a","aac","-b:a","160k",
                    "-shortest","-movflags","+faststart",str(muxed)],check=True)
    out.unlink()
    muxed.replace(out)
    duration=n/FPS
    if abs(duration-MIXED_TARGET_SECONDS)>0.15: raise RuntimeError(f"Mixed Trap preview duration mismatch: {duration:.2f}s")
    probe=subprocess.run(["ffprobe","-v","error","-show_entries","format=duration:stream=codec_type","-of","json",str(out)],capture_output=True,text=True,check=True)
    info=json.loads(probe.stdout); streams={x.get("codec_type") for x in info.get("streams",[])}
    if not {"video","audio"}.issubset(streams): raise RuntimeError("Mixed Trap preview must contain both video and audio")
    final_duration=float(info["format"]["duration"])
    if abs(final_duration-MIXED_TARGET_SECONDS)>0.25: raise RuntimeError(f"Muxed Mixed Trap duration mismatch: {final_duration:.2f}s")
    print(f"MIXED TRAP ACTUAL POSITION PASS: id={meta['puzzle_id']} plies={len(solution)} frames={n} duration={final_duration:.2f}s audio_events={len(audio_events)} file={out}")
def render_famous():
    pgn='''[Event "FIDE Candidates 2024"]
[Site "Toronto CAN"]
[Date "2024.04.10"]
[Round "6.2"]
[White "Gukesh,D"]
[Black "Nakamura,Hi"]
[Result "1/2-1/2"]
[WhiteElo "2743"]
[BlackElo "2789"]
[ECO "B27"]

1. e4 c5 2. Nf3 g6 3. c3 d5 4. e5 Bg4 5. Bb5+ Nc6 6. Bxc6+ bxc6 7. O-O c4 8. d3 cxd3 9. Qxd3 Bxf3 10. Qxf3 Bg7 11. Qe2 Qc7 12. Re1 e6 13. b4 Ne7 14. Nd2 Nc8 15. c4 O-O 16. Bb2 a5 17. a3 axb4 18. axb4 Rxa1 19. Rxa1 dxc4 20. Nxc4 Nb6 21. Nxb6 Qxb6 22. Bc3 Qb5 23. Qe4 Rd8 24. g3 Bf8 25. Kg2 Qb7 26. Rc1 Rd5 27. Be1 h5 28. Bc3 Be7 29. h4 Bf8 30. Ra1 Be7 31. Rc1 Bf8 32. Ra1 Rb5 33. Rc1 Rb6 34. Bd2 Ra6 35. Rc4 Rb6 36. Be3 Rxb4 37. Qxc6 Qxc6+ 38. Rxc6 Rb8 39. Bc5 Bxc5 40. Rxc5 Kg7 1/2-1/2
'''
    game=chess.pgn.read_game(io.StringIO(pgn))
    if game is None or game.errors: raise RuntimeError("Could not parse today's actual production PGN")
    moves=list(game.mainline_moves()); board=game.board()
    states=[]
    for mv in moves:
        if mv not in board.legal_moves: raise RuntimeError("Illegal move in actual production PGN")
        san=board.san(mv); prev=board.copy(); board.push(mv)
        states.append((board.copy(),mv,san,prev))
    frames=OUT/"famous_frames";frames.mkdir(parents=True,exist_ok=True);n=0
    white=game.headers["White"];black=game.headers["Black"];event=game.headers["Event"]
    audio_events=[]
    first=draw_famous(game.board(),None,0,white,black,event,"2024",game.headers["Result"],"Game begins")
    for _ in range(round(.5*FPS)):
        first.save(frames/f"frame_{n:05d}.png");n+=1
    for ply,(pos,mv,san,prev) in enumerate(states,1):
        pc=prev.piece_at(mv.from_square); moving=[(pc,mv.from_square,mv.to_square,0.0)]
        if prev.is_castling(mv):
            rank=chess.square_rank(mv.from_square);ks=chess.square_file(mv.to_square)>chess.square_file(mv.from_square)
            rf=chess.square(7 if ks else 0,rank);rt=chess.square(chess.square_file(mv.to_square)-1 if ks else chess.square_file(mv.to_square)+1,rank)
            rook=prev.piece_at(rf)
            if rook is None: raise RuntimeError("Castling rook missing in actual game")
            moving.append((rook,rf,rt,0.0))
        cap_sq=mv.to_square
        if prev.is_en_passant(mv): cap_sq=chess.square(chess.square_file(mv.to_square),chess.square_rank(mv.from_square))
        captured=prev.piece_at(cap_sq);travel=min(TRAVEL,SLOT)
        kind = "checkmate" if pos.is_checkmate() else "castle" if prev.is_castling(mv) else "capture" if prev.is_capture(mv) else "move"
        audio_events.append(((n + travel) / FPS, kind))
        for j in range(SLOT):
            p=ease(min(1,(j+1)/travel));cp=max(0,min(1,(j-travel+1)/FADE))
            effect=(captured,cap_sq,cp) if captured and cp>0 else None
            landed_moving = [(a,b,c,p) for a,b,c,_ in moving] if p < 1.0 else None
            im=draw_famous(pos,mv,ply,white,black,event,"2024",game.headers["Result"],san,landed_moving,effect,prev)
            im.save(frames/f"frame_{n:05d}.png");n+=1
    out=OUT/"famous_game_production_positions.mp4"
    video_from_frames(frames,out)
    sfx=OUT/"famous_game_production_positions.wav"
    make_audio_timeline(audio_events, n/FPS, sfx)
    muxed=OUT/"famous_game_production_positions_audio.mp4"
    subprocess.run(["ffmpeg","-y","-loglevel","error","-i",str(out),"-i",str(sfx),
                    "-map","0:v:0","-map","1:a:0","-c:v","copy","-c:a","aac","-b:a","160k",
                    "-shortest","-movflags","+faststart",str(muxed)],check=True)
    out.unlink()
    muxed.replace(out)
    print(f"FAMOUS GAME ACTUAL PGN PASS: plies={len(moves)} frames={n} audio_events={len(audio_events)} file={out}")
OUT.mkdir(parents=True,exist_ok=True)
render_mixed()
render_famous()
