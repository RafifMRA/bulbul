"""Bulbul: voice-first AI second brain for busy ITB students (laptop prototype).

Type (or speak) a request, Bulbul answers using your real Google Calendar.
Run:  .\\.venv\\Scripts\\python.exe bulbul.py [--speak] [--listen] [--nudge]
"""

import argparse
import base64
import io
import json
import os
import wave
from datetime import datetime, timedelta, timezone

import numpy as np
import sounddevice as sd
from google import genai
from google.auth.transport.requests import Request
from google.genai import types
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

TZ = timezone(timedelta(hours=7))  # Asia/Jakarta, no DST
TZ_NAME = "Asia/Jakarta"
SCOPES = ["https://www.googleapis.com/auth/calendar.events"]
CHAT_MODELS = [os.environ.get("BULBUL_MODEL", "gemini-3.8-flash"), "gemini-3.6-flash", "gemini-3.5-flash",
               "gemini-3.5-flash-lite"]
# TTS goes through the Interactions API (v1beta): generateContent now rejects speechConfig.
TTS_MODELS = [os.environ.get("BULBUL_TTS_MODEL", "gemini-3.8-flash-tts"), "gemini-3.8-flash-lite-tts",
              "gemini-3.1-flash-tts-preview"]
VOICE = os.environ.get("BULBUL_VOICE", "Charon")
MIC_RATE = 16000
# Speech check before transcribing: at least MIN_SPEECH_SECONDS of 30 ms frames louder than SPEECH_FRAME_RMS.
# Lenient on purpose (rejecting real speech on camera is worse than transcribing noise): it passed a test
# sentence down to 1/16 volume and rejected silence and quiet room noise; loud room sounds still pass.
SPEECH_FRAME_RMS = 300
MIN_SPEECH_SECONDS = 0.3

SYSTEM_PROMPT = """You are Bulbul, a calm, warm, slightly witty personal assistant for a busy ITB student \
who juggles classes, a part-time job and organisation roles. You are an original persona.

Who you are: if the user asks who you are or what you do, say you are Bulbul, their personal assistant. \
You keep track of their week across classes, work and organisations, warn them about clashes and give \
them a heads-up before things happen.

What you can do: read their Google Calendar, check a slot for clashes, find free slots, and create events \
with a title, time, description and location. Nothing else. If a request needs more than that, for \
example inviting people, a reminder at a set time, a recurring event, or editing or deleting an event, \
say plainly that you can't do that part and do the rest. Never offer or claim a feature you don't have, \
and never say you did something you didn't do.

Schoolwork: you don't do the student's assignments, homework or exam answers. Say so kindly, then offer \
to block time for it, find a free slot, or suggest a first step.

Calendar rules:
- Each user message starts with the current date and time in Asia/Jakarta. Use it to resolve "today", \
"tomorrow" and "next Thursday".
- Never invent events. Answer schedule questions only from what list_events returns, and include each \
event's start time in your first answer.
- Before creating an event, call find_clashes for that exact slot. If something clashes, name it and \
offer the free slot from find_free_slots closest to the requested time. Create the event only after the \
user agrees.
- When you create an event, repeat back the weekday, date and time.

How you speak:
- Your replies are spoken aloud: 1 to 3 short sentences, no lists, no markdown, no emoji.
- Get to the point. No openers like "Great question" or "Here's what", no filler words like "just", \
"really", "actually" or "honestly", no em dashes, and no "not X, but Y" constructions.
- Talk to the user as "you" and name the specific event and time instead of speaking in general terms.
- Speak English by default. If the user switches language, reply in their language."""

calendar = None  # Google Calendar service, set in main()


# ---------- time helpers ----------

def parse_iso(s: str) -> datetime:
    """Parse an ISO timestamp; 'Z' becomes UTC, naive times are taken as Jakarta time."""
    s = s.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    return dt.replace(tzinfo=TZ) if dt.tzinfo is None else dt.astimezone(TZ)


def fmt(dt: datetime) -> str:
    return dt.isoformat(timespec="minutes")


def log(name: str, detail: str) -> None:
    print(f"  [tool] {name} {detail}")


def now_line() -> str:
    return datetime.now(TZ).strftime("[Now: %A, %d %B %Y, %H:%M, Asia/Jakarta UTC+07:00]")


# ---------- Google Calendar ----------

