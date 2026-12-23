# Foresight

A voice agent that works a helpdesk screen and usually acts within a second of your last word.
Built for the Scogo AI internship challenge.

- [ARCHITECTURE.md](ARCHITECTURE.md): how it works, and answers to the four questions in the post
- [BENCHMARKS.md](BENCHMARKS.md): measured against the normal listen-think-act loop, including the failures

## Set up

Needs Windows 11, Python 3.12, Google Chrome, a microphone, an NVIDIA graphics card
(tested on an RTX 4060 with 8 GB) and an OpenAI API key.

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
setx OPENAI_API_KEY "your key"
```

The first start downloads two Whisper speech models, about 1.8 GB.

## Run

```powershell
.venv\Scripts\python.exe live.py
```

Wait until the blue bar says "Listening", then try:

- "Open the failed ticket"
- "Open the first ticket, no, the second one"
- "Assign this ticket to me"
- "Restart the print service", then "yes"

`--bold` acts before you finish speaking when a mistake is easy to undo. Ctrl+C stops.
The helpdesk page is a demo: nothing on your PC is really restarted or deleted.

## Test

```powershell
.venv\Scripts\python.exe experiments\bench_loops.py --check
.venv\Scripts\python.exe experiments\bench_loops.py --voice
.venv\Scripts\python.exe experiments\out_of_sight.py --wav my_command.wav
```

The first needs no network. The second is the benchmark. The third runs the real window on a
hidden desktop, so it does not cover your screen. Record any command yourself for it, such as
"show me the devices tab".

The benchmark replays the word timings in `recordings/traces.json`. The voice clips they came from
are left out, because they are a clone of my own voice.

## Privacy

Sound is processed on your PC and not saved. The words heard and the names of the controls on the
demo page are sent to OpenAI.
