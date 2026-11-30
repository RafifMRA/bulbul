"""Bulbul desktop UI: the laptop window stands in for the talking sphere.

Run:  .\\.venv\\Scripts\\python.exe bulbul_ui.py [--speak]
"""

import argparse
import ctypes
import math
import queue
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from datetime import datetime
from pathlib import Path

import numpy as np
import sounddevice as sd

import bulbul as b

# ---------- night stage palette ----------
STAGE, RAIL, FIELD, LINE = "#0e0d0c", "#161412", "#1c1a17", "#2b2824"
CREAM, SECOND, MUTED, SAND, SAGE = "#f3ecdf", "#aca395", "#8d8579", "#dcc6a6", "#93b99f"
INK = "#1a1510"  # text on the lamp-coloured primary button
LAMP, CORAL, DUSK, GOLD, ASH = "#e7a64a", "#ee5d49", "#86a1dc", "#f2c76e", "#5d564e"
STATES = {  # state: (sphere colour, word under the sphere)
    "starting": (ASH, "connecting to your calendar"),
    "idle": (LAMP, "ready"),
    "listening": (CORAL, "listening"),
    "thinking": (DUSK, "thinking"),
    "speaking": (GOLD, "speaking"),
    "closing": (ASH, "saving today's journal"),
}
FONT_DIR = Path(__file__).resolve().parent / "assets" / "fonts"
UI = "Segoe UI"


for _path in FONT_DIR.glob("*.ttf"):  # register before Tk starts, for this process only (FR_PRIVATE)
    try:
        ctypes.windll.gdi32.AddFontResourceExW(str(_path), 0x10, 0)
    except Exception:
        pass


def load_fonts() -> tuple[str, str]:
    """(display, caption) family names: the bundled Fraunces faces, or Georgia if they didn't load."""
    families = set(tkfont.families())
    display = "Fraunces 72pt SemiBold" if "Fraunces 72pt SemiBold" in families else "Georgia"
    caption = "Fraunces 36pt" if "Fraunces 36pt" in families else "Georgia"
    return display, caption


def blend(hex1: str, hex2: str, t: float) -> str:
    """Mix two #rrggbb colours: t=0 gives hex1, t=1 gives hex2."""
    a = [int(hex1[i:i + 2], 16) for i in (1, 3, 5)]
    c = [int(hex2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, c))


def round_rect(c: tk.Canvas, x1, y1, x2, y2, r, **kw):
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2,
           x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return c.create_polygon(pts, smooth=True, **kw)


# ---------- drawn icons: one 2 px stroke family, sized to the button ----------

def icon_mic(c, x, y, s, col):
    c.create_line(x, y - 7 * s, x, y + 1 * s, width=7 * s, capstyle="round", fill=col)
    c.create_arc(x - 7 * s, y - 7 * s, x + 7 * s, y + 5 * s, start=200, extent=140, style="arc",
                 outline=col, width=2 * s)
    c.create_line(x, y + 5 * s, x, y + 9 * s, width=2 * s, fill=col)
    c.create_line(x - 4 * s, y + 9 * s, x + 4 * s, y + 9 * s, width=2 * s, capstyle="round", fill=col)


def icon_stop(c, x, y, s, col):
    round_rect(c, x - 6 * s, y - 6 * s, x + 6 * s, y + 6 * s, 3 * s, fill=col, outline="")


def icon_clock(c, x, y, s, col):
    c.create_oval(x - 8 * s, y - 8 * s, x + 8 * s, y + 8 * s, outline=col, width=2 * s)
    c.create_line(x, y - 5 * s, x, y, x + 4 * s, y + 2 * s, width=2 * s, capstyle="round", fill=col)


