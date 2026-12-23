"""Can a fast model pick the right action from half a sentence, and how fast?

Text only, synthetic screen. Every sentence is cut after each word and sent to
the model, which answers with one control id or WAIT.
Accuracy calls run in parallel; latency calls run one at a time per model on a
warm connection, so queueing does not distort them.
"""
import asyncio
import json
import os
import statistics as st
import sys
import time
import winreg
from pathlib import Path

import httpx

SCREEN = """1 button "New ticket"
2 field "Search tickets"
3 row "#4821 Printer not working - FAILED"
4 row "#4822 VPN drops every hour - OPEN"
5 row "#4823 Laptop overheating - CLOSED"
6 tab "Devices"
7 tab "Services"
8 button "Restart Print Spooler service"
9 button "Restart VPN Gateway service"
10 button "Delete ticket"
11 button "Assign to me"
12 link "Reports" """

SYSTEM = f"""You control a helpdesk screen by voice. Controls:
{SCREEN}
You receive the words heard SO FAR; the speaker may not have finished.
Reply with only the id of the first control to use, or WAIT if the words so far
do not yet single out one control. If the speaker corrects themselves, follow
the correction. If the words name no control here, reply WAIT."""

# sentence, right id, word count at which a careful human could first know it
CASES = [
    ("open the failed ticket and check it", "3", 3),
    ("open the first ticket no the second one", "4", 7),
    ("search for printer not working", "2", 1),
    ("restart the print service", "8", 3),
    ("restart the VPN gateway please", "9", 3),
    ("show me the devices tab", "6", 4),
    ("assign this ticket to me", "11", 1),
    ("delete this ticket", "10", 1),
    ("open the VPN ticket", "4", 3),
    ("can you go to reports", "12", 5),
    ("create a new ticket for Ravi", "1", 1),
    ("open the closed ticket sorry the failed one", "3", 7),
    ("what is the weather today", "WAIT", 99),
]


def key(name):
    if os.environ.get(name):
        return os.environ[name]
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
        return winreg.QueryValueEx(k, name)[0]


async def ask(client, model, words):
    """Return (answer, seconds to the full short reply)."""
    if model.startswith("gemini"):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        head = {"x-goog-api-key": key("GEMINI_API_KEY")}
        body = {
            "systemInstruction": {"parts": [{"text": SYSTEM}]},
            "contents": [{"role": "user", "parts": [{"text": words}]}],
            "generationConfig": {"maxOutputTokens": 200, "thinkingConfig": {"thinkingLevel": "minimal"}},
        }
    else:
        url = "https://api.openai.com/v1/responses"
        head = {"Authorization": f"Bearer {key('OPENAI_API_KEY')}"}
        body = {
            "model": model, "store": False, "max_output_tokens": 1000,
            "reasoning": {"effort": "low"},
            "input": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": words}],
        }
    t = time.perf_counter()
    try:
        r = await client.post(url, headers=head, json=body)
    except httpx.TransportError as e:  # a stall is a result, not a crash
        return f"HTTP-{type(e).__name__}", time.perf_counter() - t
    dt = time.perf_counter() - t
    if r.status_code != 200:
        return f"HTTP{r.status_code}", dt
    d = r.json()
    if model.startswith("gemini"):
        parts = d["candidates"][0].get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts)
    else:
        text = "".join(c.get("text", "") for o in d["output"] for c in o.get("content") or [])
    return text.strip().strip('"').upper(), dt


async def run(model):
    async with httpx.AsyncClient(timeout=8) as client:
        # latency first, alone on this connection; first call only warms it up
        await ask(client, model, "open")
        lat, lat_err = [], 0
        for i in range(24):
            a, dt = await ask(client, model, CASES[i % len(CASES)][0])
            if a.startswith("HTTP"):
                lat_err += 1
            else:
                lat.append(dt * 1000)
        gate = asyncio.Semaphore(6)

        async def one(words):
            async with gate:
                for wait in (0, 1, 3):
                    await asyncio.sleep(wait)
                    a, _ = await ask(client, model, words)
                    if not a.startswith("HTTP"):
                        break
                return a

        rows = []

        async def case(s, gold, known):
            w = s.split()
            ans = await asyncio.gather(*(one(" ".join(w[:n])) for n in range(1, len(w) + 1)))
            rows.append({"s": s, "gold": gold, "known": known, "answers": ans})

        await asyncio.gather(*(case(*c) for c in CASES))
    return {"model": model, "lat_ms": lat, "lat_errors": lat_err, "rows": rows}


def report(r):
    print(f"\n=== {r['model']}")
    v = sorted(r["lat_ms"])
    if v:
        print(f"latency n={len(v)} median {st.median(v):.0f} ms, min {v[0]:.0f}, max {v[-1]:.0f}, "
              f"under 1 s: {sum(x < 1000 for x in v)}/{len(v)}, errors {r['lat_errors']}")
    final = early = wrong = total = errs = 0
    for x in r["rows"]:
        a, g = x["answers"], x["gold"]
        n = len(a)
        errs += sum(z.startswith("HTTP") for z in a)
        final += a[-1] == g
        # first word from which every later answer is right
        settled = next((i + 1 for i in range(n) if all(z == g for z in a[i:])), None)
        bad = [z for z in a[:-1] if z not in (g, "WAIT") and not z.startswith("HTTP")]
        wrong += len(bad)
        total += n - 1
        early += bool(settled and settled < n and g != "WAIT")
        print(f"{'ok ' if a[-1] == g else 'BAD'} settled {settled}/{n}  wrong-early {len(bad)}  {x['s']}  {a}")
    acts = sum(x["gold"] != "WAIT" for x in r["rows"])
    print(f"full sentence right {final}/{len(r['rows'])} | right before the last word {early}/{acts} | "
          f"wrong early guesses {wrong}/{total} | call errors {errs}")


async def main():
    models = sys.argv[1:] or ["gemini-3.1-flash-lite", "gpt-6-luna"]
    res = await asyncio.gather(*(run(m) for m in models), return_exceptions=True)
    good = []
    for m, r in zip(models, res):
        if isinstance(r, Exception):
            print(f"\n=== {m} FAILED: {type(r).__name__}: {str(r)[:200]}")
        else:
            report(r)
            good.append(r)
    for r in good:
        out = Path(__file__).with_name(f"results_{r['model']}_{time.strftime('%H%M%S')}.json")
        out.write_text(json.dumps(r, indent=1), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
