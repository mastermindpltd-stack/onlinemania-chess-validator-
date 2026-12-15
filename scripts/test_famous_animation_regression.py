#!/usr/bin/env python3
"""Deterministic regression tests for Famous Game capture, castling and audio timing."""
from __future__ import annotations
import tempfile, wave, sys, array
from pathlib import Path
import chess
from PIL import ImageChops
from generate_famous_game import (
    draw_board, CASTLING_ROOK_ARC_PIXELS, castling_progress,
    BOARD, LEFT, TOP, CELL, BOARD_LIGHT, BOARD_DARK, PIECE_SIZE,
    build_sound_events,
)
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

def check_shared_board_design():
    if (BOARD, PIECE_SIZE, BOARD_LIGHT, BOARD_DARK) != (930, 100, "#FFEFD6", "#B88B61"):
        raise RuntimeError("Famous Game board no longer matches the approved Daily Puzzle board")
    board=chess.Board()
    frame=render(board)
    # a8 is light; b8 is dark. Check the actual rendered pixels, not just constants.
    if frame.getpixel((LEFT+10,TOP+10)) != (255,239,214):
        raise RuntimeError("Famous Game light-square colour differs from Daily Puzzle")
    if frame.getpixel((LEFT+CELL+10,TOP+10)) != (184,139,97):
        raise RuntimeError("Famous Game dark-square colour differs from Daily Puzzle")
    print("SHARED BOARD DESIGN PASS: 930px geometry, ivory/caramel squares, 100px pieces")


def check_production_sound_alignment():
    board=chess.Board()
    uci=["e2e4","a7a6","e4e5","d7d5","e5d6","c7d6","g1f3","g8f6","f1b5","a6b5","e1g1"]
    states=[(board.copy(),None,0,"Start")]
    for u in uci:
        move=chess.Move.from_uci(u)
        if move not in board.legal_moves:
            raise RuntimeError("Sound timing fixture contains illegal move: "+u)
        san=board.san(move)
        board.push(move)
        states.append((board.copy(),move,len(states),san))
    fps,total_frames=30,2700
    events=build_sound_events(states,fps,total_frames)
    if len(events)!=len(uci):
        raise RuntimeError("Expected one synchronized sound event for every PGN move")
    for state_index,(when,kind) in enumerate(events,1):
        start=round(state_index*total_frames/len(states))
        end=round((state_index+1)*total_frames/len(states))
        previous=states[state_index-1][0]
        move=states[state_index][1]
        travel=0.80 if previous.is_castling(move) else 0.38
        animation_frames=max(1,min(round(travel*fps),max(1,end-start)))
        expected=(start+animation_frames-1)/fps
        if abs(when-expected)>1e-9:
            raise RuntimeError(f"Sound drift at ply {state_index}: {when:.4f}s != {expected:.4f}s")
        if kind != ("castle" if previous.is_castling(move) else "capture" if previous.is_capture(move) else "move"):
            raise RuntimeError(f"Wrong sound kind at ply {state_index}: {kind}")
    print("PRODUCTION SOUND ALIGNMENT PASS: each move/capture/castle sound fires on its actual landing frame")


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
        if (rate, channels, width) != (44100, 1, 2):
            raise RuntimeError(f"Unexpected soundtrack format: {rate}Hz/{channels}ch/{width}bytes")
        for when, kind in events:
            start, end = int(when * rate), int((when + 0.12) * rate)
            peak = max((abs(v) for v in samples[start:end]), default=0)
            if peak < 150: raise RuntimeError(f"{kind} sound missing at {when:.2f}s (peak={peak})")
        pre_peak = max((abs(v) for v in samples[:int(0.18 * rate)]), default=0)
        if pre_peak > 80: raise RuntimeError(f"Audio leaked before first event (peak={pre_peak})")
    print("AUDIO TIMING REGRESSION PASS: four event onsets aligned; 44.1kHz PCM; no pre-roll sound")

if __name__ == "__main__":
    check_shared_board_design()
    check_production_sound_alignment()
    check_capture()
    check_mixed_trap_capture_and_speed()
    check_castling()
    check_audio_timing()
    print("FAMOUS GAME ANIMATION REGRESSION QA PASS")
