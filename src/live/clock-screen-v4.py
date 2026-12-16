#!/usr/bin/env python3
"""Fish³ clock check and clock setter (Tk), same rules as clock-wizard-v4.py.

Every start: the time is shown for WAIT_SECONDS; any key opens the setter.
Very first start (MA3 not yet installed): the time only, no change. The
setter changes Day/Month/Year/Hour/Minute with the arrow keys, or accepts the
typed form YYYY-MM-DD HH:MM; Enter sets, Esc keeps the current time, and
PROMPT_SECONDS without a key gives up. A valid choice becomes the same one
"SET <epoch>" request line for the root clock service, which validates it
again. Exit status 70 means Tk is unavailable: the caller falls back to the
xterm wizard. Never blocks the aquarium.
"""
import calendar
import datetime
import importlib.util
from pathlib import Path
import sys
import threading

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("clock_wizard", HERE / "clock-wizard-v4.py")
wizard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wizard)

NAVY, DEEP, LINE, BRASS, CREAM, SOFT, MUTED = "#0E1A2B", "#16263B", "#3A4A5F", "#C9A45C", "#EDE6D6", "#C7CFD9", "#A9B4C2"
MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")
FIELDS = ("day", "month", "year", "hour", "minute")


def clamp_day(values):
    days = calendar.monthrange(values["year"], values["month"])[1]
    values["day"] = min(values["day"], days)
    return values


def step(values, field, delta):
    """Spinner arithmetic with wrap-around; years stay inside the wizard's range."""
    v = dict(values)
    if field == "day":
        days = calendar.monthrange(v["year"], v["month"])[1]
        v["day"] = (v["day"] - 1 + delta) % days + 1
    elif field == "month":
        v["month"] = (v["month"] - 1 + delta) % 12 + 1
    elif field == "year":
        v["year"] = min(2099, max(2024, v["year"] + delta))
    elif field == "hour":
        v["hour"] = (v["hour"] + delta) % 24
    elif field == "minute":
        v["minute"] = (v["minute"] + delta) % 60
    return clamp_day(v)


def entry_text(values):
    return "%(year)04d-%(month)02d-%(day)02d %(hour)02d:%(minute)02d" % values


