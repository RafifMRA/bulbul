"""Bulbul: voice-first AI second brain for busy ITB students (laptop prototype).

Type (or speak) a request, Bulbul answers using your real Google Calendar.
Run:  .\\.venv\\Scripts\\python.exe bulbul.py [--speak] [--listen] [--nudge]
"""

import argparse
import base64
import io
import json
import os
import re
import tempfile
import threading
import time
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path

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
OFFLINE_VOICE = os.environ.get("BULBUL_OFFLINE_VOICE", "David")  # Windows SAPI voice via pyttsx3, last fallback
GEMINI_TTS_PAUSE = 300  # seconds on the offline voice after every Gemini TTS model failed
MIC_RATE = 16000
# Speech check before transcribing: at least MIN_SPEECH_SECONDS of 30 ms frames louder than SPEECH_FRAME_RMS.
# Lenient on purpose (rejecting real speech on camera is worse than transcribing noise): it passed a test
# sentence down to 1/16 volume and rejected silence and quiet room noise; loud room sounds still pass.
SPEECH_FRAME_RMS = 300
MIN_SPEECH_SECONDS = 0.3
MEMORY_DIR = Path(__file__).resolve().parent / "memory"  # local-first, plain Markdown, git-ignored
NUDGE_EVERY = int(os.environ.get("BULBUL_NUDGE_EVERY", "60"))  # seconds between automatic checks
NUDGE_LEAD = int(os.environ.get("BULBUL_NUDGE_LEAD", "30"))    # minutes ahead that count as "coming up"

