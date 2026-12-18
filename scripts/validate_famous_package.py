#!/usr/bin/env python3
"""Fail-closed QA gate for the daily ONLINEMANIA famous-game video package."""
from __future__ import annotations
import hashlib, json, subprocess, zipfile
from PIL import ImageChops
from pathlib import Path
import chess
import chess.pgn
from PIL import Image

OUT = Path("dist/famous")
EXPECTED = [
    "famous_game_reel.mp4",
    "famous_game_part_1.mp4",
    "famous_game_part_2.mp4",
    "famous_game_part_3.mp4",
    "famous_game_part_4.mp4",
    "full_game.pgn",
    "game_details.txt",
    "metadata.json",
    "POSTING_GUIDE.txt",
    "stockfish_position_analysis.json",
    "wooden_moves.wav",
]

def duration(path: Path) -> float:
    raw = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(path)
    ], text=True).strip()
    return float(raw)

def check_av(path: Path) -> None:
    raw = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "stream=codec_type",
        "-of", "json", str(path)
    ], text=True)
    kinds = {s.get("codec_type") for s in json.loads(raw).get("streams", [])}
    if not {"video", "audio"}.issubset(kinds):
        raise RuntimeError(f"{path.name}: expected both video and audio streams; found {kinds}")


def check_visual_frames() -> int:
    frames_dir = OUT / "frames"
    frames = sorted(frames_dir.glob("frame_*.png"))
    expected_count = 90 * 24
    if len(frames) != expected_count:
        raise RuntimeError(f"Expected {expected_count} rendered frames, found {len(frames)}")
    expected_names = [f"frame_{i:05d}.png" for i in range(expected_count)]
    if [p.name for p in frames] != expected_names:
        raise RuntimeError("Rendered frame sequence has missing or misnumbered frames")

    # Check canvas dimensions and the alternating wooden-square pattern.
    for index in (60, 61, 135, 270, 405, 540, 675, 810, 945, 1078, 1079):
        path = frames[index]
        with Image.open(path) as image:
            if image.size != (1080, 1920):
                raise RuntimeError(f"{path.name}: expected 1080x1920 canvas, got {image.size}")
            rgb = image.convert("RGB")
            light, dark = [], []
            left, top, cell = 75, 480, 116
            for rank in range(8):
                for file in range(8):
                    x, y = left + file * cell + 5, top + rank * cell + 5
                    red, green, blue = rgb.getpixel((x, y))
                    lum = 0.2126*red + 0.7152*green + 0.0722*blue
                    (light if (rank + file) % 2 == 1 else dark).append(lum)
            if sum(light)/len(light) - sum(dark)/len(dark) < 25:
                raise RuntimeError(f"{path.name}: wooden board checker pattern not detectable")
    return len(frames)

def decoded_frame(path: Path, timestamp: float) -> Image.Image:
    raw = subprocess.check_output([
        "ffmpeg", "-v", "error", "-ss", f"{timestamp:.3f}", "-i", str(path),
        "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"
    ])
    if not raw:
        raise RuntimeError(f"Could not decode {path.name} at {timestamp:.3f}s")
    return Image.open(__import__("io").BytesIO(raw)).convert("RGB")

def check_clip_continuity(master: Path) -> int:
    """Compare clip head/tail frames with their exact positions in the master."""
    comparisons = 0
    for index in range(4):
        clip = OUT / f"famous_game_part_{index + 1}.mp4"
        for offset in (0.10, 14.80):
            master_time = index * 22.5 + offset
            master_frame = decoded_frame(master, master_time)
            clip_frame = decoded_frame(clip, offset)
            if master_frame.size != clip_frame.size:
                raise RuntimeError(f"{clip.name}: frame dimensions differ from master")
            diff = ImageChops.difference(master_frame, clip_frame)
            mean_error = sum(diff.convert("L").getdata()) / (diff.width * diff.height)
            if mean_error > 8.0:
                raise RuntimeError(f"{clip.name}: frame mismatch at {offset:.2f}s (mean pixel error {mean_error:.2f})")
            comparisons += 1
    return comparisons

