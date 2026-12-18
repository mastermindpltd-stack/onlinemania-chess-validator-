#!/usr/bin/env python3
"""Measure source SFX and rendered PCM/mux loudness, not just decodability."""
from pathlib import Path
import json, re, subprocess, tempfile, wave, struct, math
from lichess_sfx import make_audio_timeline, SOUND_FILES, ROOT

def probe(path):
    raw=subprocess.check_output(["ffprobe","-v","error","-show_streams","-show_format","-of","json",str(path)],text=True)
    return json.loads(raw)

def peak_db(path, start=0, duration=None):
    cmd=["ffmpeg","-hide_banner","-nostats","-ss",str(start)]
    if duration is not None: cmd += ["-t",str(duration)]
    cmd += ["-i",str(path),"-af","volumedetect","-f","null","-"]
    result=subprocess.run(cmd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,check=True)
    match=re.search(r"max_volume:\s*(-?[0-9.]+) dB",result.stdout)
    if not match: raise RuntimeError(f"Could not measure peak: {path}")
    return float(match.group(1))

def main():
    for kind,filename in SOUND_FILES.items():
        source=ROOT/"assets"/"sfx"/filename
        if not source.is_file() or source.stat().st_size < 100:
            raise RuntimeError(f"Missing or empty production sound asset: {source}")
        print(f"SOURCE {kind}: peak={peak_db(source):.1f} dBFS",flush=True)
    events=[(0.20,"move"),(0.65,"capture"),(1.10,"castle"),(1.55,"checkmate")]
    with tempfile.TemporaryDirectory(prefix="onlinemania-production-audio-qa-") as td:
        wav=Path(td)/"production_soundtrack.wav"
        mp4=Path(td)/"production_audio_smoke.mp4"
        make_audio_timeline(events,2.5,wav)
        info=probe(wav)
        audio=next((s for s in info["streams"] if s.get("codec_type")=="audio"),None)
        if not audio or audio.get("sample_rate")!="44100" or audio.get("channels")!=1:
            raise RuntimeError("Production soundtrack WAV failed PCM format validation")
        print(f"MIXED PCM peak={peak_db(wav):.1f} dBFS",flush=True)
        subprocess.run(["ffmpeg","-y","-loglevel","error","-f","lavfi","-i",
            "color=c=black:s=1080x1920:r=30:d=2.5","-i",str(wav),
            "-shortest","-c:v","libx264","-pix_fmt","yuv420p",
            "-c:a","aac","-b:a","128k",str(mp4)],check=True)
        streams=probe(mp4).get("streams",[])
        if not any(s.get("codec_type")=="video" for s in streams) or not any(s.get("codec_type")=="audio" for s in streams):
            raise RuntimeError("Smoke MP4 missing video or audio stream")
        print(f"MUXED AAC peak={peak_db(mp4):.1f} dBFS",flush=True)
    print("PRODUCTION AUDIO SMOKE PASS: all four MP3 assets decoded; source, PCM and AAC loudness measured.",flush=True)
if __name__=="__main__": main()
