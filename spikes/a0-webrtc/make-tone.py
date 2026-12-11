"""tone.wav for call.mjs: 10 s of 440 Hz / 660 Hz halves, 48 kHz mono 16-bit, -12 dBFS (Chromium's fake microphone plays it in a loop)."""
import math, struct, wave
r = 48000
with wave.open('tone.wav', 'wb') as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(r)
    w.writeframes(b''.join(struct.pack('<h', int(8191 * math.sin(2 * math.pi * (440 if (i // (r // 2)) % 2 == 0 else 660) * i / r))) for i in range(r * 10)))
