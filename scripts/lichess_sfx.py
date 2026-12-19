"""Shared renderer for the four exact creator-supplied chess sound assets.

All Reel types use the same MP3 sources, event gains, timing, mix and AAC-safe
mastering chain. The source MP3 files are never rewritten.
"""
from __future__ import annotations
import os, subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOUND_FILES = {
    "move": "01_move_sound.mp3",
    "capture": "02_sound.mp3",
    "castle": "03_sound.mp3",
    "checkmate": "04_sound.mp3",
}
DEFAULT_GAINS = {"move": 0.78, "capture": 0.90, "castle": 0.90, "checkmate": 0.95}
NAME_TO_KIND = {filename: kind for kind, filename in SOUND_FILES.items()}


def make_audio_timeline(events, seconds, output_path, video_path=None):
    """Mix creator SFX; optionally mux it onto a rendered video and verify both streams."""
    output_path = Path(output_path)
    video_path = Path(video_path) if video_path is not None else None
    audio_output_path = output_path.with_name(output_path.stem + "_audio_tmp.m4a") if video_path is not None else output_path
    output_path.parent.mkdir(parents=True, exist_ok=True)
    normalized = []
    for event in events:
        if len(event) == 2:
            when, kind = event
            filename = SOUND_FILES.get(kind)
            gain = DEFAULT_GAINS.get(kind)
        elif len(event) == 3:
            when, filename, gain = event
            kind = NAME_TO_KIND.get(filename)
        else:
            raise ValueError(f"Invalid sound event: {event!r}")
        if kind not in SOUND_FILES or filename != SOUND_FILES[kind]:
            raise RuntimeError(f"Unknown or mismatched creator sound asset: {event!r}")
        if not 0 < float(gain) <= 1:
            raise ValueError(f"Invalid event gain for {kind}: {gain}")
        source = ROOT / "assets" / "sfx" / filename
        if not source.is_file() or source.stat().st_size < 100:
            raise RuntimeError(f"Required creator sound is missing or empty: {source}")
        normalized.append((max(0.0, float(when)), source, float(gain), kind))

    if not normalized:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
                        "-i", "anullsrc=r=44100:cl=stereo", "-t", str(seconds),
                        str(output_path)], check=True)
        return

    cmd = ["ffmpeg", "-y", "-loglevel", "error"]
    for _, source, _, _ in normalized:
        cmd += ["-i", str(source)]
    filters, labels = [], []
    for idx, (when, _, gain, _) in enumerate(normalized):
        delay = int(round(when * 1000))
        filters.append(
            f"[{idx}:a]aresample=44100,volume={gain},adelay={delay}|{delay}[s{idx}]"
        )
        labels.append(f"[s{idx}]")
    # This is the same shared mix/master chain used for the Daily Puzzle Reveal.
    filters.append(
        f"{''.join(labels)}amix=inputs={len(labels)}:duration=longest:"
        "dropout_transition=0:normalize=0,loudnorm=I=-16:TP=-1.8:LRA=11,"
        f"apad,atrim=duration={float(seconds):.6f}[aout]"
    )
    cmd += ["-filter_complex", ";".join(filters), "-map", "[aout]",
            "-t", str(seconds), "-ar", "44100", "-ac", "2", str(audio_output_path)]
    subprocess.run(cmd, check=True)

    if video_path is not None:
        if not video_path.is_file() or video_path.stat().st_size < 1000:
            raise RuntimeError(f"Rendered silent video is missing or empty: {video_path}")
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
             "-show_entries", "stream=nb_read_frames,width,height", "-of", "json", str(video_path)],
            check=True, capture_output=True, text=True
        )
        import json
        vstreams = json.loads(probe.stdout).get("streams", [])
        if not vstreams or int(vstreams[0].get("nb_read_frames") or 0) <= 0:
            raise RuntimeError(f"Silent render contains no video frames: {video_path}")
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(video_path), "-i", str(audio_output_path),
             "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac",
             "-ar", "44100", "-ac", "2", "-t", f"{float(seconds):.6f}",
             "-movflags", "+faststart", str(output_path)],
            check=True
        )
        final_probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,width,height",
             "-of", "json", str(output_path)],
            check=True, capture_output=True, text=True
        )
        streams = json.loads(final_probe.stdout).get("streams", [])
        video = next((x for x in streams if x.get("codec_type") == "video"), None)
        audio = next((x for x in streams if x.get("codec_type") == "audio"), None)
        if not video or video.get("codec_name") != "h264" or video.get("width") != 1080 or video.get("height") != 1920:
            output_path.unlink(missing_ok=True)
            raise RuntimeError(f"Final solution MP4 has an invalid/missing H.264 video stream: {output_path}")
        if not audio or audio.get("codec_name") != "aac":
            output_path.unlink(missing_ok=True)
            raise RuntimeError(f"Final solution MP4 has an invalid/missing AAC audio stream: {output_path}")
        audio_output_path.unlink(missing_ok=True)