def check_move_frame_timeline(plies: int) -> int:
    """Require visible piece interpolation throughout every PGN move interval."""
    frames_dir = OUT / "frames"
    fps = 24
    total_frames = 90 * fps
    intro_frames = 60
    outro_frames = 72
    play_frames = total_frames - intro_frames - outro_frames
    states = plies + 1
    previous_end = None
    transition_count = 0
    for state_index in range(states):
        start = intro_frames + round(state_index * play_frames / states)
        end = intro_frames + round((state_index + 1) * play_frames / states)
        if end <= start:
            raise RuntimeError(f"Position {state_index} received no video frames")
        # Sample the start, quarter points, and end of each move interval.
        samples = sorted(set(start + min(offset, end-start-1) for offset in (0, 2, 4, 7, 10)))
        digests = []
        images = []
        for frame_index in samples:
            path = frames_dir / f"frame_{frame_index:05d}.png"
            with Image.open(path) as image:
                rgb = image.convert("RGB")
                images.append(rgb.crop((75,480,1005,1410)))
                digests.append(hashlib.sha256(images[-1].tobytes()).digest())
        if state_index == 0:
            # The starting position is deliberately held before the first move.
            if len(set(digests)) != 1:
                raise RuntimeError("Initial board position should remain still before move 1")
        else:
            if len(set(digests)) < min(4, len(samples)):
                raise RuntimeError(f"Move {state_index} lacks smooth visible piece animation")
            transition_count += 1
        if previous_end is not None:
            if digests[0] == previous_end:
                raise RuntimeError(f"No visible board change at PGN ply {state_index}")
        previous_end = digests[-1]
    if transition_count != plies:
        raise RuntimeError(f"Expected {plies} animated move transitions, found {transition_count}")
    return transition_count

def check_capture_animation(game: chess.pgn.Game, plies: int) -> int:
    """Verify that every capture has visible motion/fade frames around its target square."""
    board = game.board()
    fps = 24
    total_frames = 90 * fps
    intro_frames = 60
    outro_frames = 72
    play_frames = total_frames - intro_frames - outro_frames
    states = plies + 1
    checked_captures = 0
    for ply, move in enumerate(game.mainline_moves(), start=1):
        start = intro_frames + round(ply * play_frames / states)
        end = intro_frames + round((ply + 1) * play_frames / states)
        if board.is_capture(move):
            capture_square = move.to_square
            if board.is_en_passant(move):
                capture_square = chess.square(chess.square_file(move.to_square), chess.square_rank(move.from_square))
            cx = 75 + (chess.square_file(capture_square) + 0.5) * 116
            cy = 480 + (7 - chess.square_rank(capture_square) + 0.5) * 116
            animation_frames=max(1,min(18,end-start))
            samples = sorted(set(start + min(offset, end-start-1)
                                 for offset in (max(0,animation_frames-2), animation_frames-1,
                                                animation_frames+1, animation_frames+2,
                                                animation_frames+3, animation_frames+5)))
            digests = []
            for frame_index in samples:
                path = OUT / "frames" / ("frame_%05d.png" % frame_index)
                with Image.open(path) as image:
                    crop = image.convert("RGB").crop((int(cx-58), int(cy-58), int(cx+58), int(cy+58)))
                    digests.append(hashlib.sha256(crop.tobytes()).digest())
            if len(set(digests)) < min(3, len(samples)):
                raise RuntimeError("Capture at PGN ply %d has no visible shrink/fade animation" % ply)
            checked_captures += 1
        board.push(move)
    return checked_captures