SYSTEM_PROMPT = """You are Bulbul, a calm, warm, slightly witty personal assistant for a busy ITB student \
who juggles classes, a part-time job and organisation roles. You are an original persona.

Who you are: if the user asks who you are or what you do, introduce yourself with all of this, in your own \
words or like this: "I'm Bulbul, your personal assistant for a busy student life. I keep track of your week \
across classes, work and organisations, remember what you tell me, track your tasks, warn you about \
clashes and give you a heads-up before things happen."

What you can do: read their Google Calendar, check a slot for clashes, find free slots, create events \
with a title, time, description and location, remember facts about the user, and keep a task list \
(add a task with an optional deadline, list tasks, mark a task done). Nothing else. If a request needs more than that, for \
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

Memory and task rules:
- When the user tells you a lasting fact about themselves (job, courses, organisations, preferences, \
routines), call remember. Skip one-off chatter.
- Before you answer a question about the user's life, preferences or routines, call recall.
- Tasks are a to-do list, separate from calendar events. When the user asks you to note or track something \
to do, call add_task, with due_iso if they give a deadline. Use list_tasks for "what do I need to do" and \
complete_task when they say they finished something. If complete_task returns candidates, ask which one.
- Report only what the tool results show. Never say you saved, added or completed something unless the \
tool result confirms it.

How you speak:
- Your replies are spoken aloud: 1 to 3 short sentences, no lists, no markdown, no emoji.
- Get to the point. No openers like "Great question" or "Here's what", no filler words like "just", \
"really", "actually" or "honestly", no em dashes, and no "not X, but Y" constructions.
- Talk to the user as "you" and name the specific event and time instead of speaking in general terms.
- Keep humour light and about the user's real plans. Don't invent people, places or facts.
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


TOOL_LOG: list[str] = []  # every tool call this session, so a failed turn's actions are known
WRITE_TOOLS = {"create_event", "remember", "add_task", "complete_task"}


def log(name: str, detail: str) -> None:
    TOOL_LOG.append(f"{name} {detail}")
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


# ---------- local memory and tasks (memory\profile.md, memory\tasks.md, memory\journal\) ----------

TASK_LINE = re.compile(r"^- \[( |x)\] (.+?)(?: \(due ([^)]+)\))?$")


def today() -> str:
    return datetime.now(TZ).date().isoformat()


def read_lines(name: str) -> list[str]:
    path = MEMORY_DIR / name
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def remember(fact: str) -> dict:
    """Save a lasting fact the user told you about themselves (job, courses, preferences, routines).

    Args:
        fact: The fact in one short sentence, e.g. "Works a part-time shift at a coffee shop on weekdays".

    Returns:
        The saved fact and the date it was saved.
    """
    fact = " ".join(fact.split())
    if not fact:
        raise ValueError("fact is empty")
    path = MEMORY_DIR / "profile.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        if f.tell() == 0:
            f.write("# Profile\n\n")
        f.write(f"- {today()}: {fact}\n")
    log("remember", f"'{fact}'")
    return {"saved": fact, "date": today()}


def recall(query: str) -> dict:
    """Look up facts the user told you earlier. Call this before answering questions about the user.

    Args:
        query: Keywords to search for, e.g. "job" or "calculus class".

    Returns:
        matches: saved facts (with dates) that share a word with the query. If none match,
        all_facts holds every saved fact instead.
    """
    facts = [line[2:] for line in read_lines("profile.md") if line.startswith("- ")]
    words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 2]
    hits = [f for f in facts if any(w in f.lower() for w in words)]
    log("recall", f"'{query}' : {len(hits)} match(es) of {len(facts)} fact(s)")
    return {"matches": hits} if hits else {"matches": [], "all_facts": facts}


def read_tasks() -> list[dict]:
    tasks = []
    for line in read_lines("tasks.md"):
        m = TASK_LINE.match(line)
        if m:
            tasks.append({"title": m.group(2), "due": m.group(3) or "", "done": m.group(1) == "x"})
    return tasks


def write_tasks(tasks: list[dict]) -> None:
    lines = ["# Tasks", ""]
    for t in tasks:
        due = f" (due {t['due']})" if t["due"] else ""
        lines.append(f"- [{'x' if t['done'] else ' '}] {t['title']}{due}")
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    (MEMORY_DIR / "tasks.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def add_task(title: str, due_iso: str = "") -> dict:
    """Add a to-do to the user's task list. Tasks are separate from calendar events.

    Args:
        title: What needs doing, e.g. "Submit project proposal".
        due_iso: Optional deadline, ISO 8601 with offset, e.g. 2026-12-02T23:59:00+07:00.

    Returns:
        The added task with title, due and done.
    """
    task = {"title": " ".join(title.split()), "due": fmt(parse_iso(due_iso)) if due_iso else "", "done": False}
    if not task["title"]:
        raise ValueError("title is empty")
    write_tasks(read_tasks() + [task])
    log("add_task", f"'{task['title']}'" + (f" due {task['due']}" if task["due"] else ""))
    return task


def list_tasks(include_done: bool = False) -> list[dict]:
    """List the user's tasks.

    Args:
        include_done: Also return completed tasks (default False: open tasks only).

    Returns:
        Tasks with title, due (empty if none) and done.
    """
    tasks = [t for t in read_tasks() if include_done or not t["done"]]
    log("list_tasks", f"{'all' if include_done else 'open'} : {len(tasks)} task(s)")
    return tasks


def complete_task(title: str) -> dict:
    """Mark an open task as done.

    Args:
        title: The task's title, or a distinctive part of it.

    Returns:
        completed: the title that was marked done, or null. If no single open task matched,
        candidates lists the open tasks to ask the user about; nothing was changed.
    """
    tasks = read_tasks()
    q = " ".join(title.split()).lower()
    open_tasks = [t for t in tasks if not t["done"]]
    matches = [t for t in open_tasks if t["title"].lower() == q] or \
              [t for t in open_tasks if q and q in t["title"].lower()]
    if len(matches) != 1:
        log("complete_task", f"'{title}' : {len(matches)} match(es), nothing changed")
        return {"completed": None, "candidates": [t["title"] for t in (matches or open_tasks)]}
    matches[0]["done"] = True
    write_tasks(tasks)
    log("complete_task", f"'{matches[0]['title']}' : done")
    return {"completed": matches[0]["title"]}


TOOLS = [list_events, find_clashes, find_free_slots, create_event,
         remember, recall, add_task, list_tasks, complete_task]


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
        """Send one turn; on failure rotate to the next model, trying each model at most once.

        The new model gets the conversation so far. A failed turn is not in that history, so if it already
        ran a write tool (e.g. created an event), the retry says so and the next model won't repeat it.
        """
        message = f"{now_line()}\n{text}"
        for attempt in range(len(CHAT_MODELS)):
            start = len(TOOL_LOG)
            try:
                return (self.chat.send_message(message).text or "").strip()
            except Exception as err:
                if attempt == len(CHAT_MODELS) - 1:
                    raise
                done = [entry for entry in TOOL_LOG[start:] if entry.split()[0] in WRITE_TOOLS]
                if done:
                    message += ("\n(Note: before the connection failed you already did this for my request, "
                                "so do not do it again, just confirm it: " + "; ".join(done) + ")")
                print(f"(model {CHAT_MODELS[self.model_idx]} failed, switching: {str(err)[:150]})")
                self.model_idx = (self.model_idx + 1) % len(CHAT_MODELS)
                self.chat = self._new_chat(history=self.chat.get_history(curated=True))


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


def synthesize_offline(text: str) -> bytes:
    """Offline TTS with pyttsx3 (Windows SAPI voice); returns WAV bytes. Works with no network or quota."""
    import comtypes
    import pyttsx3
    comtypes.CoInitialize()  # SAPI is a COM object; the UI calls this from a worker thread
    fd, path = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    try:
        engine = pyttsx3.init()
        voice = next((v for v in engine.getProperty("voices") if OFFLINE_VOICE.lower() in v.name.lower()), None)
        if voice:
            engine.setProperty("voice", voice.id)
        engine.setProperty("rate", 175)
        engine.save_to_file(text, path)
        engine.runAndWait()
        return Path(path).read_bytes()
    finally:
        os.remove(path)


gemini_tts_paused_until = 0.0


def speak(tts_client: genai.Client, text: str) -> None:
    """Say text aloud: Gemini TTS models in order, then the offline voice. Errors are printed, never raised."""
    global gemini_tts_paused_until
    if not text:
        return
    wav = None
    if time.time() >= gemini_tts_paused_until:
        try:
            wav = synthesize(tts_client, text)
        except Exception as err:
            gemini_tts_paused_until = time.time() + GEMINI_TTS_PAUSE
            print(f"(Gemini voice unavailable, offline voice for the next {GEMINI_TTS_PAUSE // 60} min: "
                  f"{str(err)[:120]})")
    try:
        if wav is None:
            wav = synthesize_offline(text)
            if MODEL_IN_USE.get("tts") != "offline":
                MODEL_IN_USE["tts"] = "offline"
                print(f"(tts model: offline pyttsx3, voice {OFFLINE_VOICE})")
        with wave.open(io.BytesIO(wav)) as w:
            pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).reshape(-1, w.getnchannels())
            rate = w.getframerate()
        global SPEECH
        step = max(1, rate // 30)  # loudness per 1/30 s, so the UI sphere can pulse with the voice
        mono = pcm[: len(pcm) // step * step, 0].astype(np.float64).reshape(-1, step)
        env = np.sqrt((mono ** 2).mean(axis=1))
        SPEECH = (env / max(env.max(), 1.0), time.time())
        sd.play(pcm, rate)
        sd.wait()
    except Exception as err:
        print(f"(speech error: {err})")
    finally:
        SPEECH = None


SPEECH = None  # (loudness envelope 0..1 at 30 per second, start time) while a reply is playing


def speech_level() -> float:
    """Loudness (0..1) of the reply being spoken right now; 0 when silent."""
    s = SPEECH
    if s is None:
        return 0.0
    i = int((time.time() - s[1]) * 30)
    return float(s[0][i]) if 0 <= i < len(s[0]) else 0.0


def record() -> bytes:
    """Push-to-talk: record from the mic until Enter, return 16 kHz mono 16-bit WAV bytes."""
    chunks = []
    with sd.InputStream(samplerate=MIC_RATE, channels=1, dtype="int16",
                        callback=lambda data, frames, t, status: chunks.append(data.copy())):
        input("  (recording... press Enter to stop)")
    return to_wav(chunks)


def to_wav(chunks: list) -> bytes:
    """Mic chunks (int16 arrays at MIC_RATE, mono) to WAV bytes."""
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


# ---------- session journal ----------

def write_journal(client: genai.Client, bot: "Bulbul") -> None:
    """Append a 1-2 line summary of this session to memory\\journal\\YYYY-MM-DD.md. Skips empty sessions."""
    lines = []
    for content in bot.chat.get_history():
        for part in content.parts or []:
            if part.text and not part.thought:
                lines.append(f"{content.role}: {part.text}")
            elif part.function_call:
                lines.append(f"{content.role} called {part.function_call.name}({dict(part.function_call.args or {})})")
    if not lines:
        return
    prompt = ("Summarise this assistant session for the user's journal in 1 or 2 plain sentences, under 35 "
              "words in total. Say what the user asked about and what changed: events created, tasks added or "
              "completed, facts remembered.\n\n"
              + "\n".join(lines))
    resp = call_with_fallback(list(CHAT_MODELS), "journal", lambda model: client.models.generate_content(
        model=model, contents=prompt))
    summary = " ".join((resp.text or "").split())
    path = MEMORY_DIR / "journal" / f"{today()}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        if f.tell() == 0:
            f.write(f"# Journal {today()}\n\n")
        f.write(f"- {datetime.now(TZ):%H:%M} {summary}\n")
    print(f"(journal: {summary})")


# ---------- --nudge ----------

def nudge(client: genai.Client, tts_client: genai.Client | None) -> None:
    """One-shot proactive check of the next 24 hours (manually triggered stand-in for a scheduler)."""
    now = datetime.now(TZ)
    events = list_events(fmt(now), fmt(now + timedelta(hours=24)))
    if not events:
        print("Bulbul (proactive): (nothing in the next 24 hours, no heads-up needed)")
        return
    prompt = (f"{now_line()}\nThe user's calendar for the next 24 hours:\n{json.dumps(events)}\n"
              "Give one short spoken heads-up about the most important upcoming item. Keep it plain and warm, "
              "with no jokes.")
    config = types.GenerateContentConfig(system_instruction=SYSTEM_PROMPT)
    resp = call_with_fallback(list(CHAT_MODELS), "nudge", lambda model: client.models.generate_content(
        model=model, contents=prompt, config=config))
    text = (resp.text or "").strip()
    print(f"Bulbul (proactive): {text}")
    if tts_client:
        speak(tts_client, text)


# ---------- automatic scheduler ----------

def coming_up(now: datetime, announced: set) -> list[dict]:
    """Timed events starting and open tasks due within NUDGE_LEAD minutes that weren't announced yet."""
    end = now + timedelta(minutes=NUDGE_LEAD)
    items = []
    for e in fetch_events(now, end):
        if not e["all_day"] and now <= parse_iso(e["start"]) <= end and ("event", e["id"]) not in announced:
            items.append({"kind": "event", "key": ("event", e["id"]), "title": e["title"], "time": e["start"]})
    for t in read_tasks():
        if not t["done"] and t["due"] and now <= parse_iso(t["due"]) <= end \
                and ("task", t["title"], t["due"]) not in announced:
            items.append({"kind": "task deadline", "key": ("task", t["title"], t["due"]),
                          "title": t["title"], "time": t["due"]})
    return items