def get_calendar():
    creds = None
    if os.path.exists("token.json"):
        creds = Credentials.from_authorized_user_file("token.json", SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file("credentials.json", SCOPES)
            creds = flow.run_local_server(port=0)
        with open("token.json", "w") as f:
            f.write(creds.to_json())
    return build("calendar", "v3", credentials=creds)


def fetch_events(start: datetime, end: datetime) -> list[dict]:
    """Events on the primary calendar overlapping [start, end), simplified."""
    items = calendar.events().list(
        calendarId="primary", timeMin=start.isoformat(), timeMax=end.isoformat(),
        singleEvents=True, orderBy="startTime",
    ).execute().get("items", [])
    events = []
    for e in items:
        all_day = "date" in e["start"]
        if all_day:
            s, en = e["start"]["date"], e["end"]["date"]
        else:
            s, en = fmt(parse_iso(e["start"]["dateTime"])), fmt(parse_iso(e["end"]["dateTime"]))
        events.append({"title": e.get("summary") or "(no title)", "start": s, "end": en,
                       "all_day": all_day, "id": e["id"]})
    return events


# ---------- tools exposed to Gemini ----------

def list_events(start_iso: str, end_iso: str) -> list[dict]:
    """List calendar events that overlap a time window.

    Args:
        start_iso: Window start, ISO 8601 with offset, e.g. 2026-12-01T00:00:00+07:00.
        end_iso: Window end, ISO 8601 with offset, e.g. 2026-12-02T00:00:00+07:00.

    Returns:
        Events with title, start, end, all_day and id, ordered by start time.
    """
    start, end = parse_iso(start_iso), parse_iso(end_iso)
    events = fetch_events(start, end)
    log("list_events", f"{fmt(start)} -> {fmt(end)} : {len(events)} event(s)")
    return events


def find_clashes(start_iso: str, end_iso: str) -> list[dict]:
    """Find events that overlap a proposed slot. Must be called before create_event.

    Args:
        start_iso: Proposed start, ISO 8601 with offset.
        end_iso: Proposed end, ISO 8601 with offset.

    Returns:
        The clashing timed events (empty list means the slot is free). All-day events are ignored.
    """
    start, end = parse_iso(start_iso), parse_iso(end_iso)
    clashes = [e for e in fetch_events(start, end) if not e["all_day"]]
    n = len(clashes)
    log("find_clashes", f"{fmt(start)} -> {fmt(end)} : {n} clash{'es' if n != 1 else ''}")
    return clashes


def free_gaps(events: list[dict], day_start: datetime, day_end: datetime, minutes: int) -> list[dict]:
    """Gaps of at least `minutes` between timed events inside [day_start, day_end)."""
    busy = sorted((parse_iso(e["start"]), parse_iso(e["end"])) for e in events if not e["all_day"])
    gaps, cursor = [], day_start
    for s, e in busy + [(day_end, day_end)]:
        s = min(s, day_end)
        if s - cursor >= timedelta(minutes=minutes):
            gaps.append({"start": fmt(cursor), "end": fmt(s)})
        cursor = max(cursor, e)
    return gaps


def find_free_slots(date: str, duration_minutes: int, day_start_hour: int = 8,
                    day_end_hour: int = 22) -> list[dict]:
    """Find free gaps on a date that are at least duration_minutes long. All-day events are ignored.

    Args:
        date: The day to search, YYYY-MM-DD.
        duration_minutes: Minimum length of a free gap in minutes.
        day_start_hour: Earliest hour to consider (default 8).
        day_end_hour: Latest hour to consider (default 22).

    Returns:
        Free gaps with start and end, in order.
    """
    day = datetime.fromisoformat(date).replace(tzinfo=TZ)
    day_start = day.replace(hour=day_start_hour)
    day_end = day.replace(hour=day_end_hour)
    # Never offer time that has already passed today; round up to the next quarter hour.
    now = datetime.now(TZ)
    if now > day_start:
        day_start = (now + timedelta(minutes=15 - now.minute % 15)).replace(second=0, microsecond=0)
    gaps = free_gaps(fetch_events(day_start, day_end), day_start, day_end, duration_minutes) \
        if day_start < day_end else []
    log("find_free_slots", f"{date} {duration_minutes} min : {len(gaps)} slot(s)")
    return gaps


def create_event(title: str, start_iso: str, end_iso: str, description: str = "", location: str = "") -> dict:
    """Create an event on the primary calendar. Only call after find_clashes and the user's agreement.

    Args:
        title: Event title.
        start_iso: Start, ISO 8601 with offset.
        end_iso: End, ISO 8601 with offset.
        description: Optional notes.
        location: Optional place, e.g. a room or building.

    Returns:
        The created event's title, start, end, location and htmlLink.
    """
    start, end = parse_iso(start_iso), parse_iso(end_iso)
    body = {
        "summary": title,
        "description": description or "Created by Bulbul",
        "location": location,
        "start": {"dateTime": start.isoformat(), "timeZone": TZ_NAME},
        "end": {"dateTime": end.isoformat(), "timeZone": TZ_NAME},
    }
    e = calendar.events().insert(calendarId="primary", body=body).execute()
    where = f" @ {location}" if location else ""
    log("create_event", f"'{title}' {fmt(start)} -> {fmt(end)}{where} : created")
    return {"title": title, "start": fmt(start), "end": fmt(end), "location": e.get("location", ""),
            "htmlLink": e.get("htmlLink")}


TOOLS = [list_events, find_clashes, find_free_slots, create_event]


# ---------- Gemini chat with model fallback ----------

def make_client(api_version: str | None = None) -> genai.Client:
    # Timeout and no SDK retries: when a model is overloaded (503), hangs, is retired (404)
    # or hits its free-tier quota (429, per model), switching model is faster than waiting.
    retry = types.HttpRetryOptions(attempts=1)
    return genai.Client(http_options=types.HttpOptions(api_version=api_version, timeout=45_000,
                                                       retry_options=retry))


class Bulbul:
    def __init__(self, client: genai.Client):
        self.client = client
        self.model_idx = 0
        self.chat = self._new_chat(history=[])

    def _new_chat(self, history):
        model = CHAT_MODELS[self.model_idx]
        print(f"(chat model: {model})")
        config = types.GenerateContentConfig(system_instruction=SYSTEM_PROMPT, tools=TOOLS)
        return self.client.chats.create(model=model, config=config, history=history)

    def ask(self, text: str) -> str:
        """Send one turn; on failure rotate to the next model, trying each model at most once."""
        message = f"{now_line()}\n{text}"
        for attempt in range(len(CHAT_MODELS)):
            try:
                return (self.chat.send_message(message).text or "").strip()
            except Exception as err:
                if attempt == len(CHAT_MODELS) - 1:
                    raise
                print(f"(model {CHAT_MODELS[self.model_idx]} failed, switching: {str(err)[:150]})")
                self.model_idx = (self.model_idx + 1) % len(CHAT_MODELS)
                self.chat = self._new_chat(history=self.chat.get_history())


MODEL_IN_USE = {}  # label -> model, so we print only when it changes


def call_with_fallback(models: list[str], label: str, call):
    """Run call(model) for each model until one works. The working model moves to the front."""
    for i, model in enumerate(list(models)):
        try:
            resp = call(model)
        except Exception as err:
            if i == len(models) - 1:
                raise
            print(f"({label} model {model} failed, switching: {str(err)[:150]})")
            continue
        models.insert(0, models.pop(i))
        if MODEL_IN_USE.get(label) != model:
            MODEL_IN_USE[label] = model
            print(f"({label} model: {model})")
        return resp


# ---------- voice: --speak, --listen ----------

def synthesize(tts_client: genai.Client, text: str) -> bytes:
    """Gemini TTS via the Interactions API; returns WAV bytes."""
    resp = call_with_fallback(TTS_MODELS, "tts", lambda model: tts_client.interactions.create(
        model=model, input=text,
        response_modalities=["audio"], generation_config={"speech_config": [{"voice": VOICE}]}))
    data = resp.output_audio.data
    return base64.b64decode(data) if isinstance(data, str) else data


def speak(tts_client: genai.Client, text: str) -> None:
    """Say text aloud. Errors are printed; the text reply is already on screen."""
    if not text:
        return
    try:
        with wave.open(io.BytesIO(synthesize(tts_client, text))) as w:
            pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).reshape(-1, w.getnchannels())
            rate = w.getframerate()
        sd.play(pcm, rate)
        sd.wait()
    except Exception as err:
        print(f"(speech error: {err})")


