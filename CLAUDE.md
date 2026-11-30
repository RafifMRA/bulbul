# Bulbul Semifinal Prototype: Tech Spec (CLAUDE.md)

## Goal
A working laptop prototype of Bulbul's core flow, recorded for the STACK 2026 semifinal video tonight (deadline 30 Nov 2026 23:59 WIB). It must really work against a real Google Calendar (demo account, synthetic events). No faked responses.

Bulbul is a voice-first AI second brain for ITB students juggling classes, part-time work and organisation roles. In the final product it is a talking sphere (ESP32-S3); tonight the laptop stands in for the sphere.

## Environment
- Windows, PowerShell. Folder: D:\bulbul
- Run everything with `.\.venv\Scripts\python.exe` (Python 3.12 venv already created).
- Dependencies already installed: google-genai, google-api-python-client, google-auth-oauthlib, sounddevice, numpy.
- `GEMINI_API_KEY` is set as a user environment variable (google-genai reads GOOGLE_API_KEY first if both are set). Never print, log or commit the key.
- `credentials.json` (OAuth Desktop client, Google Cloud project `bulbul`) is already in the folder.

## Constraints
- Single script `bulbul.py` is fine. Simple and robust over clever.
- All user-facing speech and the demo are in English (competition rule). Reply in the user's language if they switch.
- Never commit secrets. `.gitignore` must contain: `credentials.json`, `token.json`, `.env`, `.venv/`, `__pycache__/`, `*.wav`.
- Timezone: Asia/Jakarta, UTC+07:00, no DST. Use a fixed offset `datetime.timezone(timedelta(hours=7))` so it works on Windows without tzdata.
- Calendar timestamps from Google may end in `Z`; normalise before `datetime.fromisoformat`.

## Google OAuth
- Scope: `https://www.googleapis.com/auth/calendar.events` only.
- Use `InstalledAppFlow.from_client_secrets_file("credentials.json", SCOPES).run_local_server(port=0)`; cache to `token.json`; refresh when expired.
- First run opens a browser consent screen. The "Google hasn't verified this app" warning is expected in Testing mode.

## Models (configurable via env, with automatic fallbacks)
- Chat and tool calling: `BULBUL_MODEL`, default `gemini-3.8-flash`, fallbacks `gemini-3.6-flash`, `gemini-3.5-flash`, `gemini-3.5-flash-lite` (`gemini-2.5-flash` returns 404 "no longer available to new users"). Any API/network error (503 high demand, timeout, 429 per-model quota) rotates to the next model, each model tried at most once per turn; requests time out after 45 s, no SDK retries.
- Speech: `BULBUL_TTS_MODEL`, default `gemini-3.8-flash-tts`, fallbacks `gemini-3.8-flash-lite-tts`, `gemini-3.1-flash-tts-preview`. generateContent now rejects `speechConfig` (400), so TTS uses the Interactions API on `v1beta`: `client.interactions.create(model=..., input=..., response_modalities=["audio"], generation_config={"speech_config": [{"voice": VOICE}]})`; audio is `resp.output_audio.data`, base64 WAV (24 kHz mono 16-bit).
- Voice: `BULBUL_VOICE`, default `Charon`.
- If a model returns 404 / not found / not available on this tier, try the next fallback automatically and print which model is in use. The key is on the free tier (no billing).

## Tools exposed to Gemini
Use automatic function calling with typed Python callables and clear docstrings.
1. `list_events(start_iso: str, end_iso: str)`: events on the primary calendar overlapping the window. `singleEvents=True`, `orderBy="startTime"`. Return title, start, end, id. Handle all-day events and missing titles ("(no title)").
2. `find_clashes(start_iso: str, end_iso: str)`: events overlapping a proposed slot. Must be called before `create_event`.
3. `find_free_slots(date: str, duration_minutes: int, day_start_hour: int = 8, day_end_hour: int = 22)`: free gaps of at least the duration on that date (YYYY-MM-DD). Ignore all-day events.
4. `create_event(title: str, start_iso: str, end_iso: str, description: str = "")`: insert into primary calendar with timeZone Asia/Jakarta; description defaults to "Created by Bulbul". Return title, start, end, htmlLink.

Every tool prints a one-line log, e.g. `  [tool] find_clashes 2026-12-01T19:00+07:00 -> 2026-12-01T20:00+07:00 : 1 clash`. These logs are shown on camera as proof of real tool calls.

## System prompt (behaviour)
- Persona: Bulbul, a calm, warm, slightly witty personal assistant for a busy ITB student. Original persona, not an imitation of any fictional character.
- Give the model the current local weekday, date and time on every turn (prepend to each user message or rebuild config) so "tomorrow" and "next Thursday" resolve correctly.
- Never invent events. Answer schedule questions only from `list_events`.
- Before creating, always call `find_clashes`. If there is a clash, say what clashes and offer an alternative from `find_free_slots`. Create only after the user agrees.
- When creating, repeat back weekday, date and time.
- Replies are spoken: 1 to 3 short sentences, no lists, no markdown, no emoji.

## Modes
- Default: text in, text out. Build and test this first, then stop for the user to test.
- `--speak`: speak every reply via Gemini TTS, play with sounddevice. Style prompt: calm, warm, confident, natural pace.
- `--listen`: push-to-talk. Enter to start recording (16 kHz mono int16), Enter to stop; send as WAV bytes (`types.Part.from_bytes(data=..., mime_type="audio/wav")`) with a short instruction to answer the spoken request.
- `--nudge`: one-shot proactive check of the next 24 hours; if events exist, ask Gemini (no tools) for one short spoken heads-up about the most important upcoming item; print with label "Bulbul (proactive)"; speak if `--speak`. This simulates the scheduler and is labelled as manually triggered in the video.
- Catch errors (network, 429 quota, model not found) and print them without crashing the loop. Typing `exit` quits.

## Acceptance tests (run before recording)
Demo calendar seeded with: tomorrow 09:00-11:00 "Calculus lecture", 13:00-14:00 "Committee meeting", 18:30-20:00 "Part-time shift"; Wed 2 Dec 23:59 "Proposal deadline".
1. "What do I have tomorrow?" lists exactly the seeded events with correct times.
2. "Schedule a 1 hour study session tomorrow at 7 pm." mentions the clash with the shift and offers a free slot. Nothing created yet.
3. Accepting the offered slot creates the event; it appears in Google Calendar.
4. `--nudge` gives a heads-up about the nearest important event.
5. Same flows work with `--speak` and `--listen`.

## README (required by the competition before submission)
Setup steps, run commands, supported OS, what is real vs simulated (nudge trigger manual, laptop stands in for the sphere, synthetic calendar data), known limitations, third-party APIs (Gemini API, Google Calendar API), and material AI assistance (Claude by Anthropic for research, planning and coding assistance via Claude Code; the team reviewed and tested all code).

## Working rules
Think before coding, keep it as simple as possible, change only what is needed, and test against the acceptance tests until they pass. Commit after each working step.
