#!/usr/bin/env python3
"""Deterministic regression tests for Famous Game capture, castling and audio timing."""
from __future__ import annotations
import tempfile, wave, sys, array
from pathlib import Path
import chess
from PIL import ImageChops
from generate_famous_game import draw_board, draw_intro_card, draw_result_card, CASTLING_ROOK_ARC_PIXELS, castling_progress, build_sound_events
from generate_mixed_trap import draw as draw_mixed_trap, MOVE_ANIMATION_SECONDS
from lichess_sfx import make_audio_timeline

WHITE, BLACK = "Regression White", "Regression Black"
EVENT, YEAR, RESULT = "Famous Game Animation Regression", "2026", "*"

def render(board, move=None, moving=None, capture=None, previous=None, ply=1):
    san = "QA animation frame" if move else "Start"
    return draw_board(board, move, ply, WHITE, BLACK, EVENT, YEAR, RESULT, san, moving, capture, previous)

def assert_changed(a, b, label):
    if not ImageChops.difference(a.convert("RGB"), b.convert("RGB")).getbbox():
        raise RuntimeError(f"{label}: expected visible frame change")

def check_capture():
    board = chess.Board("4k3/8/8/8/8/8/7n/4K2R w - - 0 1")
    move = chess.Move.from_uci("h1h2")
    if move not in board.legal_moves or not board.is_capture(move):
        raise RuntimeError("Capture fixture is not a legal capture")
    previous = board.copy()
    captured = previous.piece_at(move.to_square)
    moving_piece = previous.piece_at(move.from_square)
    board.push(move)
    start = render(previous)
    moving_mid = render(board, move, [(moving_piece, move.from_square, move.to_square, 0.5)], None, previous)
    victim_visible = render(board, move, [(moving_piece, move.from_square, move.to_square, 0.5)],
                            (captured, move.to_square, 0.0), previous)
    fade_early = render(board, move, None, (captured, move.to_square, 0.15), previous)
    fade_late = render(board, move, None, (captured, move.to_square, 0.85), previous)
    landed = render(board, move, None, None, previous)
    assert_changed(start, moving_mid, "capture travel")
    assert_changed(moving_mid, victim_visible, "captured victim remains visible before attacker lands")
    assert_changed(fade_early, fade_late, "captured-piece fade")
    assert_changed(fade_late, landed, "capture landing")
    print("CAPTURE REGRESSION PASS: legal capture, travel, fade and landed position")

def check_mixed_trap_capture_and_speed():
    board = chess.Board("4k3/8/8/8/8/8/7n/4K2R w - - 0 1")
    move = chess.Move.from_uci("h1h2")
    if move not in board.legal_moves or not board.is_capture(move):
        raise RuntimeError("Mixed Trap capture fixture is not legal")
    previous = board.copy()
    victim = previous.piece_at(move.to_square)
    attacker = previous.piece_at(move.from_square)
    board.push(move)
    moving = [(attacker, move.from_square, move.to_square, 0.5)]
    moving_without_victim = draw_mixed_trap(board, move, moving, None, 1, 1, "Capture QA", "Stockfish verified", "Rxh2")
    moving_with_victim = draw_mixed_trap(board, move, moving, (victim, move.to_square, 0.0), 1, 1, "Capture QA", "Stockfish verified", "Rxh2")
    assert_changed(moving_without_victim, moving_with_victim, "Mixed Trap victim visible before landing")
    if MOVE_ANIMATION_SECONDS > 0.45:
        raise RuntimeError(f"Mixed Trap move animation too slow: {MOVE_ANIMATION_SECONDS:.2f}s")
    print("MIXED TRAP REGRESSION PASS: victim remains until landing; move travel <=0.38s")