def icon_speaker(c, x, y, s, col, on=True):
    c.create_polygon(x - 8 * s, y - 3 * s, x - 4 * s, y - 3 * s, x + 1 * s, y - 7 * s, x + 1 * s, y + 7 * s,
                     x - 4 * s, y + 3 * s, x - 8 * s, y + 3 * s, fill=col, outline="")
    if on:
        for r in (5, 9):
            c.create_arc(x + 1 * s - r * s, y - r * s, x + 1 * s + r * s, y + r * s, start=-40, extent=80,
                         style="arc", outline=col, width=2 * s)
    else:
        c.create_line(x + 4 * s, y - 4 * s, x + 10 * s, y + 4 * s, width=2 * s, capstyle="round", fill=col)
        c.create_line(x + 10 * s, y - 4 * s, x + 4 * s, y + 4 * s, width=2 * s, capstyle="round", fill=col)


def icon_send(c, x, y, s, col):
    c.create_line(x - 7 * s, y, x + 7 * s, y, width=2 * s, capstyle="round", fill=col)
    c.create_line(x + 1 * s, y - 6 * s, x + 7 * s, y, x + 1 * s, y + 6 * s, width=2 * s,
                  capstyle="round", joinstyle="round", fill=col)


class Pill(tk.Canvas):
    """A drawn button: rounded pill, drawn icon, hover, keyboard focus ring (Tab, then Enter or Space)."""

    def __init__(self, parent, text, icon, command, s, fill, fg, hover, width, height=52, bg=STAGE):
        super().__init__(parent, width=width * s, height=height * s, bg=bg, highlightthickness=0,
                         cursor="hand2", takefocus=1)
        self.text, self.icon, self.command, self.s = text, icon, command, s
        self.fill, self.fg, self.hover_fill = fill, fg, hover
        self.hovered = self.focused = False
        for ev, fn in (("<Enter>", lambda e: self._set("hovered", True)),
                       ("<Leave>", lambda e: self._set("hovered", False)),
                       ("<FocusIn>", lambda e: self._set("focused", True)),
                       ("<FocusOut>", lambda e: self._set("focused", False)),
                       ("<Button-1>", lambda e: self.command()), ("<Return>", lambda e: self.command()),
                       ("<space>", lambda e: self.command()), ("<Configure>", lambda e: self.redraw())):
            self.bind(ev, fn)

    def _set(self, attr, value):
        setattr(self, attr, value)
        self.redraw()

    def update_look(self, text=None, icon=None, fill=None, fg=None, hover=None):
        self.text = text if text is not None else self.text
        self.icon = icon or self.icon
        self.fill, self.fg, self.hover_fill = fill or self.fill, fg or self.fg, hover or self.hover_fill
        self.redraw()

    def redraw(self):
        self.delete("all")
        w, h, s = self.winfo_width(), self.winfo_height(), self.s
        if w < 4:
            return
        inset = 3 * s
        if self.focused:  # focus ring in the lamp colour, outside the fill
            round_rect(self, 1, 1, w - 1, h - 1, (h - 2) / 2, fill="", outline=LAMP, width=2 * s)
        round_rect(self, inset, inset, w - inset, h - inset, (h - 2 * inset) / 2,
                   fill=self.hover_fill if self.hovered else self.fill, outline="")
        if self.text:
            f = self.__dict__.setdefault("font", tkfont.Font(family=UI, size=11, weight="bold"))
            total = 30 * s + f.measure(self.text)
            x0 = (w - total) / 2
            self.icon(self, x0 + 9 * s, h / 2, s, self.fg)
            self.create_text(x0 + 30 * s, h / 2, text=self.text, anchor="w", fill=self.fg, font=f)
        else:
            self.icon(self, w / 2, h / 2, s, self.fg)


class LineOutbox:
    """stdout replacement: echoes to the terminal and sends complete lines to the UI queue."""

    def __init__(self, ui_queue: queue.Queue):
        self.ui_queue, self.buf = ui_queue, ""

    def write(self, s: str) -> int:
        sys.__stdout__.write(s)
        self.buf += s
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            self.ui_queue.put(("line", line))
        return len(s)

    def flush(self) -> None:
        sys.__stdout__.flush()