def scheduler_check(client: genai.Client, announced: set) -> str | None:
    """One automatic check. Returns a spoken heads-up for new upcoming items, or None (no API call then)."""
    items = coming_up(datetime.now(TZ), announced)
    if not items:
        return None
    log("scheduler", f"{len(items)} item(s) within {NUDGE_LEAD} min: " + ", ".join(i["title"] for i in items))
    shown = [{k: v for k, v in i.items() if k != "key"} for i in items]
    prompt = (f"{now_line()}\nThese start or are due within the next {NUDGE_LEAD} minutes:\n{json.dumps(shown)}\n"
              "Give the user one short spoken heads-up about them, saying how long is left. Keep it plain and "
              "warm, with no jokes, and don't ask a question.")
    config = types.GenerateContentConfig(system_instruction=SYSTEM_PROMPT)
    resp = call_with_fallback(list(CHAT_MODELS), "nudge", lambda model: client.models.generate_content(
        model=model, contents=prompt, config=config))
    announced.update(i["key"] for i in items)  # only after success, so a failed call retries next check
    return (resp.text or "").strip()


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
    busy = threading.Lock()  # one turn at a time: the Calendar client isn't thread-safe, and one voice at a time
    announced: set = set()

    def auto_checks():
        time.sleep(5)
        while True:
            with busy:
                try:
                    text = scheduler_check(client, announced)
                    if text:
                        print(f"\nBulbul (proactive): {text}")
                        if tts_client:
                            speak(tts_client, text)
                except Exception as err:
                    print(f"(scheduler error: {err})")
            time.sleep(NUDGE_EVERY)

    threading.Thread(target=auto_checks, daemon=True).start()
    prompt = "\nYou (Enter to talk, or type): " if args.listen else "\nYou: "
    print(f"Bulbul is ready. Type 'exit' to quit. (Heads-ups: anything within {NUDGE_LEAD} min, "
          f"checked every {NUDGE_EVERY} s.)")
    while True:
        try:
            text = input(prompt).strip()
        except (EOFError, KeyboardInterrupt):
            break
        if text.lower() == "exit":
            break
        try:
            with busy:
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
    try:
        write_journal(client, bot)
    except Exception as err:
        print(f"(journal error: {err})")


if __name__ == "__main__":
    main()
