"""How often does the model choose the right control on the real page's labels?
8 tries each, with a ticket open."""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import live  # noqa: E402

LABELS = ['field "Search tickets"', 'button "New ticket"', 'button "Ticket 4821: Printer not working, Failed"',
          'button "Ticket 4822: VPN drops every hour, Open"', 'button "Ticket 4823: Laptop overheating, Closed"',
          'button "Assign to me"', 'button "Delete ticket"', 'button "Devices"', 'button "Reports"',
          'button "Restart Print Spooler service"', 'button "Restart VPN Gateway service"']
FRAME = {chr(65 + i): x for i, x in enumerate(LABELS)}
CASES = [("search for printer not working", "A"), ("search for the printer not working", "A"), ("find laptop overheating", "A"),
         ("look up vpn", "A"), ("search vpn drops every hour", "A"), ("search for failed", "A"),
         ("open the printer not working ticket", "C"), ("open the failed ticket", "C"), ("show me the laptop ticket", "E"),
         ("open the first ticket no the second one", "D"), ("open the vpn ticket and check it", "D"),
         ("create a new ticket for ravi", "B"), ("assign this ticket to me", "F"), ("delete this ticket", "G"),
         ("show me the devices tab", "H"), ("go to reports", "I"), ("restart the print service", "J"),
         ("restart the vpn", "K"), ("open the ticket", None), ("what is the weather today", None)]
TRY = {"now": live.RULES}               # add a candidate here to compare


async def main():
    brain, gate = live.Brain(), asyncio.Semaphore(6)
    await brain.warm(FRAME)

    async def ask(words, rules):
        async with gate:
            a = await brain.ask(FRAME, words, rules)
            return a or (None, "")
    for name, rules in TRY.items():
        bad = 0
        got = await asyncio.gather(*(asyncio.gather(*(ask(w, rules) for _ in range(8))) for w, _ in CASES))
        for (w, gold), g in zip(CASES, got):
            miss = [x for x in g if x[0] != gold or (gold == "A" and not x[1])]
            bad += len(miss)
            if miss:
                print(f"   {w!r} should be {gold}: {len(miss)} of 8 wrong, {miss[:3]}")
        print(f"{name}: {8 * len(CASES) - bad} of {8 * len(CASES)} right", flush=True)


asyncio.run(main())
