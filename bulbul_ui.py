"""Bulbul desktop UI: the laptop window stands in for the talking sphere.

Run:  .\\.venv\\Scripts\\python.exe bulbul_ui.py [--speak]
"""

# ======================= VISUAL IDENTITY: every look value lives here =======================
BG_TOP, BG_BOTTOM = "#060B16", "#000000"      # night desk: vertical gradient, no white backgrounds
CARD, CARD_LINE = "#0A1222", "#18233A"        # conversation card and hairlines
FIELD = "#0B1426"                             # text input fill
SNOW, SECOND, MUTED = "#F1F5F9", "#A3B1C6", "#7D8BA3"  # text: main, secondary, labels (>= 4.5:1 on BG)
ON_ACCENT = "#04111A"                         # text on a coloured button
STATE_COLOURS = {
    "starting": "#64748B",
    "idle": "#2DD4BF",       # ready: teal
    "listening": "#F87171",  # listening: red
    "thinking": "#FBBF24",   # thinking: amber
    "speaking": "#A78BFA",   # speaking: violet
    "closing": "#64748B",
}
STATE_WORDS = {"starting": "connecting to your calendar", "idle": "ready", "listening": "listening",
               "thinking": "thinking", "speaking": "speaking", "closing": "saving today's journal"}
HEADLINE_FONT, HEADLINE_FONT_MEDIUM = "Space Grotesk", "Space Grotesk Medium"
MONO_FONT, MONO_FONT_MEDIUM = "IBM Plex Mono", "IBM Plex Mono Medium"
FALLBACK_HEADLINE, FALLBACK_MONO = "Segoe UI", "Consolas"   # system fonts if the bundled ones fail
# Sphere: same geometry and motion as the video's ParticleSphere.tsx (bulbul-video/src/components).
SPHERE_POINTS, SPHERE_LINK_DISTANCE, SPHERE_LINK_KEEP, SPHERE_PERSPECTIVE = 240, 0.3, 0.62, 3.4
# ============================================================================================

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

FONT_DIR = Path(__file__).resolve().parent / "assets" / "fonts"
for _path in FONT_DIR.glob("*.ttf"):  # register before Tk starts, for this process only (FR_PRIVATE)
    try:
        ctypes.windll.gdi32.AddFontResourceExW(str(_path), 0x10, 0)
    except Exception:
        pass


def blend(hex1: str, hex2: str, t: float) -> str:
    """Mix two #rrggbb colours: t=0 gives hex1, t=1 gives hex2."""
    a = [int(hex1[i:i + 2], 16) for i in (1, 3, 5)]
    c = [int(hex2[i:i + 2], 16) for i in (1, 3, 5)]
    t = min(1.0, max(0.0, t))
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, c))


# ---------- the video's sphere, ported exactly (Remotion random() included, so the mesh is identical) ----------

def _remotion_random(seed: str) -> float:
    m, h = 0xFFFFFFFF, 0
    for ch in seed:
        h = ((h << 5) - h + ord(ch)) & m
    t = (h + 0x6D2B79F5) & m
    t = ((t ^ (t >> 15)) * (t | 1)) & m
    t ^= (t + (((t ^ (t >> 7)) * (t | 61)) & m)) & m
    return ((t ^ (t >> 14)) & m) / 4294967296


def _sphere_mesh():
    golden = math.pi * (3 - math.sqrt(5))
    pts = []
    for i in range(SPHERE_POINTS):
        y = 1 - (i / (SPHERE_POINTS - 1)) * 2
        r = math.sqrt(1 - y * y)
        pts.append((math.cos(golden * i) * r, y, math.sin(golden * i) * r,
                    _remotion_random(f"bulbul-phase-{i}") * math.pi * 2))
    links = [(i, j) for i in range(len(pts)) for j in range(i + 1, len(pts))
             if math.dist(pts[i][:3], pts[j][:3]) < SPHERE_LINK_DISTANCE
             and _remotion_random(f"bulbul-link-{i}-{j}") < SPHERE_LINK_KEEP]
    return np.array(pts), links


POINTS, LINKS = _sphere_mesh()


