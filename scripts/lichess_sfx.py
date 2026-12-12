"""Render confirmed Lichess move/capture/castle/checkmate MP3s into a synchronized PCM soundtrack."""
from __future__ import annotations
import math, os, struct, subprocess, tempfile, wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOUND_FILES = {
    "move": "01_move_sound.mp3",
    "capture": "02_sound.mp3",
    "castle": "03_sound.mp3",
    "checkmate": "04_sound.mp3",
}

def make_audio_timeline(events, seconds, output_path):
    rate = 44100
    total = int(rate * seconds)
    mix = [0.0] * total
    with tempfile.TemporaryDirectory(prefix="onlinemania-sfx-") as td:
        decoded = {}
        for kind, filename in SOUND_FILES.items():
            source = ROOT / "assets" / "sfx" / filename
            if not source.is_file():
                raise RuntimeError(f"Required Lichess sound is missing: {source}")
            wav_path = Path(td) / f"{kind}.wav"
            subprocess.run([
                "ffmpeg", "-y", "-loglevel", "error", "-i", str(source),
                "-ac", "1", "-ar", str(rate), "-c:a", "pcm_s16le", str(wav_path)
            ], check=True)
            with wave.open(str(wav_path), "rb") as wav:
                if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (rate, 1, 2):
                    raise RuntimeError(f"Decoded {kind} sound has an unexpected audio format")
                raw = wav.readframes(wav.getnframes())
            decoded[kind] = struct.unpack("<" + "h" * (len(raw)//2), raw)
    for when, kind in events:
        if kind not in decoded:
            raise RuntimeError(f"Unknown chess sound event: {kind}")
        start = max(0, min(total, int(when * rate)))
        samples = decoded[kind]
        for i, sample in enumerate(samples[:total-start]):
            mix[start+i] += (sample / 32768.0) * 0.72
    with wave.open(str(output_path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(b"".join(
            struct.pack("<h", int(max(-1.0, min(1.0, value)) * 32767))
            for value in mix
        ))
