"""Bulbul: voice-first AI second brain for busy ITB students (laptop prototype).

Text mode: type a request, Bulbul answers using your real Google Calendar.
Run:  .\\.venv\\Scripts\\python.exe bulbul.py
"""

import os
from datetime import datetime, timedelta, timezone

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

SYSTEM_PROMPT = """You are Bulbul, a calm, warm, slightly witty personal assistant for a busy ITB student \
who juggles classes, a part-time job and organisation roles. You are an original persona.

Rules:
- Each user message starts with the current local date and time in Asia/Jakarta. Use it to resolve \
words like "today", "tomorrow" and "next Thursday".
- Never invent events. Answer schedule questions only from what list_events returns.
- Before creating any event, always call find_clashes for that exact slot. If something clashes, say \
what clashes and offer one alternative from find_free_slots. Create the event only after the user agrees.
- When you create an event, repeat back the weekday, date and time.
- Your replies are spoken aloud: 1 to 3 short sentences, no lists, no markdown, no emoji.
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


def create_event(title: str, start_iso: str, end_iso: str, description: str = "") -> dict:
    """Create an event on the primary calendar. Only call after find_clashes and the user's agreement.

    Args:
        title: Event title.
        start_iso: Start, ISO 8601 with offset.
        end_iso: End, ISO 8601 with offset.
        description: Optional notes.

    Returns:
        The created event's title, start, end and htmlLink.
    """
    start, end = parse_iso(start_iso), parse_iso(end_iso)
    body = {
        "summary": title,
        "description": description or "Created by Bulbul",
        "start": {"dateTime": start.isoformat(), "timeZone": TZ_NAME},
        "end": {"dateTime": end.isoformat(), "timeZone": TZ_NAME},
    }
    e = calendar.events().insert(calendarId="primary", body=body).execute()
    log("create_event", f"'{title}' {fmt(start)} -> {fmt(end)} : created")
    return {"title": title, "start": fmt(start), "end": fmt(end), "htmlLink": e.get("htmlLink")}


TOOLS = [list_events, find_clashes, find_free_slots, create_event]


# ---------- Gemini chat with model fallback ----------

def make_client() -> genai.Client:
    # Timeout and no SDK retries: when a model is overloaded (503), hangs, is retired (404)
    # or hits its free-tier quota (429, per model), switching model is faster than waiting.
    retry = types.HttpRetryOptions(attempts=1)
    return genai.Client(http_options=types.HttpOptions(timeout=45_000, retry_options=retry))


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


def main():
    global calendar
    calendar = get_calendar()
    bot = Bulbul(make_client())
    print("Bulbul is ready. Type 'exit' to quit.")
    while True:
        try:
            text = input("\nYou: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if text.lower() == "exit":
            break
        if not text:
            continue
        try:
            print(f"Bulbul: {bot.ask(text)}")
        except Exception as err:
            print(f"(error: {err})")


if __name__ == "__main__":
    main()
