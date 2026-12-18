#!/usr/bin/env python3
"""Non-publishing production soundtrack smoke test for all four Lichess MP3 assets."""
from pathlib import Path
import json, subprocess, tempfile
from lichess_sfx import make_audio_timeline, SOUND_FILES, ROOT

def probe(path):
    raw=subprocess.check_output([
        "ffprobe","-v","error","-show_streams","-show_format","-of","json",str(path)
    ],text=True)
    return json.loads(raw)

def main():
    for kind,filename in SOUND_FILES.items():
        source=ROOT/"assets"/"sfx"/filename
        if not source.is_file() or source.stat().st_size < 100:
            raise RuntimeError(f"Missing or empty production sound asset: {source}")
    events=[(0.20,"move"),(0.65,"capture"),(1.10,"castle"),(1.55,"checkmate")]
    with tempfile.TemporaryDirectory(prefix="onlinemania-production-audio-qa-") as td:
        wav=Path(td)/"production_soundtrack.wav"
        mp4=Path(td)/"production_audio_smoke.mp4"
        make_audio_timeline(events,2.5,wav)
        info=probe(wav)
        audio=next((s for s in info["streams"] if s.get("codec_type")=="audio"),None)
        if not audio or audio.get("sample_rate")!="44100" or audio.get("channels")!=2:
            raise RuntimeError("Production soundtrack WAV failed PCM format validation")
        subprocess.run([
            "ffmpeg","-y","-loglevel","error","-f","lavfi","-i",
            "color=c=black:s=1080x1920:r=30:d=2.5","-i",str(wav),
            "-shortest","-c:v","libx264","-pix_fmt","yuv420p",
            "-c:a","aac","-b:a","128k",str(mp4)
        ],check=True)
        streams=probe(mp4).get("streams",[])
        if not any(s.get("codec_type")=="video" for s in streams):
            raise RuntimeError("Smoke MP4 missing video stream")
        if not any(s.get("codec_type")=="audio" for s in streams):
            raise RuntimeError("Smoke MP4 missing audio stream")
    print("PRODUCTION AUDIO SMOKE PASS: all four MP3 assets decoded; 44.1kHz stereo PCM mixed; AAC mux verified.")
if __name__=="__main__":
    main()
