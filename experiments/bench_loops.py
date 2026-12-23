"""Race the four loops against the normal method. Same model, same prompt.

Simulated screen and simulated speech (typed words, one every 350 ms, no
speech-to-text delay, 500 ms of silence before the sentence counts as over).
Model calls are real. Times start when the last word has been spoken.

  bench_loops.py --check   behaviour checks with a scripted model, no network
  bench_loops.py           the race
  bench_loops.py --voice   the race on recorded speech: every version hears the same
                           words at the same moments (recordings/traces.json)
"""
import asyncio
import json
import statistics as st
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent import Agent  # noqa: E402
from half_sentence import CASES  # noqa: E402
from live import Brain  # noqa: E402

WORD, SILENCE = 0.35, 0.5
# The names on the real page, with a ticket open. half_sentence.py used an older, simpler screen.
FRAME = dict(zip("ABCDEFGHIJK", (
    'field "Search tickets"', 'button "New ticket"', 'button "Ticket 4821: Printer not working, Failed"',
    'button "Ticket 4822: VPN drops every hour, Open"', 'button "Ticket 4823: Laptop overheating, Closed"',
    'button "Assign to me"', 'button "Delete ticket"', 'button "Devices"', 'button "Reports"',
    'button "Restart Print Spooler service"', 'button "Restart VPN Gateway service"')))
OLD = dict(zip("1 2 3 4 5 6 8 9 10 11 12".split(), "BACDEHJKGFI"))
MODES = {"normal": None, "ask when quiet": 0, "ask every word": 0, "careful (2 agree)": 2, "bold (1 reply)": 1}
VOICE = {"1_failed": "C", "2_correction": "D", "3_search": "A", "4_restart": "J", "6_devices": "H",
         "7_assign": "F", "8_vpn": "D", "9_create": "B"}
SAVER = 0.4                                      # seconds between questions in "careful, saver"


def risky(label):
    return any(w in label for w in ("Restart", "Delete"))


def speech(sentence, word=WORD, silence=SILENCE, ended=None):
    async def stream():
        w = sentence.split()
        for n in range(1, len(w) + 1):
            await asyncio.sleep(word)
            if n == len(w) and ended is not None:
                ended.append(time.perf_counter())
            yield " ".join(w[:n]), False
        await asyncio.sleep(min(0.1, silence / 2))   # one sound chunk to notice the silence
        yield sentence, "quiet"
        await asyncio.sleep(silence - min(0.1, silence / 2))
        yield sentence, True
    return stream


async def still():
    yield FRAME


def replay(trace, ended):
    async def stream():
        start = time.perf_counter()
        ended.append(start + trace["speech_end"])
        for e in trace["events"]:
            await asyncio.sleep(max(0, start + e["t"] - time.perf_counter()))
            yield e["words"], e["finished"]
    return stream


async def race(brain, mode, sentence, gold, trace=None):
    acts, ended, errors, calls = [], [], [0], [0]
    # Counts this run's calls only; the open connections are shared.


    async def model(_frame, words):
        calls[0] += 1
        try:
            return await brain.ask(_frame, words)
        except RuntimeError:
            errors[0] += 1
            return None

    async def run_cmd(target, ask, text=""):
        acts.append((time.perf_counter(), target))

    heard = replay(trace, ended) if trace else speech(sentence, ended=ended)
    if mode == "normal":                         # listen, then think, then act
        async for words, finished in heard():
            if finished is True:
                t = await model(FRAME, words)
                if t:
                    await run_cmd(t[0], risky(FRAME[t[0]]))
    else:
        saver = mode.endswith("saver")
        await Agent(still, heard, model, run_cmd, risky, 2 if saver else MODES[mode], SAVER if saver else 0,
                    True if mode == "ask every word" else None).run()
    right = bool(acts) and acts[-1][1] == gold
    return {"mode": mode, "s": sentence, "gold": gold, "right": right,
            "ms": (acts[-1][0] - ended[0]) * 1000 if right else None,
            "early_wrong": sum(t != gold for _, t in acts[:-1]) + (bool(acts) and not right),
            "calls": calls[0], "errors": errors[0]}