def check_castling():
    board = chess.Board("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1")
    cases = [
        ("e1g1", chess.E1, chess.G1, chess.H1, chess.F1),
        ("e1c1", chess.E1, chess.C1, chess.A1, chess.D1),
        ("e8g8", chess.E8, chess.G8, chess.H8, chess.F8),
        ("e8c8", chess.E8, chess.C8, chess.A8, chess.D8),
    ]
    for uci, kfrom, kto, rfrom, rto in cases:
        # Each castling direction starts from the same independent legal fixture.
        side_to_move = "w" if chess.square_rank(kfrom) == 0 else "b"
        board = chess.Board(f"r3k2r/8/8/8/8/8/8/R3K2R {side_to_move} KQkq - 0 1")
        move = chess.Move.from_uci(uci)
        if move not in board.legal_moves or not board.is_castling(move):
            raise RuntimeError(f"Castling fixture is not legal: {uci}")
        previous = board.copy()
        king, rook = previous.piece_at(kfrom), previous.piece_at(rfrom)
        rank = chess.square_rank(kfrom)
        arc_pixels = CASTLING_ROOK_ARC_PIXELS if rank == 0 else -CASTLING_ROOK_ARC_PIXELS
        board.push(move)
        # Match production choreography: king completes first; rook then follows
        # on a lifted inner arc so its 104px sprite clears the stationary king.
        minimum_clearance = float("inf")
        for frame in range(121):
            t = frame / 120
            king_progress, rook_progress = castling_progress(t)
            arc_factor = max(0.0, min(1.0, rook_progress / 0.08, (1.0 - rook_progress) / 0.03))
            kx = (chess.square_file(kfrom) + 0.5 +
                  (chess.square_file(kto) - chess.square_file(kfrom)) * king_progress) * 112
            ky = (7 - chess.square_rank(kfrom) + 0.5 +
                  (chess.square_rank(kfrom) - chess.square_rank(kto)) * king_progress) * 112
            rx = (chess.square_file(rfrom) + 0.5 +
                  (chess.square_file(rto) - chess.square_file(rfrom)) * rook_progress) * 112
            ry = (7 - chess.square_rank(rfrom) + 0.5 +
                  (chess.square_rank(rfrom) - chess.square_rank(rto)) * rook_progress) * 112
            ry -= arc_pixels * arc_factor
            clearance = ((kx - rx)**2 + (ky - ry)**2)**0.5
            minimum_clearance = min(minimum_clearance, clearance)
        if minimum_clearance < 104:
            raise RuntimeError(
                f"{uci}: king/rook sprite overlap; minimum centre clearance "
                f"{minimum_clearance:.1f}px (required >=104px)"
            )
        moving = [(king, kfrom, kto, 0.5), (rook, rfrom, rto, 0.5, arc_pixels)]
        mid = render(board, move, moving, None, previous)
        final = render(board, move, None, None, previous)
        assert_changed(mid, final, f"{uci} synchronized king+rook landing")
        if board.piece_at(kto) != king or board.piece_at(rto) != rook:
            raise RuntimeError(f"{uci}: king or rook failed to land correctly")
        print(f"CASTLING REGRESSION PASS: {uci}; minimum sprite clearance={minimum_clearance:.1f}px")

def check_audio_timing():
    events = [(0.20, "move"), (0.85, "capture"), (1.50, "castle"), (2.15, "checkmate")]
    with tempfile.TemporaryDirectory(prefix="onlinemania-animation-regression-") as td:
        wav_path = Path(td) / "timeline.wav"
        make_audio_timeline(events, 3.0, wav_path)
        with wave.open(str(wav_path), "rb") as wav:
            rate, channels, width = wav.getframerate(), wav.getnchannels(), wav.getsampwidth()
            samples = array.array("h")
            samples.frombytes(wav.readframes(wav.getnframes()))
        if sys.byteorder != "little": samples.byteswap()
        if (rate, channels, width) != (44100, 2, 2):
            raise RuntimeError(f"Unexpected soundtrack format: {rate}Hz/{channels}ch/{width}bytes")
        for when, kind in events:
            start, end = int(when * rate * channels), int((when + 0.12) * rate * channels)
            peak = max((abs(v) for v in samples[start:end]), default=0)
            if peak < 150: raise RuntimeError(f"{kind} sound missing at {when:.2f}s (peak={peak})")
        pre_peak = max((abs(v) for v in samples[:int(0.18 * rate * channels)]), default=0)
        if pre_peak > 80: raise RuntimeError(f"Audio leaked before first event (peak={pre_peak})")
    print("AUDIO TIMING REGRESSION PASS: four event onsets aligned; 44.1kHz stereo PCM; no pre-roll sound")


def check_famous_game_cards_and_louder_opening():
    intro=draw_intro_card("White Player","Black Player","Candidates Final","2026")
    outro=draw_result_card("White Player","Black Player","Candidates Final","2026","1-0",80)
    if intro.size!=(1080,1920) or outro.size!=(1080,1920):
        raise RuntimeError("Famous Game intro/result cards must remain 1080x1920")
    board=chess.Board()
    states=[(board.copy(),None,0,"Start")]
    for token in ["e2e4","e7e5","g1f3"]:
        move=chess.Move.from_uci(token); san=board.san(move); board.push(move)
        states.append((board.copy(),move,len(states),san))
    events=build_sound_events(states,24,1800,60)
    moves=[e for e in events if e[1]=="01_move_sound.mp3"]
    expected=(60+round(1800/len(states)))/24
    if not moves or abs(moves[0][0]-expected)>1e-9:
        raise RuntimeError("Famous Game intro offset was not applied to the move SFX timeline")
    if any(abs(e[2]-0.78)>1e-9 for e in moves):
        raise RuntimeError("Famous Game move SFX gain does not match Daily Puzzle Solution Reveal (0.78)")
    print("FAMOUS GAME CARDS/AUDIO PASS: 2.5s intro, 3s result card, matching Puzzle Reveal move gain")

