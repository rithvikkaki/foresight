"""Does the model still find the control when speech recognition got a word wrong,
and does it leave chatter alone? First the normal question; when that finds nothing, the
second one, whose answer is only ever offered as "did you mean ...?". 4 tries each."""
import asyncio
import statistics as st
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import live  # noqa: E402

FRAME = {"A": 'field "Search tickets"', "B": 'button "New ticket"', "C": 'button "Ticket 4821: Printer not working, Failed"',
         "D": 'button "Ticket 4822: VPN drops every hour, Open"', "E": 'button "Ticket 4823: Laptop overheating, Closed"',
         "F": 'button "Devices"', "G": 'button "Reports"', "H": 'button "Restart Print Spooler service"',
         "I": 'button "Restart VPN Gateway service"'}
CASES = [("open the file ticket", "C"), ("open the field ticket", "C"), ("open the fail ticket", "C"),
         ("open the clothes ticket", "E"), ("open the closet ticket", "E"), ("open the laptop overeating ticket", "E"),
         ("open the photo sticker no no the second one", "D"), ("show me the resorts", "G"), ("show me the devised", "F"),
         ("open the bpm ticket", "D"), ("open the vp and ticket", "D"), ("restart the prince pooler", "H"),
         ("restart the print service", "H"), ("open the failed ticket", "C"), ("open the first ticket no the second one", "D"),
         *((w, None) for w in ("hello hello", "yes", "what is the weather today", "thank you so much", "open the ticket",
                               "play some music", "i am watching a video", "please open", "restart the", "close the window",
                               "open the calendar", "send an email to ravi"))]


async def main():
    brain = live.Brain()
    await brain.warm(FRAME)
    took = []
    gate = asyncio.Semaphore(6)               # dozens at once slow each other down

    async def ask(words):
        async with gate:
            first = await brain.ask(FRAME, words)
            if first or len(words.split()) < 2:
                return first, None
            t = time.perf_counter()
            second = await brain.ask(FRAME, words, live.GUESS, "low")
            took.append((time.perf_counter() - t) * 1000)
            return None, second
    rounds = await asyncio.gather(*(asyncio.gather(*(ask(w) for w, _ in CASES)) for _ in range(4)))
    n = dict.fromkeys(("right at once", "offered right", "offered wrong", "pressed wrong", "nothing, rightly", "nothing, missed"), 0)
    for i, (w, gold) in enumerate(CASES):
        for r in rounds:
            first, second = r[i]
            if first:
                k = "right at once" if first[0] == gold else "pressed wrong"
            elif second:
                k = "offered right" if second[0] == gold else "offered wrong"
            else:
                k = "nothing, missed" if gold else "nothing, rightly"
            n[k] += 1
        got = [("pressed " + a[0]) if a else ("offered " + b[0]) if b else "-" for a, b in (r[i] for r in rounds)]
        print(f"  {w!r:48} want {gold or '-':3} {got}")
    print(n, f"of {4 * len(CASES)}; second question median {st.median(took):.0f} ms")


asyncio.run(main())
