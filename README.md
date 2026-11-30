# Bulbul: semifinal prototype

Bulbul is a voice-first AI second brain for ITB students juggling classes, part-time work and organisation roles. In the final product Bulbul is a talking sphere (ESP32-S3). In this prototype a laptop stands in for the sphere and runs the same core flow: you ask about your schedule or ask it to plan something, and Bulbul checks and updates a real Google Calendar.

## Supported OS

Windows 10/11 with PowerShell, Python 3.12. It needs a microphone for `--listen` and speakers for `--speak`. The code is plain Python and should also run on macOS/Linux (activate the venv the usual way), but we only tested it on Windows.

## Setup

1. Create a venv and install the dependencies:
   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install google-genai google-api-python-client google-auth-oauthlib sounddevice numpy
   ```
2. Get a Gemini API key from Google AI Studio (the free tier works) and set it as a user environment variable named `GEMINI_API_KEY`.
3. In Google Cloud, enable the Google Calendar API, create an OAuth client of type **Desktop app**, download it as `credentials.json` into this folder, and add your Google account as a test user.
4. On the first run a browser opens for consent. The "Google hasn't verified this app" warning is expected in Testing mode. The token is cached in `token.json`.

`credentials.json`, `token.json` and `.env` are git-ignored. Never commit them.

## Run

```powershell
.\.venv\Scripts\python.exe bulbul.py                    # text in, text out
.\.venv\Scripts\python.exe bulbul.py --speak            # also speaks every reply
.\.venv\Scripts\python.exe bulbul.py --listen --speak   # push-to-talk: Enter to start, Enter to stop
.\.venv\Scripts\python.exe bulbul.py --nudge --speak    # one-shot proactive heads-up for the next 24 h
```

Type `exit` to quit. With `--listen` you can still type a message instead of pressing Enter.

Example requests: "What do I have tomorrow?", "Schedule a 1 hour study session tomorrow at 7 pm."

Optional environment variables: `BULBUL_MODEL` (chat model, default `gemini-3.8-flash`), `BULBUL_TTS_MODEL` (default `gemini-3.8-flash-tts`), `BULBUL_VOICE` (default `Charon`).

## What is real and what is simulated

Real:
- Every calendar answer comes from live Google Calendar API calls. Each tool call prints a `[tool] ...` line on screen (list events, find clashes, find free slots, create event).
- Events Bulbul creates appear in Google Calendar.
- Speech recognition and speech output come from the Gemini API.

Simulated:
- **The laptop stands in for the sphere.** The ESP32-S3 hardware isn't part of this prototype.
- **The proactive nudge is triggered by hand** with `--nudge`. In the product a scheduler would trigger it.
- **The calendar data is synthetic,** in a demo Google account (for example a seeded calculus lecture, committee meeting, part-time shift and proposal deadline).

## Known limitations

- **Free-tier Gemini models are often overloaded (503) or rate-limited (429).** Bulbul then switches to the next model in its list (for chat: `gemini-3.8-flash` → `gemini-3.6-flash` → `gemini-3.5-flash` → `gemini-3.5-flash-lite`). This adds a delay and shows a "switching" line on screen.
- **Push-to-talk only.** There's no wake word and no continuous listening.
- **Primary calendar only, in Asia/Jakarta time (UTC+07:00).** All-day events are ignored when finding clashes and free slots.
- **No delete or edit** of existing events.
- **One process, one session.** Conversation memory is lost when the program exits.

## Third-party APIs

- Gemini API (Google): chat, tool calling, audio understanding, text-to-speech
- Google Calendar API (Google)

## AI assistance

We used Claude by Anthropic for research, planning and coding assistance (via Claude Code). The team reviewed and tested all code.