def _bezier_ease(x: float, x1=0.33, y1=0.0, x2=0.2, y2=1.0) -> float:
    """CSS cubic-bezier easing (the video's pulse curve)."""
    lo, hi = 0.0, 1.0
    for _ in range(24):
        u = (lo + hi) / 2
        bx = 3 * (1 - u) ** 2 * u * x1 + 3 * (1 - u) * u ** 2 * x2 + u ** 3
        lo, hi = (u, hi) if bx < x else (lo, u)
    u = (lo + hi) / 2
    return 3 * (1 - u) ** 2 * u * y1 + 3 * (1 - u) * u ** 2 * y2 + u ** 3


def pulse_value(frames_since: float) -> float:
    """The video's single pulse: swell over 7 frames, settle by frame 36 (30 fps)."""
    if frames_since < 0 or frames_since >= 36:
        return 0.0
    if frames_since < 7:
        return _bezier_ease(frames_since / 7)
    return 1 - _bezier_ease((frames_since - 7) / 29)


# ---------- drawn controls ----------

def pill(c: tk.Canvas, x1, y1, x2, y2, fill, outline=None, width=1):
    """A true pill: two half circles and a rectangle (outline drawn as a slightly larger pill behind)."""
    if outline:
        pill(c, x1 - width, y1 - width, x2 + width, y2 + width, outline)
    r = (y2 - y1) / 2
    c.create_oval(x1, y1, x1 + 2 * r, y2, fill=fill, outline="")
    c.create_oval(x2 - 2 * r, y1, x2, y2, fill=fill, outline="")
    c.create_rectangle(x1 + r, y1, x2 - r, y2, fill=fill, outline="")


def icon_mic(c, x, y, s, col):
    c.create_line(x, y - 7 * s, x, y + 1 * s, width=7 * s, capstyle="round", fill=col)
    c.create_arc(x - 7 * s, y - 7 * s, x + 7 * s, y + 5 * s, start=200, extent=140, style="arc",
                 outline=col, width=2 * s)
    c.create_line(x, y + 5 * s, x, y + 9 * s, width=2 * s, fill=col)
    c.create_line(x - 4 * s, y + 9 * s, x + 4 * s, y + 9 * s, width=2 * s, capstyle="round", fill=col)


