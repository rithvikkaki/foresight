"""Foresight live: speak, and it works the helpdesk window.

  python live.py                 listen to the microphone (Ctrl+C stops); asks the model
                                 when your voice stops, acts when the sentence is over
  python live.py --bold          act on the first guess, even mid-sentence, when it is cheap to undo
  python live.py --wav a.wav ..  play recordings through the same path, then stop
"""
import argparse
import asyncio
import json
import os
import subprocess
import time
import winreg
from pathlib import Path

import httpx
import numpy as np

from agent import Agent
from ears import CHUNK, RATE, Ears, play
from screen import Screen, find_window

HERE = Path(__file__).resolve().parent
TITLE = "Foresight Demo"
MODEL = "gpt-6-luna"
RULES = """You control a helpdesk screen by voice. You get the controls on screen, top to bottom,
and the words heard SO FAR; the speaker may not have finished, and words can be misheard.
Reply with only the id of the first control to use, or WAIT if the words so far do not yet
single out one control. People rarely use the exact name: choose the one control that fits
the meaning, such as "print service" for a print spooler. For a field, add what to type: id|text
To search, find or look up something, use the search field, not a button that has that name.
If the speaker corrects themselves, follow the correction.
If the words name no control here, reply WAIT."""


GUESS = """Speech recognition wrote down a finished voice command for a helpdesk screen, and no control
matched it, so one or two words were probably misheard. Say the words aloud in your head and
compare how they SOUND with the names of the controls (their states too, and abbreviations letter by
letter). Reply with only the id of the control the speaker most likely meant. Reply WAIT if it was
chatter, a greeting, a question, or a request for something this screen does not have."""


def speech_model(folder, name):
    """A copy in models/ if there is one; otherwise Whisper downloads it by name."""
    local = HERE / "models" / folder
    return str(local) if (local / "model.bin").exists() else name


def risky(label):
    return any(w in label for w in ("Restart", "Delete"))


def key(name):
    if os.environ.get(name):
        return os.environ[name]
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
        return winreg.QueryValueEx(k, name)[0]


class Brain:
    """One fast model. Three things keep it quick without changing the model:
    no hidden reasoning, connections that stay open, and a second try sent
    when the first is unusually slow (whichever answers first wins)."""
    SLOW = 0.75

    def __init__(self):
        self.http = httpx.AsyncClient(timeout=8, headers={"Authorization": f"Bearer {key('OPENAI_API_KEY')}"},
                                      limits=httpx.Limits(max_connections=100, keepalive_expiry=300))
        self.calls, self.tasks = 0, set()

    async def warm(self, frame):
        """Open the connections before the first command needs them."""
        await asyncio.gather(*(self.ask(frame, "hello") for _ in range(5)))

    async def _call(self, body, answer):
        """Give the answer as soon as it is written, then read the reply to its
        end: leaving early would close the connection."""
        self.calls += 1
        try:
            text = ""
            async with self.http.stream("POST", "https://api.openai.com/v1/responses", json=body) as r:
                if r.status_code != 200:
                    raise RuntimeError(f"HTTP {r.status_code}")
                async for line in r.aiter_lines():
                    if not line.startswith("data: {"):
                        continue
                    e = json.loads(line[6:])
                    if e["type"] == "response.output_text.delta":
                        text += e["delta"]
                    elif e["type"] == "response.output_text.done" and not answer.done():
                        answer.set_result(text.strip())
                    elif e["type"] in ("response.failed", "error"):
                        raise RuntimeError("the model reported a failure")
            if not answer.done():
                answer.set_result(text.strip())
        except httpx.TransportError as e:
            raise RuntimeError(type(e).__name__) from None

    async def ask(self, frame, words, rules=RULES, effort="none"):
        """(control id, text to type), or None when it is not clear yet."""
        controls = "\n".join(f"{n} {label}" for n, label in frame.items())
        body = {"model": MODEL, "store": False, "stream": True, "max_output_tokens": 400, "reasoning": {"effort": effort},
                "input": [{"role": "system", "content": rules},
                          {"role": "user", "content": f"Controls:\n{controls}\n\nWords: {words}"}]}
        answer, tries = asyncio.get_running_loop().create_future(), []
        for wait in (self.SLOW, 8):
            t = asyncio.create_task(self._call(body, answer))
            self.tasks.add(t)
            t.add_done_callback(lambda t: (self.tasks.discard(t), t.cancelled() or t.exception()))
            tries.append(t)
            until = time.perf_counter() + wait
            while not answer.done() and time.perf_counter() < until and not all(x.done() for x in tries):
                await asyncio.wait([answer, *(x for x in tries if not x.done())],
                                   timeout=until - time.perf_counter(), return_when=asyncio.FIRST_COMPLETED)
            if answer.done():
                break
        for x in tries:                              # a failed try is only a problem if nothing answered
            if x.done() and x.exception() and not answer.done():
                raise RuntimeError(f"The model did not answer ({x.exception()})")
        if not answer.done():
            raise RuntimeError("The model did not answer in time")
        target, _, typed = answer.result().partition("|")
        return (target.strip(), typed.strip()) if target.strip() in frame else None


