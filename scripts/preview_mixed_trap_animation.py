#!/usr/bin/env python3
"""Render a deterministic Mixed Trap capture-animation QA preview (not for publishing)."""
from pathlib import Path
import os, subprocess
import chess
from generate_mixed_trap import (
    draw, MOVE_ANIMATION_SECONDS, CAPTURE_FADE_SECONDS, FPS,
)
from lichess_sfx import make_audio_timeline

OUT = Path(os.getenv("MIXED_PREVIEW_DIR", "dist/mixed-trap-preview"))
CASES = [
    ("Standard capture", chess.Board("4k3/8/8/8/8/8/7n/4K2R w - - 0 1"), "h1h2"),
    ("En passant", chess.Board(), None),
]
# Build a legal en-passant position with the same verified sequence used in the
# Famous Game preview: 1.e4 a6 2.e5 d5 3.exd6 e.p.
ep_board = CASES[1][1]
for uci in ("e2e4", "a7a6", "e4e5", "d7d5"):
    move = chess.Move.from_uci(uci)
    if move not in ep_board.legal_moves:
        raise RuntimeError("Illegal en-passant preview setup: " + uci)
    ep_board.push(move)
CASES[1] = ("En passant", ep_board, "e5d6")

def main():
    OUT.mkdir(parents=True, exist_ok=True)
    frames = OUT / "frames"
    frames.mkdir(exist_ok=True)
    fps = FPS
    segment_seconds = 1.25
    segment_frames = round(segment_seconds * fps)
    hold_frames = round(0.20 * fps)
    total_frames = hold_frames + len(CASES) * segment_frames
    audio_events = []
    for case_index, (label, before, uci) in enumerate(CASES):
        move = chess.Move.from_uci(uci)
        if move not in before.legal_moves or not before.is_capture(move):
            raise RuntimeError(f"{label}: fixture is not a legal capture")
        previous = before.copy()
        victim_square = move.to_square
        if previous.is_en_passant(move):
            victim_square = chess.square(chess.square_file(move.to_square), chess.square_rank(move.from_square))
        victim = previous.piece_at(victim_square)
        attacker = previous.piece_at(move.from_square)
        after = before.copy()
        san = after.san(move)
        after.push(move)
        start = hold_frames + case_index * segment_frames
        anim_frames = max(1, round(MOVE_ANIMATION_SECONDS * fps))
        fade_frames = max(1, round(CAPTURE_FADE_SECONDS * fps))
        audio_events.append(((start + anim_frames) / fps, "capture"))
        for n in range(start, start + segment_frames):
            raw = min(1.0, (n - start + 1) / anim_frames)
            moving = None
            effect = None
            if raw < 1.0:
                eased = raw * raw * (3 - 2 * raw)
                moving = [(attacker, move.from_square, move.to_square, eased)]
            progress = max(0.0, min(1.0, (n - (start + anim_frames) + 1) / fade_frames))
            if victim is not None:
                effect = (victim, victim_square, progress)
            frame = draw(after, move, moving, effect, case_index + 1, len(CASES),
                         "CAPTURE ANIMATION QA", f"{label} · victim visible until landing", san)
            frame.save(frames / f"frame_{n:05d}.jpg", quality=92)
    # Short lead-in frame, so the first capture is not cut at time zero.
    first = draw(CASES[0][1], None, None, None, 0, len(CASES),
                 "CAPTURE ANIMATION QA", "Standard capture + en passant", "READY")
    for n in range(hold_frames):
        first.save(frames / f"frame_{n:05d}.jpg", quality=92)
    duration = total_frames / fps
    audio = OUT / "mixed_trap_capture_audio.wav"
    make_audio_timeline(audio_events, duration, audio)
    video = OUT / "mixed_trap_capture_preview.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error", "-framerate", str(fps),
        "-i", str(frames / "frame_%05d.jpg"), "-i", str(audio),
        "-t", str(duration), "-vf", "format=yuv420p", "-c:v", "libx264",
        "-preset", "ultrafast", "-crf", "20", "-c:a", "aac", "-b:a", "128k",
        "-shortest", "-movflags", "+faststart", str(video)
    ], check=True)
    print(f"MIXED TRAP PREVIEW PASS: {video}; {total_frames} frames at {fps}fps; "
          f"movement={MOVE_ANIMATION_SECONDS:.2f}s; fade={CAPTURE_FADE_SECONDS:.2f}s; "
          "standard capture + en passant.")
if __name__ == "__main__":
    main()