def record() -> bytes:
    """Push-to-talk: record from the mic until Enter, return 16 kHz mono 16-bit WAV bytes."""
    chunks = []
    with sd.InputStream(samplerate=MIC_RATE, channels=1, dtype="int16",
                        callback=lambda data, frames, t, status: chunks.append(data.copy())):
        input("  (recording... press Enter to stop)")
    audio = np.concatenate(chunks) if chunks else np.zeros((0, 1), dtype=np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(MIC_RATE)
        w.writeframes(audio.tobytes())
    return buf.getvalue()


def has_speech(wav: bytes) -> bool:
    """True if the 16-bit WAV holds sustained sound (a word), not silence, steady noise or a click."""
    with wave.open(io.BytesIO(wav)) as w:
        frame = int(w.getframerate() * 0.03)
        samples = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    frames = samples[: len(samples) // frame * frame].reshape(-1, frame).astype(np.float64)
    loud = np.sqrt((frames ** 2).mean(axis=1)) > SPEECH_FRAME_RMS
    return loud.sum() * 0.03 >= MIN_SPEECH_SECONDS


TRANSCRIBE_MODELS = list(CHAT_MODELS)  # own copy, so the model that works stays first between calls


def transcribe(client: genai.Client, wav: bytes) -> str:
    """Speech to text with one quick Gemini call. Returns "" when there is no speech."""
    if not has_speech(wav):  # the model invents words for silence or noise ("00", "dejo aqui")
        return ""
    part = types.Part.from_bytes(data=wav, mime_type="audio/wav")
    prompt = "Transcribe this audio exactly. Output only the spoken words. If there is no speech, output nothing."
    resp = call_with_fallback(TRANSCRIBE_MODELS, "transcribe", lambda model: client.models.generate_content(
        model=model, contents=[part, prompt]))
    return (resp.text or "").strip()


# ---------- --nudge ----------

def nudge(client: genai.Client, tts_client: genai.Client | None) -> None:
    """One-shot proactive check of the next 24 hours (manually triggered stand-in for a scheduler)."""
    now = datetime.now(TZ)
    events = list_events(fmt(now), fmt(now + timedelta(hours=24)))
    if not events:
        print("Bulbul (proactive): (nothing in the next 24 hours, no heads-up needed)")
        return
    prompt = (f"{now_line()}\nThe user's calendar for the next 24 hours:\n{json.dumps(events)}\n"
              "Give one short spoken heads-up about the most important upcoming item.")
    config = types.GenerateContentConfig(system_instruction=SYSTEM_PROMPT)
    resp = call_with_fallback(list(CHAT_MODELS), "nudge", lambda model: client.models.generate_content(
        model=model, contents=prompt, config=config))
    text = (resp.text or "").strip()
    print(f"Bulbul (proactive): {text}")
    if tts_client:
        speak(tts_client, text)


def main():
    global calendar
    parser = argparse.ArgumentParser(description="Bulbul laptop prototype")
    parser.add_argument("--speak", action="store_true", help="speak every reply with Gemini TTS")
    parser.add_argument("--listen", action="store_true", help="push-to-talk: Enter to start/stop recording")
    parser.add_argument("--nudge", action="store_true", help="one-shot proactive heads-up for the next 24 h")
    args = parser.parse_args()

    calendar = get_calendar()
    client = make_client()
    tts_client = make_client("v1beta") if args.speak else None
    if args.nudge:
        try:
            nudge(client, tts_client)
        except Exception as err:
            print(f"(error: {err})")
        return

    bot = Bulbul(client)
    prompt = "\nYou (Enter to talk, or type): " if args.listen else "\nYou: "
    print("Bulbul is ready. Type 'exit' to quit.")
    while True:
        try:
            text = input(prompt).strip()
        except (EOFError, KeyboardInterrupt):
            break
        if text.lower() == "exit":
            break
        try:
            if text:
                reply = bot.ask(text)
            elif args.listen:
                heard = transcribe(client, record())
                if not heard:
                    print("(didn't catch that, try again)")
                    continue
                print(f"You (heard): {heard}")
                reply = bot.ask(heard)
            else:
                continue
            print(f"Bulbul: {reply}")
            if tts_client:
                speak(tts_client, reply)
        except Exception as err:
            print(f"(error: {err})")


if __name__ == "__main__":
    main()
