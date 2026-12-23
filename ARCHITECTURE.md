# Architecture

Foresight works a helpdesk window by voice. It gets the answer ready before you have
finished being silent, then checks that the answer still fits the screen before acting.

The model is the same one the normal method uses. The speed comes from *when* it is asked.

## The four loops

These are the four loops from the challenge post, with the same names (`agent.py`).

```
 microphone ──> listen()  ──> intent ────────┐
                                             ├──> infer() ──> actions ──> execute() ──> screen
 window ──────> observe() ──> latest_frame ──┘                              │
                    ▲                                                       │
                    └───────────── check valid() and stale() ───────────────┘
```

| Loop | What it does |
|---|---|
| `observe` | Reads the window's controls every 150 ms. Keeps only the newest: `latest_frame`. |
| `listen` | Turns sound into "words so far", and says whether you are speaking, quiet, pausing or finished. |
| `infer` | Asks the model which control to use. |
| `execute` | Checks the answer against the screen as it is now, then presses. |

What we added to the pseudocode is marked `ADDED` in the code.

## Where the time goes

The normal method waits for the sentence to end, *then* asks the model:

```
normal     you stop ── wait 0.5 s to be sure ── ask model ~0.5 s ── act
Foresight  you stop ── wait 0.5 s to be sure ── act
                    └─ ask model ~0.5 s ─────┘
```

Both must wait about half a second to know the sentence is over. Foresight uses that wait.

## The four questions in the challenge

### 1. The screen gives 30 pictures a second, the model answers 2 a second
Nothing is queued. `latest_frame` is overwritten, so a question always carries the newest screen.

The hard part was the opposite case. If a new picture replaces the question in progress, a
screen that never stops changing means no question is ever answered. Our first version had this
bug and never acted. Now, if only the screen changed, the answer in progress is allowed to
finish. It is asked again only if the chosen control has gone.

### 2. The screen changes just before the press
Two guards. `valid()` checks that the chosen control still exists with the same label. Then
`screen.py` reads the window once more, immediately before pressing. If the control moved, the
model is asked again. Only the *target* is checked, so a ticking clock cancels nothing.

Controls are pressed by identity, not by position on the screen, so moving a button cannot make
us press its neighbour. After each press the page must show a reaction, or it is reported as failed.

### 3. The speaker changes their mind mid-sentence
"Open the first ticket, no, the second one." `stale()` drops any answer whose words are no longer
the start of what was said. The newest question wins, even if an older answer arrives later.

### 4. Staying aware without burning credits
- Silence costs nothing: loudness is checked on the PC, and no model is called.
- Speech is turned into text on the PC, by Whisper.
- The screen is sent as a short list of names, not as a picture.
- The model is asked when your voice stops, not on every word.
- The same words on the same screen are never asked twice.

## When a mistake is expensive

| Action | Example | Rule |
|---|---|---|
| Easy to undo | open a ticket | acts when the sentence ends (`--bold`: may act earlier) |
| Typing | search | always waits for the whole sentence |
| Hard to undo | restart, delete | asks first, and acts only on a "yes" |
| Not sure what you said | "open the file ticket" | asks "Did you mean ...?" and acts only on a "yes" |

## Hearing

Whisper cannot stream, so the sentence so far is transcribed again about every 200 ms by a small
fast model (`base.en`). When you stop, a more accurate one (`large-v3-turbo`) hears the whole
sentence again, during the wait we need anyway. If it disagrees, the model is asked again.

## Seeing and pressing

`screen.py` uses Windows UI Automation, the interface screen readers use. Reading takes about
20 ms and does not move your mouse. It is locked to one window title, and to the page inside it.
Windows normally tries to bring a window to the front before pressing in it, which cost 2 seconds a
press when it could not. That is turned off, so the agent also never takes over the window you are using.

## Keeping the same model fast

No hidden reasoning, streamed answers, connections kept open, and a second request if the first
has not answered in 0.75 s. The normal method in our benchmark gets all of these too.

## Limits

- Parts of a real desktop have no accessible names. Those would need screenshots, which are slower.
- One command is one action. It does not plan several steps.
- "Risky" is decided by the words Restart and Delete in the label. A real product needs a proper list.
- Windows only.
