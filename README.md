# Bulbul: semifinal prototype

Bulbul is a voice-first AI second brain for ITB students who juggle classes, part-time work and organisation roles. The final product is a talking sphere (ESP32-S3). In this prototype a laptop plays the sphere: you talk or type, and Bulbul reads and writes your real Google Calendar.

## Features

- **Schedule questions.** Ask "What do I have tomorrow?" and Bulbul answers from your calendar with each event's start time. It never invents events.
- **Planning without clashes.** Ask Bulbul to schedule something and it checks the slot first. If the slot clashes, Bulbul names the clash and offers the free slot closest to the time you asked for. It books the event only after you agree, with an optional location, and repeats back the weekday, date and time.
- **Honest limits.** If you ask for something it can't do, such as inviting people, Bulbul says so and does the rest. It won't do your assignments. It offers to block time, find a free slot or suggest a first step.
- **Memory.** Tell Bulbul a fact about yourself ("I work as a barista near Dago") and it saves it. Ask later, even after a restart, and it looks the fact up.
- **Tasks.** Bulbul keeps a to-do list with optional deadlines. You add tasks, ask what's left, and say when you finish one.
- **Session journal.** When you quit, Bulbul writes a one- or two-sentence summary of the session to a dated journal file.
- **Voice.** `--listen` records push-to-talk audio and transcribes it, and the screen shows `You (heard): ...` before Bulbul answers. `--speak` reads every reply aloud with a Gemini voice. If every Gemini voice model fails (busy or out of quota), Bulbul switches to an offline Windows voice through pyttsx3 for five minutes, so it keeps talking without network or quota.
- **Model fallback that keeps the conversation.** When a chat model fails, Bulbul moves to the next one and hands it the conversation so far. If the failed attempt had already created an event or saved a task, Bulbul tells the next model, which confirms the action and doesn't repeat it.
- **Automatic heads-up.** While Bulbul runs, it checks your calendar and tasks every minute. When an event starts or a task falls due within 30 minutes, Bulbul tells you on its own, once per item, with the time left. The UI's heads-up button and `--nudge` give a manual summary of the next 24 hours.
- **Desktop UI.** `bulbul_ui.py` opens a full-screen window with an animated sphere that shows when Bulbul listens, thinks and speaks.
- **Visible tool calls.** Every calendar action prints a `[tool] ...` line, so you can see Bulbul call the real API.

## Supported OS

Windows 10/11 with PowerShell and Python 3.12. `--listen` needs a microphone and `--speak` needs speakers. The code is plain Python and should run on macOS and Linux too, but we tested it on Windows only.

## Setup

1. Install with one line in PowerShell (needs Python 3.12). It downloads Bulbul into a `bulbul` folder, creates a venv, installs the dependencies, asks you to paste your Gemini API key (step 2), and copies your Google OAuth file (step 3) in as `credentials.json`. It offers the newest `client_secret_*.json` from your Downloads folder, or you drag the file into the window. Do steps 2 and 3 first to finish in one go:
   ```powershell
   irm https://raw.githubusercontent.com/RafifMRA/bulbul/main/install.ps1 | iex
   ```
   To do it by hand instead: `py -3.12 -m venv .venv`, then `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`.
2. Get a Gemini API key from Google AI Studio (the free tier works) and set it as the user environment variable `GEMINI_API_KEY`.
3. In Google Cloud, enable the Google Calendar API, create an OAuth client of type **Desktop app**, save it as `credentials.json` in this folder, and add your Google account as a test user.
4. On the first run your browser opens a consent screen. Expect the warning "Google hasn't verified this app" in Testing mode. Bulbul saves the token to `token.json`.

Git ignores `credentials.json`, `token.json` and `.env`. Keep them out of commits.

## Run

The desktop window plays the sphere. Bulbul's sphere sits centre stage, with the same point-and-line mesh, rotation, breathing and pulse as in our video: teal when ready, red while it listens, amber while it thinks, violet while it speaks. It pulses with your voice while you talk and with its own voice while it answers. Bulbul's replies appear under it as large captions, and a side rail shows the whole conversation with every `[tool]` call. Below the sphere you get Talk to Bulbul, What's next?, a voice switch and a text box:

```powershell
.\.venv\Scripts\python.exe bulbul_ui.py --speak         # desktop UI, spoken replies on
```

Click the mic, talk, and click it again to send. Close the window to end the session, and Bulbul writes the day's journal line.

