"""Karan's back-pressure question: the screen changes 30 times a second, the
model answers twice a second. Scripted 500 ms model, no network.

"busy": another control changes on every frame. "moves": the target itself is
redrawn under a new id while the model is thinking."""
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent import Agent  # noqa: E402

LABEL = 'button "Failed ticket"'


async def go(kind, agree):
    shown, asked, acts, ended, start = [], [], [], [], time.perf_counter()

    async def screen():
        while True:
            n = len(shown)
            shown.append(time.perf_counter())
            target = "2" if kind == "moves" and shown[-1] - start > 1.35 else "1"
            yield {target: LABEL, "9": f'button "Alerts {n}"' if kind == "busy" else 'button "Alerts"'}
            await asyncio.sleep(1 / 30)

    async def voice():
        words = "open the failed ticket".split()
        for i in range(1, 5):
            await asyncio.sleep(0.25)
            yield " ".join(words[:i]), False
        ended.append(time.perf_counter())
        yield " ".join(words), "quiet"
        await asyncio.sleep(0.5)
        yield " ".join(words), True

    async def model(frame, words):
        asked.append((time.perf_counter() - shown[-1]) * 1000)      # how old is the picture it gets?
        await asyncio.sleep(0.5)
        return next(((k, "") for k, v in frame.items() if v == LABEL), None) if "failed" in words else None

    async def press(target, ask, text=""):
        acts.append((target, (time.perf_counter() - ended[0]) * 1000, agent.latest_frame.get(target) == LABEL))

    agent = Agent(screen, voice, model, press, lambda label: False, agree)
    await asyncio.wait_for(agent.run(), 10)
    print(f"{kind:6} {'bold' if agree else 'default':8} frames {len(shown):3}  model calls {len(asked):3}  "
          f"oldest picture used {max(asked):3.0f} ms  acted {[(t, round(ms), 'on target' if ok else 'MISSED') for t, ms, ok in acts]}")
    return len(asked), acts


async def main():
    for kind in ("still", "busy", "moves"):
        for agree in (0, 1):
            await go(kind, agree)


if __name__ == "__main__":
    asyncio.run(main())
