#!/usr/bin/env python3
"""Create local wooden-style chess piece SFX without external downloads.

The sounds are layered damped resonances and short broadband contact transients,
not electronic beeps. They are generated locally so CI never depends on a third-party
asset host or its rate limits.
"""
from pathlib import Path
import math
import random
import struct
import wave

OUT = Path("assets/sfx")
RATE = 44100
random.seed(20261209)

def make_tap(path: Path, capture: bool = False):
    duration = 0.38 if capture else 0.30
    n = int(RATE * duration)
    samples = []
    # Two close, low wooden knocks ("tok-tok") with a hollow board-body resonance.
    # Keep the transient rounded and low-passed in character: no sharp plastic click.
    modes = [(92, 0.145, 0.42), (146, 0.105, 0.34), (218, 0.075, 0.22), (318, 0.045, 0.10)]
    impacts = ([(0.0, 1.0, 1.0), (0.068, 0.72, 0.92), (0.165, 0.30, 0.72)]
               if capture else [(0.0, 1.0, 1.0), (0.068, 0.68, 0.92)])
    for i in range(n):
        t = i / RATE
        value = 0.0
        for start, strength, scale in impacts:
            local = t - start
            if local < 0:
                continue
            # Rounded contact thump; restrained high-frequency noise avoids a clicky edge.
            noise_env = math.exp(-local * 72.0)
            noise = random.uniform(-1.0, 1.0) * noise_env * 0.15 * strength
            resonant = 0.0
            for freq, decay, amp in modes:
                phase = 2.0 * math.pi * freq * local
                resonant += math.sin(phase) * math.exp(-local / decay) * amp
            # Low, slightly inharmonic body gives a solid hollow wooden "tok".
            body = (math.sin(2 * math.pi * 78 * local) * math.exp(-local / 0.13) * 0.28
                    + math.sin(2 * math.pi * 126 * local) * math.exp(-local / 0.095) * 0.16)
            value += (noise + resonant + body) * strength * scale
        # Gentle fade-in avoids a digital edge; soft limiting keeps peaks controlled.
        value *= min(1.0, t * RATE / 5)
        value = math.tanh(value * 1.6) * 0.78
        samples.append(int(max(-1.0, min(1.0, value)) * 32767))
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(RATE)
        wav.writeframes(b"".join(struct.pack("<h", x) for x in samples))

OUT.mkdir(parents=True, exist_ok=True)
make_tap(OUT / "chess-move.wav", False)
make_tap(OUT / "chess-capture.wav", True)
print("Generated warm double-knock wooden move and capture SFX WAV files (tok-tok, not click).")