def _settings():
    """The Settings module (round switch and circle maths), if this image has it."""
    try:
        spec = importlib.util.spec_from_file_location("fish3_settings", HERE / "appliance-settings-v4.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except Exception:
        return None


def circle_for(width, height, state, circle_args=None):
    """(left, top, diameter) when the round layout applies, else None: a square
    screen, or the round-screen switch (owner, Dec 2026) at the mask's circle."""
    settings = _settings()
    round_on, size, x, y = False, 100, 50, 50
    if circle_args:
        round_on, (size, x, y) = True, (int(v) for v in circle_args)
    elif settings is not None:
        try:
            round_on, size, x, y = settings.round_values(state)
        except Exception:
            pass
    if not round_on and width != height:
        return None
    if settings is not None:
        return settings.round_circle(width, height, round_on, size, x, y)
    d = min(width, height)
    return (width - d) // 2, (height - d) // 2, d


class Screen:
    def __init__(self, tk, state, circle_args=None):
        self.tk, self.state = tk, state
        self.zone = wizard.zone_name(state)
        self.tz = wizard.tzinfo(self.zone)
        self.root = tk.Tk()
        width, height = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.root.geometry(f"{width}x{height}+0+0")
        circle = circle_for(width, height, state, circle_args)
        self.round = circle is not None
        self.root.configure(bg="black" if self.round else NAVY, cursor="none")
        self.root.attributes("-fullscreen", True)
        # Round panels are tiny: type scales with the circle's diameter.
        if self.round:
            left, top, d = circle
            self.unit, self.cx, self.cy, self.r = d / 720, left + d / 2, top + d / 2, d / 2
        else:
            # The layout is ~540 units tall: wide bar panels (1920x480) size from the height.
            self.unit, self.cx, self.cy = min(width / 1280, height / 540), width / 2, height / 2
        self.canvas = tk.Canvas(self.root, width=width, height=height, bg=self.root["bg"], highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.w, self.h = width, height
        self.result = "V4_CLOCK_WIZARD=TIMEOUT"
        self.mode = "check"
        self.root.bind("<Key>", self.on_key)
        self.root.after(300, self.root.focus_force)

    def font(self, px, bold=False):
        return ("DejaVu Sans", -max(12, int(px * self.unit)), "bold" if bold else "normal")

    def text(self, y, value, px, color=CREAM, bold=False, x=None):
        self.canvas.create_text(self.cx if x is None else x, y, text=value, fill=color,
                                font=self.font(px, bold), justify="center")

    def backdrop(self):
        self.canvas.delete("all")
        if self.round:
            r = self.r
            self.canvas.create_oval(self.cx - r, self.cy - r, self.cx + r, self.cy + r, fill=NAVY, outline=LINE, width=2)
        else:
            m = 24 * self.unit
            self.canvas.create_rectangle(m, m, self.w - m, self.h - m, outline=LINE)

    def heading(self, label):
        y = self.cy - (300 if self.round else 270) * self.unit
        if not self.round:
            y = max(y, 46 * self.unit)   # wide bar panels: keep it below the top edge
        self.text(y, label, 24 if self.round else 20, BRASS, True)

    # ---- clock check ---------------------------------------------------
    def check(self, first_start):
        self.first = first_start
        self.left = wizard.FIRST_BOOT_SHOW_SECONDS if first_start else wizard.WAIT_SECONDS
        self.total = self.left
        self.tick()

    def tick(self):
        if self.mode != "check":
            return
        now = datetime.datetime.now(self.tz)
        self.backdrop()
        self.heading("FISH³ CLOCK")
        u, r = self.unit, self.round
        self.text(self.cy - (60 if r else 70) * u, now.strftime("%H:%M"), 156 if r else 132, CREAM, True)
        self.text(self.cy + (55 if r else 40) * u, now.strftime("%a %-d %b" if r else "%A %-d %B %Y"), 32 if r else 26, SOFT)
        if self.first:
            self.text(self.cy + 130 * u, "First start:\nsetting up the aquarium.\nClock can be set next time." if r else
                      "First start: setting up the aquarium.\nThe clock can be set next time.", 29 if r else 22, SOFT)
        else:
            self.text(self.cy + (130 if r else 120) * u, "Any key:\nset the clock" if r else "Press any key to set the clock", 30 if r else 22)
        bar = (240 if r else 420) * u
        y = self.cy + (250 if r else 200) * u
        self.canvas.create_rectangle(self.cx - bar / 2, y, self.cx + bar / 2, y + 6 * u, fill="#22324A", width=0)
        self.canvas.create_rectangle(self.cx - bar / 2, y, self.cx - bar / 2 + bar * self.left / self.total, y + 6 * u, fill=BRASS, width=0)
        self.text(y + 26 * u, f"Aquarium in {self.left} s" if r else f"The aquarium starts in {self.left} s", 29 if r else 15, MUTED)
        if self.left <= 0:
            self.result = "V4_CLOCK_WIZARD=FIRST_BOOT_SKIPPED" if self.first else "V4_CLOCK_WIZARD=TIMEOUT"
            self.root.quit()
            return
        self.left -= 1
        self.root.after(1000, self.tick)

    # ---- setter ---------------------------------------------------------
    def setter(self):
        self.mode = "set"
        now = datetime.datetime.now(self.tz)
        self.values = {"day": now.day, "month": now.month, "year": now.year, "hour": now.hour, "minute": now.minute}
        self.field, self.typed, self.idle = 0, "", wizard.PROMPT_SECONDS
        self.draw_setter()
        self.root.after(1000, self.count_idle)

    def count_idle(self):
        if self.mode != "set":
            return
        self.idle -= 1
        if self.idle <= 0:
            self.result = "V4_CLOCK_WIZARD=PROMPT_TIMEOUT"
            self.root.quit()
            return
        self.root.after(1000, self.count_idle)

    def draw_setter(self, note=""):
        self.backdrop()
        self.heading("SET THE CLOCK")
        u, r = self.unit, self.round
        v = self.values
        shown = {"day": "%02d" % v["day"], "month": MONTHS[v["month"] - 1], "year": "%04d" % v["year"],
                 "hour": "%02d" % v["hour"], "minute": "%02d" % v["minute"]}
        widths = {"day": 96, "month": 122, "year": 150, "hour": 104, "minute": 104} if r else \
                 {"day": 120, "month": 150, "year": 170, "hour": 120, "minute": 120}
        rows = (("day", "month", "year"), ("hour", "minute")) if r else (("day", "month", "year", "hour", "minute"),)
        gap = (12 if r else 40) * u
        for row_index, row in enumerate(rows):
            total = sum(widths[f] * u for f in row) + gap * (len(row) - 1)
            x = self.cx - total / 2
            y = self.cy - ((95 - row_index * 150) if r else 40) * u
            for name in row:
                w = widths[name] * u
                on = FIELDS[self.field] == name
                self.canvas.create_rectangle(x, y - 45 * u, x + w, y + 45 * u, fill=DEEP if on else NAVY,
                                             outline=BRASS if on else LINE, width=2 if on else 1)
                label = {"month": "MON", "minute": "MIN"}.get(name, name.upper()) if r else name.upper()
                self.text(y - 62 * u, label, 26 if r else 14, BRASS if on else MUTED, x=x + w / 2)
                self.text(y, shown[name], 50 if r else 56, CREAM, True, x=x + w / 2)
                self.text(y - 34 * u, "▲", 13, BRASS if on else LINE, x=x + w / 2)
                self.text(y + 36 * u, "▼", 13, BRASS if on else LINE, x=x + w / 2)
                x += w + gap
        hint = self.typed or ("↑ ↓ change · ← → move" if r else "↑ ↓ or type YYYY-MM-DD HH:MM · ← → or Tab to move · 24-hour")
        self.text(self.cy + (178 if r else 110) * u, note or hint, 29 if r else 16, MUTED if not self.typed else CREAM)
        self.text(self.cy + (250 if r else 230) * u, "Enter sets · Esc keeps" if r else
                  "Enter: set · Esc: keep current time", 29 if r else 17, SOFT)
        if self.zone != "UTC" and not r:
            self.text(self.cy - 200 * u, "Daylight saving: changes automatically", 15, MUTED)

    def apply(self):
        text = self.typed if self.typed.strip() else entry_text(self.values)
        epoch = wizard.parse(text, self.tz)
        if epoch is None:
            self.typed = ""
            self.draw_setter("Not a valid date and time. Try again.")
            return
        self.mode = "wait"
        self.backdrop()
        self.heading("SET THE CLOCK")
        self.text(self.cy, "Setting the clock…", 30)

        def work():
            wizard.write_request(self.state, epoch)
            result = wizard.wait_result(self.state)
            self.root.after(0, lambda: self.finish(result))
        threading.Thread(target=work, daemon=True).start()

    def finish(self, result):
        self.backdrop()
        self.heading("SET THE CLOCK")
        if result is None:
            self.result = "V4_CLOCK_WIZARD=NO_RESULT"
            self.text(self.cy, "The clock service did not answer.\nThe clock is unchanged.", 26)
        else:
            self.result = "V4_CLOCK_WIZARD=REQUESTED"
            self.text(self.cy, result.strip()[:120], 24)
        self.root.after(3000, self.root.quit)

    def on_key(self, event):
        key = event.keysym
        if self.mode == "check":
            if not self.first:
                self.setter()
            return
        if self.mode != "set":
            return
        self.idle = wizard.PROMPT_SECONDS
        if key == "Escape":
            self.result = "V4_CLOCK_WIZARD=CANCELLED"
            self.root.quit()
        elif key in ("Return", "KP_Enter"):
            self.apply()
        elif key in ("Up", "Down"):
            self.typed = ""
            self.values = step(self.values, FIELDS[self.field], 1 if key == "Up" else -1)
            self.draw_setter()
        elif key in ("Left", "Right", "Tab", "ISO_Left_Tab"):
            delta = -1 if key in ("Left", "ISO_Left_Tab") else 1
            self.field = (self.field + delta) % len(FIELDS)
            self.draw_setter()
        elif key == "BackSpace":
            self.typed = self.typed[:-1]
            self.draw_setter()
        elif event.char and event.char in "0123456789-: " and len(self.typed) < 16:
            self.typed += event.char
            self.draw_setter()


SETTER_EXIT = {"V4_CLOCK_WIZARD=REQUESTED": 0, "V4_CLOCK_WIZARD=NO_RESULT": 3}


def main(state=wizard.STATE, setter=False, circle_args=None):
    """Boot clock check, or with setter=True the setter alone (Settings, Dec 2026):
    exit 0 set, 2 kept (Esc or no key), 3 no answer from the clock service, 70 no Tk."""
    try:
        import tkinter as tk
    except ImportError:
        return 70
    try:
        screen = Screen(tk, state, circle_args)
    except tk.TclError:
        return 70
    if setter:
        screen.first = False
        screen.setter()
    else:
        screen.check(not wizard.install_done(state))
    screen.root.mainloop()
    wizard.record(state, screen.result.replace("V4_CLOCK_WIZARD", "V4_CLOCK_SETTINGS") if setter else screen.result)
    if setter:
        try:
            screen.root.destroy()
        except tk.TclError:
            pass
        return SETTER_EXIT.get(screen.result, 2)
    try:
        screen.root.destroy()
    except tk.TclError:
        pass
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--measuring"]:
        import tkinter as tk
        screen = Screen(tk, wizard.STATE)
        screen.root.unbind("<Key>")
        screen.backdrop()
        screen.text(screen.cy - 32 * screen.unit, "Measuring graphics", 36, BRASS, True)
        screen.text(screen.cy + 32 * screen.unit, "The aquarium will restart", 29)
        screen.text(screen.cy + 70 * screen.unit, "a few times.", 29)
        screen.root.after(2200, screen.root.destroy)
        screen.root.mainloop()
        sys.exit(0)
    if sys.argv[1:2] == ["--setter"]:
        # --setter [SIZE X Y]: from Settings; the circle follows the unsaved round-screen choice.
        extra = sys.argv[2:]
        sys.exit(main(setter=True, circle_args=extra if len(extra) == 3 and all(v.isdigit() for v in extra) else None))
    try:
        sys.exit(main())
    except Exception:
        wizard.record(wizard.STATE, "V4_CLOCK_WIZARD=ERROR")
        sys.exit(0)