class Page:
    """Serves the helpdesk page to this PC only, and tells it what is being heard."""
    def __init__(self, port):
        self.port, self.text, self.open = port, "Starting", set()

    async def start(self):
        self.server = await asyncio.start_server(self.serve, "127.0.0.1", self.port)

    async def serve(self, r, w):
        try:
            head = (await r.readuntil(b"\r\n\r\n")).decode("latin-1")
        except (asyncio.IncompleteReadError, ConnectionError):
            return w.close()                     # Chrome opens spare connections and drops them
        path = head.split(" ")[1]
        if f"\r\nhost: 127.0.0.1:{self.port}\r\n" not in head.lower():   # no other site may read this
            w.write(b"HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n")
        elif path == "/events":
            w.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nCache-Control: no-store\r\n\r\n")
            w.write(f"data: {self.text}\n\n".encode())
            self.open.add(w)
            return
        elif path == "/":
            w.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nConnection: close\r\n\r\n")
            w.write((HERE / "demo/helpdesk.html").read_bytes().replace(b"<title>Foresight Demo<", f"<title>{TITLE}<".encode()))
        else:
            w.write(b"HTTP/1.1 404 Not Found\r\nConnection: close\r\n\r\n")
        await w.drain()
        w.close()

    def show(self, text):
        self.text = text
        for w in [w for w in self.open if w.is_closing()]:
            self.open.discard(w)
        for w in self.open:
            w.write(f"data: {text}\n\n".encode())


def name(label):
    """'button "Devices"' as a person would say it."""
    return label.split('"')[1] if '"' in label else label


FILLERS = {"ah", "uh", "um", "oh", "hmm", "er", "ok", "okay", "well", "so", "please"}


def yes_or_no(words):
    """True, False, or None when it is something else. Any doubt beats a yes."""
    w = [x for x in words.split() if x not in FILLERS]
    if {*w} & {"no", "nope", "don't", "dont", "cancel", "stop", "wait"}:
        return False if len(w) <= 4 else None
    return True if w[:1] and w[0] in ("yes", "yeah", "yep", "confirm") else None


async def microphone(loop, started):
    """100 ms chunks from the default microphone. Nothing is saved."""
    import sounddevice as sd
    q = asyncio.Queue()
    with sd.InputStream(samplerate=RATE, channels=1, blocksize=CHUNK, dtype="float32",
                        callback=lambda d, *_: loop.call_soon_threadsafe(q.put_nowait, d[:, 0].copy())):
        started.set()
        while True:
            yield await q.get()


def open_page(url):
    if find_window(TITLE):
        return
    chrome = Path(os.environ["ProgramFiles"]) / "Google/Chrome/Application/chrome.exe"
    subprocess.Popen([str(chrome), f"--app={url}", f"--user-data-dir={HERE / os.environ.get('FORESIGHT_PROFILE', '.browser')}",
                      "--no-first-run", "--no-default-browser-check", "--force-renderer-accessibility",
                      # keep the page live while another window covers it
                      "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
                      "--disable-features=CalculateNativeWinOcclusion",
                      "--window-size=1000,640"])
    for _ in range(100):
        if find_window(TITLE):
            return
        time.sleep(0.1)
    raise RuntimeError("The helpdesk window did not open")


