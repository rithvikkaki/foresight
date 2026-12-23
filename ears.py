"""Turns live audio into (words so far, finished speaking?) for listen().

Whisper is not a streaming model, so the sentence so far is transcribed again
about every 200 ms by a small, fast model. When you pause, a large model hears
the whole sentence once more: it is slower but makes about half the mistakes,
and it works inside the pause we wait for anyway.

  python ears.py FAST [ACCURATE]   play recordings/*.wav in real time, save what was
                             heard and when to recordings/traces.json
"""
import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path

import numpy as np

RATE, CHUNK = 16000, 1600          # 100 ms chunks
STEP, SILENCE = 0.2, 0.5           # seconds between passes; pause that ends a sentence
PAUSE = 0.3                        # a shorter pause, enough for actions that are easy to undo
REAL = 0.3                         # less sound than this is a click or a cough, not a command
LOUD = 0.01                        # RMS above this counts as speech


def plain(text):
    """Whisper keeps changing capitals and punctuation; only words matter."""
    return " ".join(re.findall(r"[a-z0-9']+", text.lower()))


def add_gpu_libraries():
    """Let Whisper find the CUDA files that pip installed."""
    for d in (Path(sys.prefix) / "Lib/site-packages/nvidia").glob("*/bin"):
        if str(d) not in os.environ["PATH"]:
            os.environ["PATH"] = f"{d}{os.pathsep}{os.environ['PATH']}"


class Ears:
    def __init__(self, fast, accurate=None, device="cuda", compute_type="int8_float16", **k):
        from faster_whisper import WhisperModel
        add_gpu_libraries()
        self.fast = WhisperModel(fast, device=device, compute_type=compute_type, **k)
        self.accurate = WhisperModel(accurate, device=device, compute_type=compute_type, **k) if accurate else None
        self.loud, self.last_loud = LOUD, 0.0      # last_loud: when speech was last heard
        for m in filter(None, (self.fast, self.accurate)):
            self.hear(m, np.zeros(RATE, np.float32))   # the first pass is slow: do it now

    def hear(self, model, audio):
        parts, _ = model.transcribe(audio, language="en", beam_size=1, temperature=0,
                                    condition_on_previous_text=False, without_timestamps=True)
        return plain(" ".join(p.text for p in parts))

    async def stream(self, chunks):
        """chunks: async iterator of 100 ms float32 arrays.
        Yields (words, False) while speaking, (words, "quiet") the moment the sound
        stops, which may only be a gap between words, (words, "paused") at a short pause
        and (words, True) once, when the sentence is over."""
        audio, words, quiet, heard_to, spoken = [], "", 0.0, 0, 0.0
        check, paused = None, False                # check: the accurate pass over this pause
        async for c in chunks:
            loud = float(np.sqrt(np.mean(c * c))) > self.loud
            if not audio and not loud:
                continue                           # nobody is speaking: no work, no cost
            audio.append(c)
            if loud:                               # still speaking: an accurate pass so far is out of date
                self.last_loud, quiet, check, paused = time.perf_counter(), 0.0, None, False
                spoken += len(c) / RATE
            else:
                quiet += len(c) / RATE
            if quiet >= SILENCE - 1e-6 and spoken < REAL:
                audio, words, quiet, heard_to, spoken, check = [], "", 0.0, 0, 0.0, None
                continue
            if spoken < REAL:
                continue
            # Listen again every 200 ms, and at once when the sound stops.
            stopped = 0 < quiet < 0.15
            if stopped or (loud and len(audio) - heard_to >= STEP * RATE / CHUNK):
                heard_to = len(audio)
                if stopped and words:              # usually these are already the final words
                    yield words, "quiet"
                new = await asyncio.to_thread(self.hear, self.fast, np.concatenate(audio))
                changed, words = bool(new) and new != words, new or words
                if changed:
                    yield words, "quiet" if stopped else False
            if stopped and self.accurate:          # runs beside everything else, not in its way
                check = asyncio.create_task(asyncio.to_thread(self.hear, self.accurate, np.concatenate(audio)))
            if check and check.done() and check.result() and check.result() != words:
                words = check.result()
                yield words, "paused" if paused else "quiet"
            if words and not paused and quiet >= PAUSE - 1e-6:
                paused = True
                yield words, "paused"
            if quiet >= SILENCE - 1e-6 and (check is None or check.done()):
                if words:
                    yield words, True
                    return
                audio, words, quiet, heard_to, spoken, check = [], "", 0.0, 0, 0.0, None


async def play(path, started):
    """A recording delivered at the speed it was spoken, then silence."""
    from faster_whisper.audio import decode_audio
    a = decode_audio(str(path), sampling_rate=RATE)
    a = np.concatenate([a, np.zeros(RATE * 2, np.float32)])
    started.append(time.perf_counter())
    for i in range(0, len(a) - CHUNK, CHUNK):
        await asyncio.sleep(max(0, started[0] + (i + CHUNK) / RATE - time.perf_counter()))
        yield a[i:i + CHUNK]


def speech_end(path):
    from faster_whisper.audio import decode_audio
    a = decode_audio(str(path), sampling_rate=RATE)
    n = 160                                        # 10 ms precision
    loud = [i for i in range(0, len(a) - n, n) if np.sqrt(np.mean(a[i:i + n] ** 2)) > LOUD]
    return (loud[-1] + n) / RATE


async def record(*models):
    ears, out = Ears(*models), {}
    folder = Path(__file__).with_name("recordings")
    for p in sorted(folder.glob("*.wav")):
        started, events = [], []
        async for words, finished in ears.stream(play(p, started)):
            events.append({"t": round(time.perf_counter() - started[0], 3), "words": words, "finished": finished})
        out[p.stem] = {"speech_end": round(speech_end(p), 3), "events": events}
        print(p.stem, "speech ends", out[p.stem]["speech_end"])
        for e in events:
            print("   ", e["t"], {True: "END", False: "   "}.get(e["finished"], "..."), e["words"])
    (folder / "traces.json").write_text(json.dumps(out, indent=1), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(record(*sys.argv[1:3]))