async def main():
    modes, name = list(MODES), "loops"
    if "--voice" in sys.argv:
        modes, name = [*MODES], "voice"
        traces = json.loads((Path(__file__).parents[1] / "recordings/traces.json").read_text(encoding="utf-8"))
        jobs = [(m, k, g, traces[k]) for _ in range(6) for k, g in VOICE.items() for m in modes]
    else:
        jobs = [(m, s, OLD[g]) for _ in range(3) for s, g, _ in CASES if g != "WAIT" for m in modes]
    gate = asyncio.Semaphore(8)           # more at once slow each other down
    brain = Brain()
    await asyncio.gather(*(brain.warm(FRAME) for _ in range(5)))
    before = brain.calls

    async def one(j):
        async with gate:
            return await asyncio.wait_for(race(brain, *j), 30)

    rows = await asyncio.gather(*(one(j) for j in jobs))
    print("second tries sent because the first was slow:", brain.calls - before - sum(x["calls"] for x in rows))
    Path(__file__).with_name(f"{name}_results.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    print(f"{'mode':20}{'median ms':>10}{'9 in 10':>9}{'slowest':>9}{'<1 s':>8}{'right':>8}{'wrong acts':>12}{'calls/run':>11}{'errors':>8}")
    for m in modes:
        r = [x for x in rows if x["mode"] == m]
        t = [x["ms"] for x in r if x["ms"] is not None]
        print(f"{m:20}{st.median(t):>10.0f}{sorted(t)[int(.9 * len(t))]:>9.0f}{max(t):>9.0f}{sum(x < 1000 for x in t):>5}/{len(r)}"
              f"{sum(x['right'] for x in r):>5}/{len(r)}{sum(x['early_wrong'] for x in r):>12}"
              f"{st.mean(x['calls'] for x in r):>11.1f}{sum(x['errors'] for x in r):>8}")


async def check():
    """What must hold whatever the model's speed."""
    async def go(sentence, answers, agree, frames=still, delay=0.03):
        acts = []

        async def model(_frame, words):
            await asyncio.sleep(delay)
            a = answers(words)
            return (a, "") if a else None

        async def run_cmd(target, ask, text=""):
            acts.append((target, ask, agent.finished))

        agent = Agent(frames, speech(sentence, 0.05, 0.1), model, run_cmd, risky, agree)
        await asyncio.wait_for(agent.run(), 5)
        return acts

    def says(target, word):
        return lambda w: target if word in w else None

    a = await go("open the failed ticket and check it", says("C", "failed"), 2)
    assert a == [("C", False, False)], a                       # early, once
    a = await go("open the failed ticket and check it", says("C", "failed"), 0)
    assert a == [("C", False, True)], a                        # never early when told not to
    a = await go("delete this ticket right now", says("G", "delete"), 1)
    assert a == [("G", True, True)], a                        # risky: waits, then asks
    a = await go("search for the printer", says("A", "search"), 1)
    assert a == [("A", False, True)], a                        # typing waits for the whole sentence
    a = await go("open the first ticket no the second one",
                 lambda w: "D" if "second" in w else None if "no" in w else says("C", "first")(w), 1)
    assert [x[0] for x in a] == ["C", "D"], a                  # follows the correction
    a = await go("what is the weather", lambda w: None, 1)
    assert a == [], a                                          # nothing fits: does nothing

    async def moving():                                        # target relabelled mid-call
        yield FRAME
        await asyncio.sleep(0.22)
        yield {**FRAME, "C": 'row "something else"', "E": FRAME["C"]}
    seen = []

    async def model(frame, words):
        await asyncio.sleep(0.15)
        return next(((k, "") for k, v in frame.items() if "Failed" in v), None) if "failed" in words else None

    async def run_cmd(target, ask, text=""):
        seen.append((target, agent.latest_frame[target]))
    agent = Agent(moving, speech("open the failed", 0.05, 0.02), model, run_cmd, risky, 1)
    await asyncio.wait_for(agent.run(), 5)
    assert seen == [("E", FRAME["C"])], seen                   # clicks where it is now

    async def broken(_frame, _words):
        raise RuntimeError("model down")
    try:
        await asyncio.wait_for(Agent(still, speech("open it", 0.01, 0.01), broken, run_cmd, risky).run(), 5)
        raise AssertionError("a model failure was hidden")
    except RuntimeError:
        pass

    asked = []

    async def counted(_frame, words):
        asked.append(words)
        await asyncio.sleep(0.03)
        return ("C", "") if "failed" in words else None

    async def nothing(target, ask, text=""):
        pass
    await asyncio.wait_for(Agent(still, speech("open the failed ticket", 0.05, 0.1), counted, nothing, risky, 0).run(), 5)
    assert asked == ["open the failed ticket"], asked          # one question per sentence

    async def wavering():                                      # hears it right, wrong, right again
        for words, state in (("open the failed ticket", "quiet"), ("open the fail ticket", "quiet"),
                             ("open the failed ticket", "paused"), ("open the failed ticket", True)):
            yield words, state
            await asyncio.sleep(0.05)
    asked.clear()
    await asyncio.wait_for(Agent(still, wavering, counted, nothing, risky, 0).run(), 5)
    assert asked == ["open the failed ticket", "open the fail ticket"], asked   # no repeat question
    import pressure                                            # 30 changes a second, 2 answers a second
    for kind in ("still", "busy", "moves"):
        for agree in (0, 1):
            n, acts = await pressure.go(kind, agree)
            assert len(acts) == 1 and acts[0][2] and n <= 5, (kind, agree, n, acts)
    print("11 checks passed")


asyncio.run(check() if "--check" in sys.argv else main())