async def command(ears, chunks, screen, brain, page, agree, pending):
    """One spoken sentence. Returns a risky action waiting for a yes, or None."""
    async def hearing():
        async for words, state in ears.stream(chunks):
            page.show(f"Hearing: {words}")
            yield words, state
    listen = hearing

    if pending:
        words, state, rest = "", True, hearing()
        async for words, state in rest:
            if state and len([w for w in words.split() if w not in FILLERS]) > 1 and yes_or_no(words) is None:
                break                            # a new command: do not wait for its end
        target, label, typed = pending
        reply = yes_or_no(words)
        if reply is not None or not words:
            result = (await screen.press(target, label, typed) or "nothing changed on the page") if reply else "cancelled"
            print(f'  heard "{words}": {result}')
            page.show(f"Listening.  Last: {words} - {result}")
            return None

        # Neither yes nor no. A new command replaces the question; anything else leaves it open.
        # Saying the same command again simply asks again.
        async def listen():
            yield words, state
            async for more in rest:
                yield more

    calls, waiting, did, asking, results = brain.calls, [], [], [], []

    async def run_cmd(target, ask, text=""):
        label, at = agent.latest_frame[target], time.perf_counter()
        did.append([at, label])
        if ask:
            waiting.append((target, label, text))
            print(f'  {label} is risky. Say "yes" to go ahead, or "no".')
            asking.append(name(label))
        else:
            result = await screen.press(target, label, text)
            did[-1][0] = screen.changed_at or time.perf_counter()    # count until the page shows it
            results.append(result or "nothing changed on the page")
            print(f"  {label} -> {results[-1]}")

    agent = Agent(screen.stream, listen, brain.ask, run_cmd, risky, agree)
    await agent.run()
    if not did and not pending and len(agent.intent.split()) > 1:
        # Nothing matched: maybe a word was misheard. Guess, but let the speaker decide.
        page.show(f"Heard: {agent.intent} - thinking again")
        frame = agent.latest_frame
        guess = await brain.ask(frame, agent.intent, GUESS, "low")
        if guess:
            label = frame[guess[0]]
            waiting.append((guess[0], label, guess[1]))
            asking.append(f"Did you mean {name(label)}?")
            print(f'  Did you mean {label}? Say "yes" or "no".')
    for at, label in did:                           # only now do we know which word was the last
        ms = (at - ears.last_loud) * 1000
        print(f"  {label}: {abs(ms):.0f} ms {'after' if ms >= 0 else 'BEFORE'} your last word")
    print(f'  heard "{agent.intent}" | {brain.calls - calls} model calls' + ("" if did else " | no matching control, did nothing" if not asking else ""))
    if pending and not did and not waiting:
        waiting.append(pending)
        asking.append(name(pending[1]))
        print(f'  Still waiting: say "yes" or "no" to {pending[1]}.')
    if asking:
        page.show(f'{asking[0]}  Say "yes" or "no"')
    else:
        page.show(f"Listening.  Last: {agent.intent} - {results[-1] if results else 'no matching control'}")
    return waiting[0] if waiting else None


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("--bold", action="store_true")
    p.add_argument("--wav", nargs="+")
    a = p.parse_args()
    print("Starting...")
    page = Page(int(os.environ.get("FORESIGHT_PORT", 8765)))
    await page.start()
    await asyncio.to_thread(open_page, f"http://127.0.0.1:{page.port}/")
    screen, brain = Screen(TITLE), Brain()
    ears = Ears(speech_model("fast", "base.en"), speech_model("turbo", "turbo"))
    frame = {}
    for _ in range(50):
        frame = await screen.read()
        if frame:
            break
        await asyncio.sleep(0.1)
    if not frame:
        raise RuntimeError("The helpdesk page shows no controls")
    await brain.warm(frame)
    pending = None
    if a.wav:
        for w in a.wav:
            print(Path(w).name)
            pending = await command(ears, play(w, []), screen, brain, page, 1 if a.bold else 0, pending)
        return
    mic = microphone(asyncio.get_running_loop(), asyncio.Event())
    room = np.concatenate([await anext(mic) for _ in range(10)])
    ears.loud = max(0.004, 3 * float(np.sqrt(np.mean(room[RATE // 5:] ** 2))))
    page.show("Listening")
    print(f"Listening (room noise level {ears.loud / 3:.4f}). Try: open the failed ticket. Ctrl+C stops.")
    while True:
        try:
            pending = await command(ears, mic, screen, brain, page, 1 if a.bold else 0, pending)
        except RuntimeError as e:
            print(f"  problem: {e}")
            pending = None


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Stopped.")
