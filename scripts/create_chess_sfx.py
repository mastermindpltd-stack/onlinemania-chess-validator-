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
    duration = 0.42 if capture else 0.30
    n = int(RATE * duration)
    samples = []
    # A piece landing has a sharp contact followed by several short wooden resonances.
    modes = [(178, 0.105, 0.34), (263, 0.075, 0.22), (421, 0.045, 0.13), (690, 0.022, 0.07)]
    impacts = [(0.0, 1.0, 1.0), (0.105, 0.58, 0.88)] if capture else [(0.0, 1.0, 1.0)]
    for i in range(n):
        t = i / RATE
        value = 0.0
        for start, strength, scale in impacts:
            local = t - start
            if local < 0:
                continue
            # Brief soft-edged contact noise, with a fast natural decay.
            noise_env = math.exp(-local * 95.0)
            noise = random.uniform(-1.0, 1.0) * noise_env * 0.22 * strength
            resonant = 0.0
            for freq, decay, amp in modes:
                phase = 2.0 * math.pi * freq * local
                resonant += math.sin(phase) * math.exp(-local / decay) * amp
            # Tiny inharmonic body gives a hollow wooden knock rather than a tone.
            body = math.sin(2 * math.pi * 112 * local) * math.exp(-local / 0.085) * 0.19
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
print("Generated local wooden-style move and capture SFX WAV files.")