def icon_stop(c, x, y, s, col):
    c.create_rectangle(x - 6 * s, y - 6 * s, x + 6 * s, y + 6 * s, fill=col, outline="")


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
    """A drawn button: pill, drawn icon, hover, keyboard focus ring (Tab, then Enter or Space)."""

    def __init__(self, parent, text, icon, command, s, fill, fg, font, width, height=52, outline=None):
        super().__init__(parent, width=width * s, height=height * s, bg=BG_BOTTOM, highlightthickness=0,
                         cursor="hand2", takefocus=1)
        self.text, self.icon, self.command, self.s, self.font = text, icon, command, s, font
        self.fill, self.fg, self.outline = fill, fg, outline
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

    def update_look(self, text=None, icon=None, fill=None, fg=None, outline=None):
        self.text = text if text is not None else self.text
        self.icon = icon or self.icon
        self.fill, self.fg = fill or self.fill, fg or self.fg
        self.outline = outline if outline is not None else self.outline
        self.redraw()

    def redraw(self):
        self.delete("all")
        w, h, s = self.winfo_width(), self.winfo_height(), self.s
        if w < 4:
            return
        g = 4 * s
        if self.focused:
            pill(self, 1, 1, w - 1, h - 1, STATE_COLOURS["idle"])
            pill(self, 3, 3, w - 3, h - 3, self["bg"])
        fill = blend(self.fill, SNOW, 0.12) if self.hovered else self.fill
        pill(self, g, g, w - g, h - g, fill, outline=self.outline)
        if self.text:
            total = 30 * s + self.font.measure(self.text)
            x0 = (w - total) / 2
            self.icon(self, x0 + 9 * s, h / 2, s, self.fg)
            self.create_text(x0 + 30 * s, h / 2, text=self.text, anchor="w", fill=self.fg, font=self.font)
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
        self.level = 0.0                 # smoothed voice level (mic while listening, reply while speaking)
        self.pulse_at = -1e9             # time of the last single pulse (reply or heads-up)
        self.colour = STATE_COLOURS["starting"]
        self.you_text = ""  # the "You: ..." caption line
        self.caption_text = "Ask about your week, or press Talk to Bulbul."  # Bulbul's caption, uncut
        self.rot_y, self.last_t = 0.0, time.time()
        self.t0 = time.time()
        self.s = max(1.0, root.winfo_fpixels("1i") / 96)  # pixel scale on high-DPI screens
        fams = set(tkfont.families())
        pick = lambda name, fallback: name if name in fams else fallback
        self.f_head = pick(HEADLINE_FONT, FALLBACK_HEADLINE)
        self.f_head_med = pick(HEADLINE_FONT_MEDIUM, self.f_head)
        self.f_mono = pick(MONO_FONT, FALLBACK_MONO)
        self.f_mono_med = pick(MONO_FONT_MEDIUM, self.f_mono)
        self._build()
        sys.stdout = LineOutbox(self.ui_queue)
        threading.Thread(target=self.worker, daemon=True).start()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.tick()

    # ---------- layout: one canvas, so the night gradient runs behind everything ----------

    def _build(self) -> None:
        r, s = self.root, self.s
        r.title("Bulbul")
        r.configure(bg=BG_BOTTOM)
        r.geometry("1280x800")
        r.minsize(1024, 680)
        r.state("zoomed")
        self.c = c = tk.Canvas(r, bg=BG_BOTTOM, highlightthickness=0)
        c.pack(fill="both", expand=True)

        c.create_text(0, 0, text="Bulbul", fill=SNOW, font=(self.f_head, 26, "bold"), anchor="nw", tags="wordmark")
        c.create_text(0, 0, text="your second brain for a busy week", fill=MUTED, font=(self.f_mono, 10),
                      anchor="nw", tags="tagline")
        c.create_text(0, 0, text="", fill=SECOND, font=(self.f_mono, 11), anchor="ne", tags="clock")
        c.create_text(0, 0, text="", fill=SECOND, font=(self.f_mono_med, 11), anchor="n", tags="status")
        c.create_text(0, 0, text="", fill=SECOND, font=(self.f_head, 14), anchor="n", justify="center",
                      tags="you")
        c.create_text(0, 0, text="Ask about your week, or press Talk to Bulbul.", fill=SECOND,
                      font=(self.f_head_med, 22), anchor="n", justify="center", tags="caption")

        # Conversation card (rail) with the full log and every tool call as proof.
        self.log = tk.Text(c, bg=CARD, fg=SNOW, relief="flat", wrap="word", padx=4, pady=4, height=1,
                           font=(self.f_head, 11), state="disabled", spacing1=3, spacing3=8, cursor="arrow",
                           bd=0, highlightthickness=0, selectbackground=blend(STATE_COLOURS["idle"], CARD, 0.6))
        self.log.tag_configure("you", foreground=SNOW, font=(self.f_head_med, 11))
        self.log.tag_configure("bulbul", foreground=SECOND, font=(self.f_head, 11))
        self.log.tag_configure("proactive", foreground=STATE_COLOURS["speaking"], font=(self.f_head_med, 11))
        self.log.tag_configure("tool", foreground=STATE_COLOURS["idle"], font=(self.f_mono, 9),
                               lmargin1=12 * s, lmargin2=12 * s)
        self.log.tag_configure("note", foreground=MUTED, font=(self.f_mono, 9))
        self.log.tag_configure("error", foreground=STATE_COLOURS["listening"], font=(self.f_mono, 9))
        self.log.bind("<MouseWheel>", lambda e: self.log.yview_scroll(-e.delta // 120 * 2, "units"))
        c.create_window(0, 0, window=self.log, anchor="nw", tags="logwin")
        c.create_text(0, 0, text="Conversation", fill=SNOW, font=(self.f_head, 15, "bold"), anchor="nw",
                      tags="railtitle")
        c.create_text(0, 0, text="everything Bulbul hears, says and does", fill=MUTED, font=(self.f_mono, 9),
                      anchor="nw", tags="railsub")

        # Controls.
        btn_font = tkfont.Font(family=self.f_head, size=11, weight="bold")
        self.mic = Pill(c, "Talk to Bulbul", icon_mic, self.toggle_mic, s, STATE_COLOURS["idle"], ON_ACCENT,
                        btn_font, width=220)
        self.next_btn = Pill(c, "What's next?", icon_clock, lambda: self.jobs.put(("nudge",)), s, CARD, SNOW,
                             btn_font, width=176, outline=CARD_LINE)
        self.voice = Pill(c, "", icon_speaker, self.toggle_voice, s, CARD, SNOW, btn_font, width=150,
                          outline=CARD_LINE)
        self._voice_look()
        self.field = tk.Canvas(c, height=60 * s, bg=BG_BOTTOM, highlightthickness=0)
        self.entry = tk.Entry(self.field, bg=FIELD, fg=SNOW, insertbackground=SNOW, insertwidth=2, relief="flat",
                              font=(self.f_head, 13), bd=0, highlightthickness=0,
                              selectbackground=blend(STATE_COLOURS["idle"], FIELD, 0.6))
        self.entry.bind("<Return>", lambda e: self.send_text())
        self.entry.bind("<KeyRelease>", lambda e: self._draw_field())
        self.entry.bind("<FocusIn>", lambda e: self._draw_field())
        self.entry.bind("<FocusOut>", lambda e: self._draw_field())
        self.field.bind("<Configure>", lambda e: self._draw_field())
        self.field.bind("<Button-1>", lambda e: self.entry.focus_set())
        self.send = Pill(c, "", icon_send, self.send_text, s, STATE_COLOURS["idle"], ON_ACCENT, btn_font,
                         width=60, height=60)
        for name, w in (("micwin", self.mic), ("nextwin", self.next_btn), ("voicewin", self.voice),
                        ("fieldwin", self.field), ("sendwin", self.send)):
            c.create_window(0, 0, window=w, anchor="nw", tags=name)

        # Sphere items are created once and moved every frame (fast enough for 30 fps).
        self.glow = [c.create_oval(0, 0, 0, 0, outline="", fill=BG_TOP) for _ in range(16)]
        self.ring = c.create_oval(0, 0, 0, 0, outline="", width=1.5 * s)
        self.lines = [c.create_line(0, 0, 0, 0, width=max(1, 1.1 * s)) for _ in LINKS]
        self.dots = [c.create_oval(0, 0, 0, 0, outline="") for _ in range(len(POINTS))]
        self._fills = {}
        c.tag_raise("status")
        c.bind("<Configure>", self.layout)
        self.entry.focus_set()

    def grad(self, y: float) -> str:
        h = max(1, self.c.winfo_height())
        return blend(BG_TOP, BG_BOTTOM, y / h)

    def layout(self, event=None) -> None:
        c, s = self.c, self.s
        W, H = c.winfo_width(), c.winfo_height()
        if W < 50 or H < 50:
            return
        m = 32 * s
        c.delete("bg")
        bands = 72
        for i in range(bands):  # night desk gradient, top to bottom
            c.create_rectangle(0, H * i / bands, W, H * (i + 1) / bands + 1, outline="",
                               fill=blend(BG_TOP, BG_BOTTOM, i / (bands - 1)), tags="bg")
        rail_w = 440 * s
        x1, y1, x2, y2 = W - m - rail_w, m, W - m, H - m
        r = 24 * s  # conversation card with rounded corners and a hairline
        for (ax, ay) in ((x1, y1), (x2 - 2 * r, y1), (x1, y2 - 2 * r), (x2 - 2 * r, y2 - 2 * r)):
            c.create_oval(ax - 1, ay - 1, ax + 2 * r + 1, ay + 2 * r + 1, fill=CARD_LINE, outline="", tags="bg")
        c.create_rectangle(x1 + r, y1 - 1, x2 - r, y2 + 1, fill=CARD_LINE, outline="", tags="bg")
        c.create_rectangle(x1 - 1, y1 + r, x2 + 1, y2 - r, fill=CARD_LINE, outline="", tags="bg")
        for (ax, ay) in ((x1, y1), (x2 - 2 * r, y1), (x1, y2 - 2 * r), (x2 - 2 * r, y2 - 2 * r)):
            c.create_oval(ax, ay, ax + 2 * r, ay + 2 * r, fill=CARD, outline="", tags="bg")
        c.create_rectangle(x1 + r, y1, x2 - r, y2, fill=CARD, outline="", tags="bg")
        c.create_rectangle(x1, y1 + r, x2, y2 - r, fill=CARD, outline="", tags="bg")
        c.create_line(x1 + 28 * s, y1 + 92 * s, x2 - 28 * s, y1 + 92 * s, fill=CARD_LINE, tags="bg")
        c.tag_lower("bg")
        c.coords("railtitle", x1 + 28 * s, y1 + 28 * s)
        c.coords("railsub", x1 + 28 * s, y1 + 58 * s)
        c.coords("logwin", x1 + 24 * s, y1 + 106 * s)
        c.itemconfigure("logwin", width=rail_w - 48 * s, height=y2 - y1 - 130 * s)

        stage_w = x1 - m
        cx = stage_w / 2 + m / 2
        c.coords("wordmark", m + 8 * s, m)
        c.coords("tagline", m + 10 * s, m + 44 * s)
        c.coords("clock", x1 - 16 * s, m + 10 * s)

        field_y = H - m - 60 * s
        actions_y = field_y - 24 * s - 52 * s
        c.coords("fieldwin", m + 8 * s, field_y)
        c.itemconfigure("fieldwin", width=stage_w - 8 * s - 76 * s)
        c.coords("sendwin", m + stage_w - 68 * s, field_y)
        widths = [220 * s, 176 * s, 150 * s]
        gap = 12 * s
        x = cx - (sum(widths) + 2 * gap) / 2
        for tag, w in zip(("micwin", "nextwin", "voicewin"), widths):
            c.coords(tag, x, actions_y)
            x += w + gap
        for w, y in ((self.mic, actions_y), (self.next_btn, actions_y), (self.voice, actions_y),
                     (self.field, field_y), (self.send, field_y)):
            w.configure(bg=self.grad(y + 26 * s))
            w.redraw() if isinstance(w, Pill) else self._draw_field()

        # Left panel: the sphere in its own fixed area at the top, the state label right under it,
        # and the captions in a separate area below that ends above the buttons. The areas never overlap.
        self.caption_x, self.caption_w = cx, min(stage_w - 80 * s, 1000 * s)
        self.caption_bottom = actions_y - 28 * s
        top, label_h, gap, caption_min = m + 80 * s, 30 * s, 18 * s, 200 * s
        self.sphere_size = max(120, min(stage_w * 0.6, self.caption_bottom - top - label_h - gap - caption_min))
        self.sphere_c = (cx, top + self.sphere_size / 2)  # glow edge (1.45 units) = the area's edge
        label_y = top + self.sphere_size + 4 * s
        c.coords("status", cx, label_y)
        self.caption_top = label_y + label_h + gap
        c.itemconfigure("caption", width=self.caption_w)
        self._place_captions()

    def _place_captions(self) -> None:
        """'You: ...' as one smaller line, then Bulbul's reply at the largest size (22 down to 10 pt)
        that fits in at most 4 lines and ends above the buttons. If even 10 pt can't, the caption is cut
        at a word with an ellipsis (the full reply is always in the conversation panel)."""
        if not hasattr(self, "caption_top"):
            return
        c, s = self.c, self.s

        def place_you(size: int) -> None:  # one line, cut with an ellipsis; the reply goes under it
            measure = tkfont.Font(family=self.f_head, size=size)
            you = self.you_text
            if you and measure.measure(you) > self.caption_w:
                while you and measure.measure(you + "…") > self.caption_w:
                    you = you[:-1]
                you = you.rstrip() + "…"
            c.itemconfigure("you", text=you, font=(self.f_head, size))
            c.coords("you", self.caption_x, self.caption_top)
            y = self.caption_top + (measure.metrics("linespace") + 10 * s if you else 0)
            c.coords("caption", self.caption_x, y)

        def fits(size: int) -> bool:
            c.itemconfigure("caption", font=(self.f_head_med, size))
            box = c.bbox("caption")
            if not box:
                return True
            line = tkfont.Font(family=self.f_head_med, size=size).metrics("linespace")
            return round((box[3] - box[1]) / line) <= 4 and box[3] <= self.caption_bottom

        place_you(14)  # largest "You" line first, so the reply size found below also fits with a smaller one
        c.itemconfigure("caption", text=self.caption_text)
        size = next((size for size in range(22, 9, -1) if fits(size)), None)
        if size is None:
            size, words = 10, self.caption_text.split()
            while len(words) > 1:
                words.pop()
                c.itemconfigure("caption", text=" ".join(words).rstrip(",.;:") + "…")
                if fits(10):
                    break
        place_you(max(9, min(14, size - 3)))  # "You" stays smaller than the reply; moving it up only frees room

    def _draw_field(self) -> None:
        f, s = self.field, self.s
        w, h = f.winfo_width(), f.winfo_height()
        if w < 10:
            return
        f.delete("all")
        focused = self.root.focus_get() is self.entry
        pill(f, 2, 2, w - 2, h - 2, FIELD, outline=STATE_COLOURS["idle"] if focused else CARD_LINE,
             width=2 if focused else 1)
        f.create_window(26 * s, h / 2, window=self.entry, anchor="w", width=w - 52 * s)
        if not hasattr(self, "hint"):  # hint sits on top of the entry (canvas text can't, windows cover it)
            self.hint = tk.Label(f, text="Type a question about your week, then press Enter", bg=FIELD,
                                 fg=MUTED, font=(self.f_head, 13), cursor="xterm", bd=0, padx=0)
            self.hint.bind("<Button-1>", lambda e: self.entry.focus_set())
        if self.entry.get():
            self.hint.place_forget()
        else:
            self.hint.place(x=27 * s, y=h / 2, anchor="w")
            self.hint.lift()

    def _voice_look(self) -> None:
        on = self.speak_on
        self.voice.update_look(text="Voice on" if on else "Voice off",
                               icon=lambda c, x, y, s, col: icon_speaker(c, x, y, s, col, on),
                               fg=SNOW if on else MUTED)

    # ---------- UI thread ----------

    def append(self, line: str) -> None:
        s = line.strip()
        if not s:
            return
        if s.startswith("Bulbul (proactive):"):
            tag = "proactive"
            self.show_caption(s.split(":", 1)[1].strip(), STATE_COLOURS["speaking"], you="")
            self.pulse_at = time.time()
        elif s.startswith("Bulbul:"):
            tag = "bulbul"
            self.show_caption(s.split(":", 1)[1].strip(), SNOW)
            self.pulse_at = time.time()
        elif s.startswith("You"):
            tag = "you"
            self.show_caption("", SNOW, you="You: " + s.split(":", 1)[1].strip())
        elif s.startswith("[tool]"):
            tag = "tool"
        elif s.startswith(("(error", "(startup error", "(scheduler error")):
            tag = "error"
            self.show_caption("Something went wrong. The details are in the conversation.",
                              STATE_COLOURS["listening"])
        elif s.startswith("(didn't catch"):
            tag = "note"
            self.show_caption("I didn't catch that. Press Talk to Bulbul and try again.", SECOND)
        else:
            tag = "note"
        self.log.configure(state="normal")
        self.log.insert("end", s + "\n", tag)
        self.log.configure(state="disabled")
        self.log.see("end")

    def show_caption(self, text: str, colour: str, you: str | None = None, you_colour: str = SECOND) -> None:
        self.caption_text = text
        self.c.itemconfigure("caption", fill=colour)
        if you is not None:
            self.you_text = you
            self.c.itemconfigure("you", fill=you_colour)
        self._place_captions()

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
        self.c.itemconfigure("clock", text=datetime.now(b.TZ).strftime("%a %d %b  %H:%M"))
        self.draw_sphere()
        self.root.after(40, self.tick)  # 25 fps keeps the UI thread free for typing and clicks

    def draw_sphere(self) -> None:
        if not hasattr(self, "sphere_c"):
            return
        c, now = self.c, time.time()
        t, dt = now - self.t0, now - self.last_t
        self.last_t = now
        target = STATE_COLOURS[self.state]
        self.colour = blend(self.colour, target, 0.3)  # colour eases to the new state in about 0.3 s
        if self.state == "listening" and self.chunks:
            raw = min(1.0, float(np.sqrt(np.mean(self.chunks[-1].astype(np.float64) ** 2))) / 2500)
        elif self.state == "speaking":
            raw = b.speech_level()
        else:
            raw = 0.0
        self.level += (raw - self.level) * (0.45 if raw > self.level else 0.18)
        pulse = max(pulse_value((now - self.pulse_at) * 30), 0.85 * self.level)
        ring = (now - self.pulse_at) * 30 / 40
        self.rot_y += dt * 0.32 * (2.6 if self.state == "thinking" else 1.0)

        # Video motion: breathe 2.2% over 4.2 s, swell 7% on a pulse, per-point wobble.
        scale = (1 + 0.022 * math.sin(t * math.pi * 2 / 4.2)) * (1 + 0.07 * pulse)
        rot_x = 0.38 + 0.06 * math.sin(t * 0.5)
        cyr, syr, cxr, sxr = math.cos(self.rot_y), math.sin(self.rot_y), math.cos(rot_x), math.sin(rot_x)
        px, py, pz, ph = POINTS[:, 0], POINTS[:, 1], POINTS[:, 2], POINTS[:, 3]
        r = scale * (1 + 0.03 * np.sin(t * 1.4 + ph) + 0.05 * pulse * np.sin(ph * 3))
        x1 = px * cyr + pz * syr
        z1 = -px * syr + pz * cyr
        y2 = py * cxr - z1 * sxr
        z2 = py * sxr + z1 * cxr
        persp = SPHERE_PERSPECTIVE / (SPHERE_PERSPECTIVE - z2 * r)
        unit = self.sphere_size / 2.9
        ccx, ccy = self.sphere_c
        sx, sy = ccx + x1 * r * persp * unit, ccy + y2 * r * persp * unit
        depth = (z2 + 1) / 2
        bg = self.grad(ccy)

        glow = 0.22 + 0.18 * pulse  # radial glow, r = 1.45 units, as in the video
        for k, item in enumerate(self.glow):
            f = 1 - k / len(self.glow)
            op = glow * (1 - f / 0.55 * 0.65) if f <= 0.55 else glow * 0.35 * (1 - (f - 0.55) / 0.45)
            rr = 1.45 * f * unit
            c.coords(item, ccx - rr, ccy - rr, ccx + rr, ccy + rr)
            self._fill(item, blend(bg, self.colour, op))
        if ring < 1:
            rr = (1.02 + 0.36 * (1 - (1 - ring) ** 3)) * unit
            c.coords(self.ring, ccx - rr, ccy - rr, ccx + rr, ccy + rr)
            c.itemconfigure(self.ring, outline=blend(bg, self.colour, 0.55 * (1 - ring)), state="normal")
        else:
            c.itemconfigure(self.ring, state="hidden")
        for item, (a, bb) in zip(self.lines, LINKS):
            d = (depth[a] + depth[bb]) / 2
            c.coords(item, sx[a], sy[a], sx[bb], sy[bb])
            self._fill(item, blend(bg, self.colour, round((0.06 + d * d * 0.42 + 0.15 * pulse) * 20) / 20))
        for i, item in enumerate(self.dots):
            rad = (0.008 + 0.014 * depth[i]) * unit + 0.4
            c.coords(item, sx[i] - rad, sy[i] - rad, sx[i] + rad, sy[i] + rad)
            self._fill(item, blend(bg, self.colour, round((0.25 + 0.75 * depth[i]) * 20) / 20))
        word = STATE_WORDS[self.state]
        c.itemconfigure("status", text=word, fill=blend(self.colour, SNOW, 0.2))

    def _fill(self, item: int, colour: str) -> None:
        if self._fills.get(item) != colour:  # only touch Tk when the colour actually changed
            self._fills[item] = colour
            self.c.itemconfigure(item, fill=colour)

    def send_text(self) -> None:
        text = self.entry.get().strip()
        if not text:
            return
        self.entry.delete(0, "end")
        self._draw_field()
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
            self.mic.update_look(text="Stop and send", icon=icon_stop, fill=STATE_COLOURS["listening"])
            self.show_caption("", SNOW, you="")
        else:
            self.stream.stop()
            self.stream.close()
            self.stream = None
            self.mic.update_look(text="Talk to Bulbul", icon=icon_mic, fill=STATE_COLOURS["idle"])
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