The terminal version runs the same assistant:

```powershell
.\.venv\Scripts\python.exe bulbul.py                    # type in, text out
.\.venv\Scripts\python.exe bulbul.py --speak            # also speak every reply
.\.venv\Scripts\python.exe bulbul.py --listen --speak   # Enter to start talking, Enter to stop
.\.venv\Scripts\python.exe bulbul.py --nudge --speak    # one-shot summary of the next 24 hours, then exit
```

Type `exit` to quit. In `--listen` mode you can still type a message instead of pressing Enter.

## Local memory

Bulbul keeps memory on your laptop as plain Markdown in the `memory` folder, which git ignores:

- `memory\profile.md`: facts you told Bulbul, one dated bullet each
- `memory\tasks.md`: your tasks as Markdown checkboxes, with deadlines
- `memory\journal\YYYY-MM-DD.md`: one summary line per session

You can open, edit or delete these files yourself. Delete the folder to make Bulbul forget everything.

Optional environment variables: `BULBUL_MODEL` sets the chat model (default `gemini-3.8-flash`), `BULBUL_TTS_MODEL` the speech model (default `gemini-3.8-flash-tts`), `BULBUL_VOICE` the Gemini voice (default `Charon`), and `BULBUL_OFFLINE_VOICE` part of the offline voice's name (default `David`). `BULBUL_NUDGE_EVERY` sets the seconds between automatic checks (default 60) and `BULBUL_NUDGE_LEAD` how many minutes ahead count as coming up (default 30).

To demo the automatic heads-up, ask Bulbul to schedule something 15 minutes from now. Within a minute Bulbul announces it.

## What is real and what is simulated

Real:
- Calendar answers come from live Google Calendar API calls, and events Bulbul creates show up in Google Calendar.
- The Gemini API handles chat, tool calling, transcription and speech. The offline fallback voice is the Windows speech engine.

Simulated:
- **The laptop stands in for the sphere.** This prototype has no ESP32-S3 hardware.
- **The scheduler runs inside the app on the laptop.** Heads-ups happen only while `bulbul_ui.py` or `bulbul.py` is open. The sphere would run the same check around the clock.
- **The calendar data is synthetic.** We use a demo Google account seeded with a calculus lecture, a committee meeting, a part-time shift and a proposal deadline.

## Known limitations

Bulbul can't:
- invite people, or add guests or video-call links to events
- set a reminder at a time you choose (heads-ups use one fixed lead time, 30 minutes by default)
- give heads-ups while the app is closed, or send phone notifications
- remember which heads-ups it gave after a restart (it may repeat one)
- create recurring events
- edit, move or delete existing events
- read or write any calendar except your primary one
- use a time zone other than Asia/Jakarta (UTC+07:00)
- consider all-day events when it checks clashes and free slots (it ignores them)
- put tasks on your calendar (tasks live in `memory\tasks.md` only)
- edit or delete a saved fact or task by voice (edit the Markdown files instead)
- find a fact by meaning: `recall` matches keywords, so "Where do I work?" finds "barista" only through a shared word or because Bulbul gets the full list when nothing matches
- encrypt or sync your memory (it stays as plain files on one laptop)
- listen for a wake word or listen continuously (push-to-talk only)
- write your assignments, homework or exam answers (by design)

Other limits:
- **The free Gemini tier is tight.** Models return 503 when busy and 429 past their quota: `gemini-3.5-flash-lite` allows 15 requests per minute, and `gemini-3.8-flash-tts` allows 10 requests per day. Bulbul switches to the next model and prints a line when it does, which adds a delay. Set `BULBUL_MODEL` and `BULBUL_TTS_MODEL` to a working model to skip the switching.
- **Noise can reach transcription.** Bulbul skips transcription when the recording holds silence or quiet room noise. Loud background sounds still go through and can produce an odd transcript, which you see on screen as `You (heard): ...`.

## Next

- Notes folder search: let Bulbul search a folder of your own notes to answer questions

## Third-party APIs

- Gemini API (Google): chat, tool calling, transcription, text-to-speech
- Google Calendar API (Google)

The UI bundles the Space Grotesk and IBM Plex Mono typefaces (SIL Open Font License, see the `OFL-*.txt` files in `assets/fonts`) and loads them for the app only, so you install nothing.

## AI assistance

The team used Claude by Anthropic for research, planning and coding (via Claude Code). The team reviewed and tested all code.
