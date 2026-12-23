# Benchmarks

Measured on 23 December 2026. Time runs from the **last sound of the command** to the moment the
agent decides to act. Both versions use the same model (`gpt-6-luna`), prompt, screen, speech
recognition, open connections and retry rule. Only the order of work differs.

## Result

8 spoken commands, 6 rounds each, 48 runs per version:

| Version | Typical (median) | 9 in 10 under | Slowest | Under 1 s | Right in the end | Wrong first actions | Model calls per command |
|---|---|---|---|---|---|---|---|
| Normal: listen, think, act | 1003 ms | 1260 ms | 1514 ms | 22/48 | 48/48 | 0 | 1.0 |
| **Foresight (default)** | **614 ms** | **688 ms** | **883 ms** | **48/48** | **48/48** | **0** | **2.2** |
| Foresight, asks on every word | 573 ms | 707 ms | 1117 ms | 47/48 | 48/48 | 0 | 5.5 |
| Foresight, acts when 2 answers agree | 513 ms | 584 ms | 703 ms | 48/48 | 48/48 | 3 | 5.5 |
| Foresight `--bold`, acts on 1 answer | 304 ms | 583 ms | 661 ms | 48/48 | 48/48 | 6 | 5.5 |

**The default removes about 39% of the wait (389 ms) without changing the model.** An earlier run of
the same race the same afternoon gave 40%, with one default run over a second (1315 ms), so read this as
"almost always under a second", not "always". About half a
second of what is left is the silence we wait for, to be sure you have finished.

Slow requests were sent a second time: 18 extra requests over all 240 runs, not in the last column.

## Speed against mistakes

`--bold` is twice as fast as the default, and on three commands it acts *before* the last word
(up to half a second early). The price is 6 wrong first actions in 48 runs. All 6 were the same
sentence: "open the first ticket, no, the second one". It opened the first ticket, then corrected
itself. That is why it is not the default, and why it never acts early on typing, restart or delete.

## With a real voice and microphone

The table above uses recordings, so that every version hears the same thing. **Those recordings are
an AI clone of my voice, not me speaking.** So I also ran it live with my own voice and laptop
microphone, twice. Raw notes: `experiments/live_mic_run1.txt` and `live_mic_run2.txt`.

- 7 actions, all on the right button, decided in 504 to 955 ms, median 611 ms. These were timed to the
  decision only, before the 2-second press problem below was found, so the page may have changed later.
- 3 failures, each fixed afterwards:

| What happened | Fix |
|---|---|
| "failed ticket" was heard as "file ticket", and it did nothing | asks "Did you mean ...?" |
| repeating "restart the print service" cancelled it | asks again |
| "ah yes" was not taken as a yes | ignores filler words; unclear replies keep the question open |

The first fix was confirmed live in the second run. The other two were tested with recordings only.

## A screen that never stops changing

30 screen changes a second, a scripted model that takes 500 ms (`experiments/pressure.py`):

| Screen | Model calls | Acted after | Pressed |
|---|---|---|---|
| still | 1 | 519 ms | right control |
| another control changes 30 times a second | 1 | 520 ms | right control |
| the target moves while the model is thinking | 2 | 1034 ms | right control, in its new place |

The first version failed the second row completely: it restarted its question on every change and
never acted. This test found it.

## Misheard words

27 typed phrases, 4 tries each, run twice (`experiments/misheard.py`), such as "open the clothes ticket":

| Result | Of 216 |
|---|---|
| right control at once | 54 |
| offered the right control with "Did you mean ...?" | 65 |
| rightly did nothing (chatter) | 73 |
| offered a control it should not have, such as for "open the ticket" or "close the window" | 23 |
| pressed a wrong control | 1 |

The wrong press came in the second run: "open the closet ticket" (closed) opened the failed ticket.
The second run is saved in `experiments/misheard_run2.txt`.

## Two seconds the benchmark missed

Filming the demo showed that the page changed about 2 seconds *after* the agent had decided. The race
stops its clock at the decision, so it never saw this. Windows was trying to bring the window to the
front before each press, and gave up after exactly 2000 ms. Turning that off (`AutoSetFocus`):

| | From press to page change |
|---|---|
| before | 2063 to 2125 ms |
| after | 29 to 66 ms |

The live program now reports the time until the page changes.

## A mistake the benchmark missed

The race first used slightly different control names from the real page, and scored 48/48. On the real
page, "search for printer not working" sometimes *opened* the ticket with that name. Checking 20
phrases on the real names, 8 tries each (`experiments/rules_check.py`), showed two causes:

- The rules did not say that searching means the search field.
- Controls were numbered, and the model mixed up control 3 with ticket 482**3**. They have letters now.

| | Right | Wrong control |
|---|---|---|
| before | 149 of 160 | 8 |
| after, two runs | 311 of 320 | 0 (9 were "not sure") |

The race above now uses the real page's names.

## What we tried that did not work

- **Asking on every new word.** 41 ms faster, but 2.5 times the calls.
- **Giving Whisper the names on the screen as hints.** Better on commands, much worse on ordinary speech.
- **Rewording the prompt for misheard words.** No real gain on phrases that were not in the prompt.
- **Showing the heard words through Windows' accessibility interface.** One update held the agent up for 46 seconds.

## What these numbers do not show

- 8 short commands on one demo page, one speaker, one PC.
- The 6 rounds repeat the model calls, not the speech recognition: each clip was transcribed once and
  replayed, so the rounds are not 48 different recordings.
- The time in the main table ends when the agent decides. In the filmed runs the page changed
  49 to 213 ms after that (40 actions, median about 100 ms).
- Speech recognition shares the graphics card. With other programs using it, the same race gave
  1149 ms for the normal method and 747 ms for Foresight. Compare only within one run.

PC: Intel i7-13700HX, 32 GB, RTX 4060 Laptop 8 GB, Windows 11. Raw results: `experiments/final_results.json`.
