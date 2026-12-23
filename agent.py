"""Foresight core: Karan Singh's four concurrent loops, plus a rule for when to act.

observe / listen / infer / execute, latest_frame, intent, actions, valid and
stale come from his pseudocode. Parts marked ADDED are ours.

The outside world is passed in, so the same loops run on a simulated screen or
a real one:
  screen_stream()   async iterator of frames; a frame is {control id: label}
  audio_stream()    async iterator of (words so far, state); state is False while
                    speaking, "quiet" when the sound stops, "paused" at a short
                    pause, True when it is over
  model(frame, words)  -> (control id, text to type), or None for "not clear yet"
  run_cmd(id, ask, text)  does the action; ask=True means show a confirmation instead
  risky(label)      True when a mistake is expensive to undo
"""
import asyncio
from dataclasses import dataclass


@dataclass
class Command:
    target: str
    label: str     # what the control said when the model chose it
    words: str     # the words the model had heard
    final: bool    # were those the whole sentence?
    text: str = "" # what to type, for a field


class Agent:
    # ADDED: replies take ~1 s and words arrive faster than that. Cancelling on
    # every word would never finish a call, so a few overlap and the newest wins.
    MAX_IN_FLIGHT = 4

    def __init__(self, screen_stream, audio_stream, model, run_cmd, risky, agree=2, gap=0.0, every_word=None):
        """agree: how many replies in a row must name the same control before
        acting early. Lower is bolder. 0 = never act before the sentence ends.
        gap: least seconds between two questions to the model; saves calls.
        every_word: ask on every new word, or only when the sound stops? Acting
        early needs every word; otherwise those answers would be thrown away."""
        self.every_word = bool(agree) if every_word is None else every_word
        self.settled = False
        self.screen_stream, self.audio_stream = screen_stream, audio_stream
        self.model, self.run_cmd, self.risky, self.agree, self.gap = model, run_cmd, risky, agree, gap
        self.latest_frame, self.intent, self.finished, self.paused = None, "", False, False
        self.changed = asyncio.Event()
        self.actions = asyncio.Queue()
        self.running, self.calls, self.done_target = True, 0, None

    async def observe(self):
        async for frame in self.screen_stream():
            if frame != self.latest_frame:
                self.latest_frame = frame      # only the newest: no backlog
                self.changed.set()

    async def listen(self):
        async for words, finished in self.audio_stream():
            self.intent, self.finished, self.paused = words, finished is True, finished == "paused"
            self.settled = bool(finished)      # ADDED: the sound has stopped, for now at least
            self.changed.set()

    async def infer(self):
        flying, replies = [], {}
        newest = streak = seq = 0
        last, label, typed, asked, asked_at = None, None, "", None, -1e9
        clock = asyncio.get_running_loop()

        known = {}     # ADDED: (words, screen) -> its question, so the same one is never paid for twice

        async def call(n, frame, words):
            key = (words, tuple(frame.items()))
            if key not in known:
                self.calls += 1
                known[key] = asyncio.create_task(self.model(frame, words))
            replies[n] = (await asyncio.shield(known[key]), frame, words)

        try:
            while self.running:
                await self.changed.wait()
                self.changed.clear()
                for t in flying:
                    if t.done():
                        t.result()             # a failed call must not pass silently
                flying = [t for t in flying if not t.done()]
                for n in sorted(replies):
                    answer, frame, words = replies.pop(n)
                    target, text = answer or (None, "")
                    if n < newest:
                        continue               # an older question answered late
                    newest = n
                    streak = streak + 1 if target and target == last else int(bool(target))
                    last, label, typed = target, frame.get(target), text
                    # Same words as now, and nothing more to come?
                    final = self.finished and words == self.intent
                    # ADDED: a short pause is as good as a second opinion for a cheap action.
                    pause = self.paused and words == self.intent
                    if target and (final or (self.agree and (pause or streak >= self.agree))):
                        self.actions.put_nowait(Command(target, frame[target], words, final, text))
                    elif final:
                        self.actions.put_nowait(None)   # whole sentence, no control fits
                # Ask only when the words or the screen changed: idle costs nothing.
                # After our own press the screen changes by itself; only new words count then.
                seen = () if self.done_target else tuple((self.latest_frame or {}).items())
                now = (self.intent, seen)
                if asked and self.done_target:
                    asked = (asked[0], ())
                # ADDED, back pressure: a screen that never stops changing must not restart the
                # question for ever. If only the screen changed, let the answer come, and ask
                # again only if the control it chose is gone (or it found none).
                same_words = asked and asked[0] == self.intent
                still_there = last and (self.latest_frame or {}).get(last) == label
                if same_words and now != asked:
                    if flying:
                        continue
                    if still_there:
                        asked = now
                early = asked_at + self.gap - clock.time()
                if len(self.intent.split()) < 2 and not (self.paused or self.finished):
                    continue                   # one word is hardly ever a command: save the call
                if not (self.every_word or self.settled):
                    continue                   # still speaking: the answer would be out of date
                if self.intent and self.latest_frame and now != asked and early > 0 and not self.finished:
                    clock.call_later(early, self.changed.set)    # too soon: ask in a moment
                elif self.intent and self.latest_frame and now != asked:
                    asked, asked_at, seq = now, clock.time(), seq + 1
                    if len(flying) >= self.MAX_IN_FLIGHT:
                        flying.pop(0).cancel()
                    task = asyncio.create_task(call(seq, self.latest_frame, self.intent))
                    task.add_done_callback(lambda _: self.changed.set())  # wake on success or failure
                    flying.append(task)
                elif self.finished and not flying and newest == seq and seq:
                    # The full sentence was already answered before we knew it was over.
                    if still_there:
                        self.actions.put_nowait(Command(last, self.latest_frame[last], self.intent, True, typed))
                    else:
                        self.actions.put_nowait(None)
                elif self.paused and self.agree and not flying and newest == seq and still_there:
                    self.actions.put_nowait(Command(last, self.latest_frame[last], self.intent, False, typed))
        finally:
            for t in (*flying, *known.values()):
                t.cancel()

    def valid(self, cmd):
        """ADDED: recheck only the target, so a ticking clock cancels nothing."""
        return self.latest_frame.get(cmd.target) == cmd.label

    def stale(self, cmd):
        """The speaker went back on the words this command was based on."""
        return not self.intent.startswith(cmd.words)

    async def execute(self):
        while self.running:
            cmd = await self.actions.get()
            if cmd is None:
                self.running = False
            elif self.valid(cmd) and not self.stale(cmd):
                risky = self.risky(cmd.label)
                # ADDED: act early only when a mistake is cheap to undo.
                # Typing waits too: half a sentence is half the text.
                cheap = not risky and not cmd.text and not cmd.label.startswith("field")
                if (cmd.final or cheap) and cmd.target != self.done_target:
                    self.done_target = cmd.target
                    await self.run_cmd(cmd.target, ask=risky, text=cmd.text)
                if cmd.final:
                    self.running = False
            elif cmd.final:
                self.changed.set()             # the target moved: look again

    async def run(self):
        loops = [asyncio.create_task(f()) for f in (self.observe, self.listen, self.infer)]
        ex = asyncio.create_task(self.execute())
        try:
            # Same as gather(observe(), listen(), infer(), execute()), but stops
            # when execute() is finished and surfaces a crash in any loop.
            pending = {*loops, ex}
            while not ex.done():
                done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                for t in done:
                    t.result()
        finally:
            for t in (*loops, ex):
                t.cancel()
            await asyncio.gather(*loops, ex, return_exceptions=True)