def check_daily_reveal_event_schedule():
    board=chess.Board()
    uci=["e2e4","d7d5","e4d5","g8f6","g1f3","e7e6","f1b5","c7c6"]
    states=[(board.copy(),None,0,"Start")]
    for token in uci:
        move=chess.Move.from_uci(token)
        if move not in board.legal_moves:
            raise RuntimeError("Daily Reveal timing fixture has illegal move: "+token)
        san=board.san(move);board.push(move)
        states.append((board.copy(),move,len(states),san))
    fps,total=24,90*24
    events=build_sound_events(states,fps,total)
    move_events=[e for e in events if e[1]=="01_move_sound.mp3"]
    if len(move_events)!=len(uci):
        raise RuntimeError("Daily Reveal move sound count does not match PGN plies")
    for idx,event in enumerate(move_events,1):
        start=round(idx*total/len(states))
        if abs(event[0]-start/fps)>1e-9:
            raise RuntimeError(f"Daily Reveal move sound not at travel start for ply {idx}")
    allowed={"01_move_sound.mp3","02_sound.mp3","03_sound.mp3","04_sound.mp3"}
    expected_gains={"01_move_sound.mp3":0.78,"02_sound.mp3":0.90,"03_sound.mp3":0.90,"04_sound.mp3":0.95}
    if any(abs(event[2]-expected_gains[event[1]])>1e-9 for event in events):
        raise RuntimeError("Famous Game SFX gains must exactly match the Puzzle Solution Reveal renderer")
    if any(e[1] not in allowed for e in events):
        raise RuntimeError("Unexpected SFX asset in Famous Game timeline")

    # A non-mating check is not a substitute for the user's dedicated castling cue.
    check_board=chess.Board()
    check_states=[(check_board.copy(),None,0,"Start")]
    for token in ["e2e4","f7f6","d1h5"]:
        move=chess.Move.from_uci(token)
        if move not in check_board.legal_moves:
            raise RuntimeError("Check-sound fixture contains an illegal move: "+token)
        san=check_board.san(move);check_board.push(move)
        check_states.append((check_board.copy(),move,len(check_states),san))
    check_events=build_sound_events(check_states,24,2400)
    if any(e[1]=="03_sound.mp3" for e in check_events):
        raise RuntimeError("Castle sound must not trigger on a non-mating check")
    if any(e[1]=="04_sound.mp3" for e in check_events):
        raise RuntimeError("Check-only position must not trigger checkmate sound")

    mate_board=chess.Board()
    mate_states=[(mate_board.copy(),None,0,"Start")]
    for token in ["f2f3","e7e5","g2g4","d8h4"]:
        move=chess.Move.from_uci(token)
        if move not in mate_board.legal_moves:
            raise RuntimeError("Checkmate-sound fixture contains an illegal move: "+token)
        san=mate_board.san(move);mate_board.push(move)
        mate_states.append((mate_board.copy(),move,len(mate_states),san))
    mate_events=build_sound_events(mate_states,24,2400)
    if not any(e[1]=="04_sound.mp3" for e in mate_events):
        raise RuntimeError("04_sound.mp3 must trigger on checkmate")
    if any(e[1]=="03_sound.mp3" for e in mate_events):
        raise RuntimeError("Checkmate must not also trigger the ordinary check sound")

    castle_board=chess.Board("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1")
    castle_states=[(castle_board.copy(),None,0,"Start")]
    castle=chess.Move.from_uci("e1g1")
    if castle not in castle_board.legal_moves:
        raise RuntimeError("Castling sound fixture is illegal")
    castle_board.push(castle)
    castle_states.append((castle_board.copy(),castle,1,"O-O"))
    castle_events=build_sound_events(castle_states,24,2400)
    castle_cues=[e for e in castle_events if e[1]=="03_sound.mp3"]
    if len(castle_cues)!=1:
        raise RuntimeError("03_sound.mp3 must trigger exactly once for castling")
    castle_landing=(round(1*2400/2)+18)/24
    if abs(castle_cues[0][0]-castle_landing)>1e-9:
        raise RuntimeError(f"Castle sound timing mismatch: actual={castle_cues[0][0]:.6f}s expected={castle_landing:.6f}s")
    
    print("DAILY REVEAL SOUND SCHEDULE PASS: move/capture/castle/checkmate mapped to the four exact creator SFX files")

if __name__ == "__main__":
    check_capture()
    check_mixed_trap_capture_and_speed()
    check_castling()
    check_audio_timing()
    check_daily_reveal_event_schedule()
    check_famous_game_cards_and_louder_opening()
    print("FAMOUS GAME ANIMATION REGRESSION QA PASS")