class App:
    def __init__(self, root: tk.Tk, speak: bool):
        self.root = root
        self.speak_on = speak
        self.ui_queue: queue.Queue = queue.Queue()  # worker -> UI
        self.jobs: queue.Queue = queue.Queue()      # UI -> worker, run one at a time
        self.state = "starting"
        self.stream, self.chunks = None, []
        self.level = 0.0  # smoothed mic level while listening, 0..1
        self.t0 = time.time()
        self.s = max(1.0, root.winfo_fpixels("1i") / 96)  # pixel scale for drawn parts on high-DPI screens
        self.display_font, self.caption_font = load_fonts()
        self._build()
        sys.stdout = LineOutbox(self.ui_queue)
        threading.Thread(target=self.worker, daemon=True).start()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.tick()

    # ---------- layout ----------

    def _build(self) -> None:
        r, s = self.root, self.s
        r.title("Bulbul")
        r.configure(bg=STAGE)
        r.geometry("1280x800")
        r.minsize(1024, 680)
        r.state("zoomed")  # full screen for recording; bars are packed edge-first so they never clip
        r.option_add("*selectBackground", blend(LAMP, STAGE, 0.55))
        r.option_add("*selectForeground", CREAM)

        # Right rail: the full conversation, with every tool call as proof.
        rail = tk.Frame(r, bg=RAIL, width=int(460 * s))
        rail.pack(side="right", fill="y")
        rail.pack_propagate(False)
        tk.Label(rail, text="Conversation", bg=RAIL, fg=CREAM, font=(UI, 12, "bold"), anchor="w").pack(
            fill="x", padx=28 * s, pady=(30 * s, 2 * s))
        tk.Label(rail, text="Everything Bulbul hears, says and does", bg=RAIL, fg=MUTED, font=(UI, 9),
                 anchor="w").pack(fill="x", padx=28 * s, pady=(0, 14 * s))
        tk.Frame(rail, bg=LINE, height=1).pack(fill="x", padx=28 * s)
        self.log = tk.Text(rail, bg=RAIL, fg=CREAM, relief="flat", wrap="word", padx=28 * s, pady=18 * s,
                           height=1, font=(UI, 11), state="disabled", spacing1=3, spacing3=8, cursor="arrow",
                           insertbackground=CREAM, selectbackground=blend(LAMP, RAIL, 0.55), bd=0,
                           highlightthickness=0)
        self.log.pack(fill="both", expand=True)
        self.log.tag_configure("you", foreground=SAND, font=(UI, 11, "bold"))
        self.log.tag_configure("bulbul", foreground=CREAM, font=(UI, 11))
        self.log.tag_configure("proactive", foreground=LAMP, font=(UI, 11, "bold"))
        self.log.tag_configure("tool", foreground=SAGE, font=("Consolas", 9), lmargin1=14 * s, lmargin2=14 * s)
        self.log.tag_configure("note", foreground=MUTED, font=(UI, 9))
        self.log.tag_configure("error", foreground=CORAL, font=(UI, 9))
        self.log.bind("<MouseWheel>", lambda e: self.log.yview_scroll(-e.delta // 120 * 2, "units"))

        stage = tk.Frame(r, bg=STAGE)
        stage.pack(side="left", fill="both", expand=True)

        top = tk.Frame(stage, bg=STAGE)
        top.pack(side="top", fill="x", padx=40 * s, pady=(26 * s, 0))
        tk.Label(top, text="bulbul", bg=STAGE, fg=CREAM, font=(self.display_font, 28)).pack(side="left")
        tk.Label(top, text="  your second brain for a busy week", bg=STAGE, fg=MUTED,
                 font=(UI, 10)).pack(side="left", pady=(14 * s, 0))
        self.clock = tk.Label(top, text="", bg=STAGE, fg=SECOND, font=(UI, 11))
        self.clock.pack(side="right", pady=(10 * s, 0))

        # Bottom: typed input, then the three actions above it.
        bar = tk.Frame(stage, bg=STAGE)
        bar.pack(side="bottom", fill="x", padx=40 * s, pady=(0, 30 * s))
        field = tk.Frame(bar, bg=FIELD, highlightthickness=1, highlightbackground=LINE, highlightcolor=LAMP)
        field.pack(side="left", fill="x", expand=True)
        self.entry = tk.Entry(field, bg=FIELD, fg=CREAM, insertbackground=CREAM, insertwidth=2, relief="flat",
                              font=(UI, 13), bd=0, selectbackground=blend(LAMP, FIELD, 0.55))
        self.entry.pack(fill="x", padx=18 * s, ipady=12 * s)
        self.entry.bind("<Return>", lambda e: self.send_text())
        self.entry.bind("<FocusIn>", lambda e: field.configure(highlightbackground=LAMP))
        self.entry.bind("<FocusOut>", lambda e: field.configure(highlightbackground=LINE))
        self.placeholder = tk.Label(field, text="Type a question about your week, then press Enter",
                                    bg=FIELD, fg=MUTED, font=(UI, 13), cursor="xterm")
        self.placeholder.place(x=19 * s, rely=0.5, anchor="w")
        self.placeholder.bind("<Button-1>", lambda e: self.entry.focus_set())
        self.entry.bind("<KeyRelease>", lambda e: self.sync_placeholder())
        Pill(bar, "", icon_send, self.send_text, s, LAMP, INK, blend(LAMP, "#ffffff", 0.15),
             width=64, height=61).pack(side="left", padx=(12 * s, 0))

        actions = tk.Frame(stage, bg=STAGE)
        actions.pack(side="bottom", pady=(0, 18 * s))
        self.mic = Pill(actions, "Talk to Bulbul", icon_mic, self.toggle_mic, s, LAMP, INK,
                        blend(LAMP, "#ffffff", 0.15), width=210)
        self.mic.pack(side="left", padx=6 * s)
        Pill(actions, "What's next?", icon_clock, lambda: self.jobs.put(("nudge",)), s, "#23201c", CREAM,
             "#2e2a25", width=170).pack(side="left", padx=6 * s)
        self.voice = Pill(actions, "", icon_speaker, self.toggle_voice, s, "#23201c", CREAM, "#2e2a25", width=150)
        self.voice.pack(side="left", padx=6 * s)
        self._voice_look()

        # Captions under the sphere: what you said (small), what Bulbul said (large).
        self.you_caption = tk.Label(stage, text="", bg=STAGE, fg=SECOND, font=(UI, 13), justify="center")
        self.you_caption.pack(side="bottom", pady=(0, 30 * s))
        self.caption = tk.Label(stage, text="Ask about your week, or press Talk to Bulbul.", bg=STAGE, fg=SECOND,
                                font=(self.caption_font, 24), justify="center")
        self.caption.pack(side="bottom", pady=(0, 10 * s))
        self.label = tk.Label(stage, text="", bg=STAGE, fg=LAMP, font=(UI, 10, "bold"))
        self.label.pack(side="bottom", pady=(0, 6 * s))

        self.canvas = tk.Canvas(stage, bg=STAGE, highlightthickness=0)
        self.canvas.pack(side="top", fill="both", expand=True)
        stage.bind("<Configure>", lambda e: self._wrap(e.width))
        self.entry.focus_set()

    def _wrap(self, width: int) -> None:
        w = max(400, min(width - 160 * self.s, 1000 * self.s))
        self.caption.configure(wraplength=w)
        self.you_caption.configure(wraplength=w)

    def _voice_look(self) -> None:
        on = self.speak_on
        self.voice.update_look(text="Voice on" if on else "Voice off",
                               icon=lambda c, x, y, s, col: icon_speaker(c, x, y, s, col, on),
                               fg=CREAM if on else MUTED)

    def sync_placeholder(self) -> None:
        if self.entry.get():
            self.placeholder.place_forget()
        else:
            self.placeholder.place(x=19 * self.s, rely=0.5, anchor="w")

    # ---------- UI thread ----------

    def append(self, line: str) -> None:
        s = line.strip()
        if not s:
            return
        if s.startswith("Bulbul (proactive):"):
            tag = "proactive"
            self.show_caption(s.split(":", 1)[1].strip(), LAMP, label="Heads-up")
        elif s.startswith("Bulbul:"):
            tag = "bulbul"
            self.show_caption(s.split(":", 1)[1].strip(), CREAM)
        elif s.startswith("You"):
            tag = "you"
            self.you_caption.configure(text=s.split(":", 1)[1].strip())
            self.show_caption("", CREAM)
        elif s.startswith("[tool]"):
            tag = "tool"
        elif s.startswith("(error") or s.startswith("(startup error") or s.startswith("(scheduler error"):
            tag = "error"
            self.show_caption("Something went wrong. The details are in the conversation on the right.", CORAL)
        elif s.startswith("(didn't catch"):
            tag = "note"
            self.show_caption("I didn't catch that. Press Talk to Bulbul and try again.", SECOND)
        else:
            tag = "note"
        self.log.configure(state="normal")
        self.log.insert("end", s + "\n", tag)
        self.log.configure(state="disabled")
        self.log.see("end")

    def show_caption(self, text: str, colour: str, label: str = "") -> None:
        self.caption.configure(text=text, fg=colour)
        self.label.configure(text=label)
        if label:
            self.you_caption.configure(text="")

    def tick(self) -> None:
        """Every ~33 ms: apply worker messages, then redraw the sphere."""
        try:
            while True:
                kind, value = self.ui_queue.get_nowait()
                if kind == "line":
                    self.append(value)
                elif kind == "state":
                    self.state = "listening" if self.stream else value  # an open mic always shows listening
                elif kind == "close":
                    self.root.destroy()
                    return
        except queue.Empty:
            pass
        self.clock.configure(text=datetime.now(b.TZ).strftime("%a %d %b  %H:%M"))
        self.draw_sphere()
        self.root.after(33, self.tick)

    def draw_sphere(self) -> None:
        c, t = self.canvas, time.time() - self.t0
        w, h = c.winfo_width(), c.winfo_height()
        if w < 10 or h < 10:
            return
        colour, word = STATES[self.state]
        if self.state == "listening" and self.chunks:  # the sphere swells with your real voice level
            rms = float(np.sqrt(np.mean(self.chunks[-1].astype(np.float64) ** 2)))
            self.level = 0.6 * self.level + 0.4 * min(1.0, rms / 2500)
        else:
            self.level *= 0.85
        speed, amp = {"speaking": (10.0, 0.045), "thinking": (2.4, 0.02),
                      "listening": (4.0, 0.015)}.get(self.state, (1.3, 0.018))
        wobble = math.sin(t * speed) + (0.5 * math.sin(t * speed * 2.7) if self.state == "speaking" else 0)
        radius = min(w, h) * 0.30 * (1 + amp * wobble + 0.14 * self.level)
        cx, cy = w / 2, h / 2 + 6 * self.s
        c.delete("all")
        for i in range(10, 0, -1):  # light the device gives off, fading into the stage
            g = radius * (1 + i * 0.065)
            c.create_oval(cx - g, cy - g, cx + g, cy + g, fill=blend(colour, STAGE, 0.80 + i * 0.019), outline="")
        shadow, light = blend(colour, "#000000", 0.5), blend(colour, "#ffffff", 0.5)
        hx, hy = cx - radius * 0.36, cy - radius * 0.40
        steps = 30
        for i in range(steps):  # shaded body: discs shrink toward an upper-left light source
            k = i / (steps - 1)
            rr = radius * (1 - 0.86 * k)
            x, y = cx + (hx - cx) * k, cy + (hy - cy) * k
            tint = blend(shadow, colour, min(1, k * 1.8)) if k < 0.55 else blend(colour, light, (k - 0.55) / 0.45)
            c.create_oval(x - rr, y - rr, x + rr, y + rr, fill=tint, outline="")
        if self.state == "thinking":
            g = radius * 1.16
            c.create_arc(cx - g, cy - g, cx + g, cy + g, start=-t * 200 % 360, extent=70, style="arc",
                         outline=blend(colour, CREAM, 0.3), width=3 * self.s)
        c.create_text(cx, cy + radius * 1.38, text=word, fill=blend(colour, CREAM, 0.35), font=(UI, 11))

    def send_text(self) -> None:
        text = self.entry.get().strip()
        if not text:
            return
        self.entry.delete(0, "end")
        self.sync_placeholder()
        sys.__stdout__.write(f"You: {text}\n")
        self.ui_queue.put(("line", f"You: {text}"))  # straight to the queue: the worker may be printing
        self.jobs.put(("text", text))

    def toggle_mic(self) -> None:
        if self.stream is None:
            self.chunks = []
            self.stream = sd.InputStream(samplerate=b.MIC_RATE, channels=1, dtype="int16",
                                         callback=lambda data, frames, t, status: self.chunks.append(data.copy()))
            self.stream.start()
            self.state = "listening"
            self.mic.update_look(text="Stop and send", icon=icon_stop, fill=CORAL, fg=INK,
                                 hover=blend(CORAL, "#ffffff", 0.15))
            self.show_caption("", CREAM)
            self.you_caption.configure(text="")
        else:
            self.stream.stop()
            self.stream.close()
            self.stream = None
            self.mic.update_look(text="Talk to Bulbul", icon=icon_mic, fill=LAMP, fg=INK,
                                 hover=blend(LAMP, "#ffffff", 0.15))
            self.state = "thinking"
            self.jobs.put(("audio", b.to_wav(self.chunks)))

    def toggle_voice(self) -> None:
        self.speak_on = not self.speak_on
        self._voice_look()

    def on_close(self) -> None:
        self.ui_queue.put(("state", "closing"))
        self.jobs.put(("quit",))
        self.root.after(20000, self.root.destroy)  # give up on the journal if the API hangs

    # ---------- worker thread: all API calls, one at a time ----------

    def set_state(self, state: str) -> None:
        self.ui_queue.put(("state", state))

    def reply(self, text: str) -> None:
        print(f"Bulbul: {text}")
        if self.speak_on:
            self.set_state("speaking")
            b.speak(self.tts, text)

    def auto_timer(self) -> None:
        """Queue an automatic check every NUDGE_EVERY seconds (first one soon after start) when not busy."""
        time.sleep(5)
        while True:
            if self.jobs.empty():
                self.jobs.put(("auto",))
            time.sleep(b.NUDGE_EVERY)

    def worker(self) -> None:
        try:
            b.calendar = b.get_calendar()
            self.client, self.tts = b.make_client(), b.make_client("v1beta")
            self.bot = b.Bulbul(self.client)
        except Exception as err:
            print(f"(startup error: {err})")
            return
        self.set_state("idle")
        self.announced: set = set()
        threading.Thread(target=self.auto_timer, daemon=True).start()
        while True:
            job = self.jobs.get()
            if job[0] == "auto":  # automatic check: quiet unless something is coming up
                try:
                    text = b.scheduler_check(self.client, self.announced)
                    if text:
                        print(f"Bulbul (proactive): {text}")
                        if self.speak_on:
                            self.set_state("speaking")
                            b.speak(self.tts, text)
                        self.set_state("idle")
                except Exception as err:
                    print(f"(scheduler error: {err})")
                continue
            if job[0] == "quit":
                try:
                    b.write_journal(self.client, self.bot)
                except Exception as err:
                    print(f"(journal error: {err})")
                break
            try:
                self.set_state("thinking")
                if job[0] == "text":
                    self.reply(self.bot.ask(job[1]))
                elif job[0] == "audio":
                    heard = b.transcribe(self.client, job[1])
                    if heard:
                        print(f"You (heard): {heard}")
                        self.reply(self.bot.ask(heard))
                    else:
                        print("(didn't catch that, try again)")
                elif job[0] == "nudge":
                    self.set_state("speaking" if self.speak_on else "thinking")
                    b.nudge(self.client, self.tts if self.speak_on else None)
            except Exception as err:
                print(f"(error: {err})")
            self.set_state("idle")
        self.ui_queue.put(("close", None))


def main() -> None:
    parser = argparse.ArgumentParser(description="Bulbul desktop UI")
    parser.add_argument("--speak", action="store_true", help="start with spoken replies on")
    args = parser.parse_args()
    try:  # sharp text on high-DPI Windows screens
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    root = tk.Tk()
    App(root, args.speak)
    root.mainloop()


if __name__ == "__main__":
    main()
