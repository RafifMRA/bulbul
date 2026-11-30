"""Bulbul desktop UI: the laptop window stands in for the talking sphere.

Run:  .\\.venv\\Scripts\\python.exe bulbul_ui.py [--speak]
"""

import argparse
import math
import queue
import sys
import threading
import time
import tkinter as tk

import sounddevice as sd

import bulbul as b

BG, PANEL, TEXT, MUTED = "#11151c", "#171c24", "#e6e9ef", "#7d8590"
STATES = {  # state: (sphere colour, status text)
    "starting": ("#4b5563", "Connecting to your calendar..."),
    "idle": ("#3fb6a8", "Ready. Type, or click the mic and talk."),
    "listening": ("#e5534b", "Listening... click the mic again to stop."),
    "thinking": ("#e0a83a", "Thinking..."),
    "speaking": ("#8b7cf6", "Speaking..."),
    "closing": ("#4b5563", "Saving today's journal..."),
}


def blend(hex1: str, hex2: str, t: float) -> str:
    """Mix two #rrggbb colours: t=0 gives hex1, t=1 gives hex2."""
    a = [int(hex1[i:i + 2], 16) for i in (1, 3, 5)]
    c = [int(hex2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, c))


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
        self.t0 = time.time()
        self._build()
        sys.stdout = LineOutbox(self.ui_queue)
        threading.Thread(target=self.worker, daemon=True).start()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.tick()

    # ---------- layout ----------

    def _build(self) -> None:
        r = self.root
        r.title("Bulbul")
        r.configure(bg=BG)
        r.geometry("1280x800")
        r.minsize(960, 640)
        r.state("zoomed")  # full screen for recording; controls are packed bottom-first so they never clip

        left = tk.Frame(r, bg=BG)
        left.pack(side="left", fill="y", padx=(24, 12), pady=24)
        btn = dict(font=("Segoe UI Semibold", 11), relief="flat", bd=0, cursor="hand2", padx=14, pady=8)
        self.speak_var = tk.BooleanVar(value=self.speak_on)
        tk.Checkbutton(left, text="Speak replies aloud", variable=self.speak_var, command=self.on_speak_toggle,
                       bg=BG, fg=TEXT, selectcolor=PANEL, activebackground=BG, activeforeground=TEXT,
                       font=("Segoe UI", 10)).pack(side="bottom", anchor="w")
        tk.Button(left, text="Heads-up: what's next?", bg="#2b3340", fg=TEXT, activebackground="#384252",
                  activeforeground=TEXT, command=lambda: self.jobs.put(("nudge",)),
                  **btn).pack(side="bottom", fill="x", pady=8)
        self.mic = tk.Button(left, text="Mic: start talking", bg="#2b3340", fg=TEXT,
                             activebackground="#384252", activeforeground=TEXT, command=self.toggle_mic, **btn)
        self.mic.pack(side="bottom", fill="x")
        tk.Label(left, text="Bulbul", bg=BG, fg=TEXT, font=("Segoe UI Semibold", 22)).pack(anchor="w")
        tk.Label(left, text="your second brain for a busy week", bg=BG, fg=MUTED,
                 font=("Segoe UI", 10)).pack(anchor="w")
        self.canvas = tk.Canvas(left, width=380, height=380, bg=BG, highlightthickness=0)
        self.canvas.pack(pady=(18, 6))
        self.status = tk.Label(left, text="", bg=BG, fg=MUTED, font=("Segoe UI", 11), wraplength=360)
        self.status.pack(pady=(0, 16))

        right = tk.Frame(r, bg=BG)
        right.pack(side="left", fill="both", expand=True, padx=(12, 24), pady=24)
        row = tk.Frame(right, bg=BG)
        row.pack(side="bottom", fill="x", pady=(12, 0))
        self.log = tk.Text(right, bg=PANEL, fg=TEXT, relief="flat", wrap="word", padx=16, pady=14, height=1,
                           font=("Segoe UI", 11), state="disabled", spacing1=2, spacing3=6)
        self.log.pack(fill="both", expand=True)
        self.log.tag_configure("you", foreground="#9ecbff", font=("Segoe UI Semibold", 11))
        self.log.tag_configure("bulbul", foreground=TEXT, font=("Segoe UI", 12))
        self.log.tag_configure("proactive", foreground="#c4b5fd", font=("Segoe UI Semibold", 12))
        self.log.tag_configure("tool", foreground="#6fbf8f", font=("Consolas", 9))
        self.log.tag_configure("note", foreground=MUTED, font=("Segoe UI", 9))

        self.entry = tk.Entry(row, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat", font=("Segoe UI", 12))
        self.entry.pack(side="left", fill="x", expand=True, ipady=8, padx=(0, 10))
        self.entry.bind("<Return>", lambda e: self.send_text())
        tk.Button(row, text="Send", bg="#3fb6a8", fg="#0b1f1c", activebackground="#57c9bb",
                  command=self.send_text, **btn).pack(side="left")
        self.entry.focus_set()

    # ---------- UI thread ----------

    def append(self, line: str) -> None:
        s = line.strip()
        if not s:
            return
        tag = ("proactive" if s.startswith("Bulbul (proactive)") else "bulbul" if s.startswith("Bulbul:")
               else "you" if s.startswith("You") else "tool" if s.startswith("[tool]") else "note")
        self.log.configure(state="normal")
        self.log.insert("end", s + "\n", tag)
        self.log.configure(state="disabled")
        self.log.see("end")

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
        self.draw_sphere()
        self.status.configure(text=STATES[self.state][1])
        self.root.after(33, self.tick)

    def draw_sphere(self) -> None:
        c, t = self.canvas, time.time() - self.t0
        colour = STATES[self.state][0]
        speed, amp = {"listening": (7.0, 0.07), "speaking": (11.0, 0.08), "thinking": (3.0, 0.03)}.get(
            self.state, (1.6, 0.025))
        wobble = math.sin(t * speed) + (0.4 * math.sin(t * speed * 2.3) if self.state == "speaking" else 0)
        radius = 112 * (1 + amp * wobble)
        cx = cy = 190
        c.delete("all")
        for i in range(6, 0, -1):  # glow: rings fading into the background
            g = radius + i * 9
            c.create_oval(cx - g, cy - g, cx + g, cy + g, fill=blend(colour, BG, 0.55 + i * 0.07), outline="")
        c.create_oval(cx - radius, cy - radius, cx + radius, cy + radius, fill=colour, outline="")
        h = radius * 0.45  # highlight for a 3D look
        c.create_oval(cx - radius * 0.62, cy - radius * 0.68, cx - radius * 0.62 + h, cy - radius * 0.68 + h * 0.8,
                      fill=blend(colour, "#ffffff", 0.45), outline="")
        if self.state == "thinking":
            g = radius + 20
            c.create_arc(cx - g, cy - g, cx + g, cy + g, start=-t * 240 % 360, extent=80,
                         style="arc", outline=colour, width=4)

    def send_text(self) -> None:
        text = self.entry.get().strip()
        if not text:
            return
        self.entry.delete(0, "end")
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
            self.mic.configure(text="Mic: stop and send", bg="#e5534b")
        else:
            self.stream.stop()
            self.stream.close()
            self.stream = None
            self.mic.configure(text="Mic: start talking", bg="#2b3340")
            self.state = "thinking"
            self.jobs.put(("audio", b.to_wav(self.chunks)))

    def on_speak_toggle(self) -> None:
        self.speak_on = self.speak_var.get()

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
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    root = tk.Tk()
    App(root, args.speak)
    root.mainloop()


if __name__ == "__main__":
    main()