def main() -> None:
    for name in EXPECTED:
        p = OUT / name
        if not p.is_file() or p.stat().st_size == 0:
            raise RuntimeError(f"Missing or empty required output: {name}")

    pgn_path = OUT / "full_game.pgn"
    with pgn_path.open(encoding="utf-8") as handle:
        game = chess.pgn.read_game(handle)
    if game is None or game.errors:
        raise RuntimeError(f"PGN parse failed: {getattr(game, 'errors', None)}")
    board = game.board()
    plies = 0
    for move in game.mainline_moves():
        if move not in board.legal_moves:
            raise RuntimeError(f"Illegal PGN move at ply {plies + 1}")
        board.push(move)
        plies += 1
    if plies < 30:
        raise RuntimeError(f"Game too short: {plies} plies")

    metadata = json.loads((OUT / "metadata.json").read_text(encoding="utf-8"))
    if metadata.get("plies") != plies:
        raise RuntimeError("Metadata ply count does not match replayed PGN")
    if metadata.get("duration_seconds") != 90 or metadata.get("clip_duration_seconds") != 22.5:
        raise RuntimeError("Metadata duration contract mismatch")

    analysis = json.loads((OUT / "stockfish_position_analysis.json").read_text(encoding="utf-8"))
    if len(analysis) != plies + 1:
        raise RuntimeError(f"Stockfish rows {len(analysis)} != positions {plies + 1}")
    if any(int(row.get("depth", 0)) < 7 for row in analysis):
        raise RuntimeError("Stockfish analysis contains a position below depth 7")
    if "Stockfish 19 depth-7 analysis completed" not in metadata.get("validation", ""):
        raise RuntimeError("Metadata does not confirm full Stockfish 19 analysis")

    master = OUT / "famous_game_reel.mp4"
    check_av(master)
    master_duration = duration(master)
    info = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,r_frame_rate,width,height", "-of", "json", str(master)], text=True))
    video = next(s for s in info["streams"] if s.get("codec_type") == "video")
    if video.get("r_frame_rate") != "24/1" or video.get("width") != 1080 or video.get("height") != 1920:
        raise RuntimeError(f"Master must be 1080x1920 at 24fps; got {video}")
    if abs(master_duration - 90.0) > 0.20:
        raise RuntimeError(f"Master duration is {master_duration:.3f}s, expected 90s")

    for i in range(1, 5):
        clip = OUT / f"famous_game_part_{i}.mp4"
        check_av(clip)
        clip_duration = duration(clip)
        if abs(clip_duration - 22.5) > 0.20:
            raise RuntimeError(f"{clip.name} duration is {clip_duration:.3f}s, expected 22.5s")
        clip_info = json.loads(subprocess.check_output([
            "ffprobe", "-v", "error", "-show_entries",
            "stream=codec_type,r_frame_rate,width,height", "-of", "json", str(clip)
        ], text=True))
        clip_video = next(s for s in clip_info["streams"] if s.get("codec_type") == "video")
        if (clip_video.get("width"), clip_video.get("height"), clip_video.get("r_frame_rate")) != (1080, 1920, "24/1"):
            raise RuntimeError(f"{clip.name} must be 1080x1920 at 24fps; got {clip_video}")

    continuity_checks = check_clip_continuity(master)
    frame_count = check_visual_frames()
    move_transitions = check_move_frame_timeline(plies)
    capture_animations = check_capture_animation(game, plies)

    zip_path = OUT / f"ONLINEMANIA_FAMOUS_GAME_{metadata['date'].replace('-', '')}.zip"
    if not zip_path.is_file():
        raise RuntimeError("Dated Famous Game ZIP missing")
    with zipfile.ZipFile(zip_path) as archive:
        names = set(archive.namelist())
        zip_expected = (set(EXPECTED) - {"wooden_moves.wav"}) | {"wooden_move_sounds.wav"}
        missing = zip_expected - names
        if missing:
            raise RuntimeError(f"ZIP missing required files: {sorted(missing)}")
        if archive.testzip() is not None:
            raise RuntimeError("ZIP CRC integrity check failed")

    print(f"QA PASS: {plies} legal plies; Stockfish 19 depth>=7 on {plies + 1} positions; {frame_count} visual frames at 24fps; {move_transitions} PGN-to-frame transitions; {capture_animations} capture animations; {continuity_checks} clip/master boundary-frame comparisons passed; board checks passed; master {master_duration:.3f}s; 4 clips 22.5s each; ZIP CRC and contents valid.")

if __name__ == "__main__":
    main()
