"""Fish³ graphical installer: the same verified engine as install_console.py.

Screens: welcome (pre-erase checks) -> disk -> typed ERASE -> progress -> done,
or a problem screen that says nothing was erased. Keyboard first: Enter is the
main button, Esc goes back or cancels. Runs as the only X client (xinit).
"""
import os
from pathlib import Path
import queue
import stat
import subprocess
import sys
import threading
import time
from time import monotonic

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import install_checks as checks  # noqa: E402

MEDIUM = Path("/run/live/medium")
PACKAGE = MEDIUM / "fishtank-install"
PIN = HERE / "install-package.sha256"
STATUS = Path("/run/fish3-installer-gui")
LOGO = HERE / "fish3-logo.png"

NAVY, DEEP, LINE, RULE = "#0E1A2B", "#16263B", "#3A4A5F", "#22324A"
BRASS, CREAM, SOFT, MUTED, WARN, WARN_BG = "#C9A45C", "#EDE6D6", "#C7CFD9", "#A9B4C2", "#F0A57A", "#2A1E1E"


def rotate_portrait_panel():
    """Same rule as rotation=auto: a portrait-reporting panel is turned right."""
    try:
        out = subprocess.run(["xrandr", "--query"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return
    for line in out.splitlines():
        parts = line.split()
        if len(parts) > 2 and parts[1] == "connected":
            geometry = next((p for p in parts[2:] if "x" in p and "+" in p), "")
            try:
                width, height = (int(v) for v in geometry.split("+")[0].split("x"))
            except ValueError:
                return
            if height > width:
                subprocess.run(["xrandr", "--output", parts[0], "--rotate", "right"], timeout=10)
            return


class Engine:
    """Thin adapter over the console installer's verified functions."""

    def __init__(self):
        import install_package
        from install_console import installation_medium
        from target_policy import confirm, eligible
        from topology import snapshot
        self.install_package, self.medium = install_package, installation_medium
        self.confirm_policy, self.eligible, self.snapshot = confirm, eligible, snapshot
        self.boot = self.package = None

    def prepare(self):
        """Pre-erase checks. Returns dict of facts or raises ValueError(text)."""
        self.boot = self.medium(self.snapshot())
        if self.boot is None:
            raise ValueError("Start the computer from the original Fish³ installer USB.")
        try:
            self.package = self.install_package.read(PACKAGE, PIN.read_text().strip())
        except (OSError, ValueError):
            raise ValueError("The installation files on this USB stick are damaged. Write the image again.")
        from install_config import verified_source_config
        facts = {"problem": None, "warnings": (), "summary": "", "key": "", "lines": []}
        try:
            facts["secure_boot"] = checks.secure_boot(checks.SECURE_BOOT_VAR.read_bytes())
        except OSError:
            facts["secure_boot"] = False
        try:
            bits = Path("/sys/firmware/efi/fw_platform_size").read_text().strip()
        except OSError:
            bits = ""
        # The installed x64 loader is Debian's signed shim + GRUB; 32-bit UEFI
        # has no signed shim, so only there must Secure Boot be turned off.
        facts["secure_boot_blocks"] = facts["secure_boot"] and bits == "32"
        with verified_source_config(self.boot) as mount:
            data = self._small(mount / "settings.ini", 16384)
            problem, warnings, summary = checks.check_settings(data)
            facts.update(problem=problem, warnings=warnings, summary=summary)
            facts["key"] = checks.key_status(self._size(mount / "license.txt"))
            exe = mount / "MarineAquarium3.exe"
            if self._size(exe) is not None:
                import hashlib
                with exe.open("rb") as file:
                    if hashlib.file_digest(file, "sha256").hexdigest() != checks.MA3_SHA256:
                        facts["problem"] = ("MarineAquarium3.exe on the USB stick is not the supported "
                                            "official installer.")
        return facts

    @staticmethod
    def _size(path):
        try:
            info = path.lstat()
        except FileNotFoundError:
            return None
        return info.st_size if stat.S_ISREG(info.st_mode) else None

    def _small(self, path, limit):
        size = self._size(path)
        if size is None:
            return None
        if size > limit:
            return b"\0" * 5000  # reported as too large by the parser
        return path.read_bytes()

    def disks(self):
        return checks.choices(self.snapshot(), self.boot.device_number,
                              self.package.minimum_capacity, self.eligible)

    def install(self, target, phrase, progress):
        from install_config import configured_package
        current = self.medium(self.snapshot())
        if (current is None or not checks.confirmed(phrase)
                or not self.confirm_policy(target, checks.CONFIRM_WORD, self.boot, current,
                                           self.snapshot(), expected=checks.CONFIRM_WORD)):
            raise ValueError("The USB stick or disks changed after you confirmed. Nothing was erased.")

        def revalidate(selected, source):
            disks = self.snapshot()
            return self.medium(disks) == source and selected in self.eligible(source.device_number, disks)

        progress("Checking settings.ini and license.txt")
        with configured_package(self.package, self.boot) as prepared:
            progress.erasing = True
            prepared.write(target, self.boot, revalidate, progress)


class Progress:
    def __init__(self, post):
        self.post, self.stage, self.erasing, self.start = post, "", False, monotonic()

    def __call__(self, stage, done=0, total=0):
        self.stage = stage
        self.post(("progress", stage, done, total))


class App:
    def __init__(self, tk, engine):
        self.tk, self.engine = tk, engine
        self.root = tk.Tk()
        self.root.configure(bg=NAVY, cursor="left_ptr")
        width, height = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.root.geometry(f"{width}x{height}+0+0")
        self.root.attributes("-fullscreen", True)
        # Wide bar panels (Rock Pi X, 1920x480): size from the height and let text
        # use the full width; the 1280x720 scale gave ~10 px text there.
        wide = width >= 2.6 * height
        self.s = height / 540 if wide else max(0.6, min(width / 1280, height / 720))
        self.short = height < 600
        self.wrap = int(width * 0.96 - 120 * self.s) if wide else int(1000 * self.s)
        self.events = queue.Queue()
        self.logo = None
        try:
            image = tk.PhotoImage(file=str(LOGO))
            factor = max(1, round(image.height() / (46 * self.s)))
            self.logo = image.subsample(factor, factor)
        except tk.TclError:
            pass
        self.root.bind("<Escape>", lambda _e: self.on_escape())
        self.root.bind("<Return>", lambda _e: self.on_enter())
        self.root.bind("<KP_Enter>", lambda _e: self.on_enter())
        self.root.bind("<Up>", lambda _e: self.move(-1))
        self.root.bind("<Down>", lambda _e: self.move(1))
        self.frame = None
        self.enter = self.escape = None
        self.selected, self.rows, self.usable = 0, [], []
        self.root.after(100, self.poll)
        self.root.after(400, self.root.focus_force)
        self.checking()
        threading.Thread(target=self.run_checks, daemon=True).start()

    # ---- layout helpers -------------------------------------------------
    def font(self, size, weight="normal"):
        return ("DejaVu Sans", -max(10, int(size * self.s)), weight)

    def page(self, step):
        if self.frame is not None:
            self.frame.destroy()
        pad = int(48 * self.s) if not self.short else int(20 * self.s)
        outer = self.tk.Frame(self.root, bg=NAVY, highlightthickness=1, highlightbackground=LINE)
        outer.place(relx=0.5, rely=0.5, anchor="center", relwidth=0.96, relheight=0.94)
        self.frame = outer
        head = self.tk.Frame(outer, bg=NAVY)
        head.pack(fill="x", padx=pad, pady=(int(pad * 0.7), 0))
        if self.logo is not None:
            self.tk.Label(head, image=self.logo, bg=NAVY, bd=0, highlightthickness=1,
                          highlightbackground=BRASS).pack(side="left", padx=(0, int(14 * self.s)))
        self.tk.Label(head, text="FISH³ INSTALLER", font=self.font(26, "bold"), fg=CREAM, bg=NAVY).pack(side="left")
        self.tk.Label(head, text=step.upper(), font=self.font(15, "bold"),
                      fg=WARN if step == "Stopped" else BRASS, bg=NAVY).pack(side="right")
        self.tk.Frame(outer, bg=BRASS, height=max(2, int(2 * self.s))).pack(fill="x", padx=pad, pady=(int(12 * self.s), 0))
        body = self.tk.Frame(outer, bg=NAVY)
        body.pack(fill="both", expand=True, padx=pad, pady=(int(22 * self.s), 0))
        foot = self.tk.Frame(outer, bg=NAVY)
        foot.pack(fill="x", side="bottom", padx=pad, pady=int(pad * 0.6))
        return body, foot

    def heading(self, parent, text, size=38):
        label = self.tk.Label(parent, text=text, font=self.font(size, "bold"), fg=CREAM, bg=NAVY,
                              justify="left", anchor="w", wraplength=self.wrap)
        label.pack(anchor="w")
        return label

    def para(self, parent, text, size=19, color=SOFT, pady=(10, 0)):
        label = self.tk.Label(parent, text=text, font=self.font(size), fg=color, bg=NAVY, justify="left",
                              anchor="w", wraplength=self.wrap)
        label.pack(anchor="w", pady=tuple(int(v * self.s) for v in pady))
        return label

    def button(self, parent, text, command, primary=False, side="right"):
        widget = self.tk.Button(parent, text=text, command=command, font=self.font(19, "bold" if primary else "normal"),
                                fg=NAVY if primary else CREAM, bg=BRASS if primary else NAVY,
                                activebackground="#E3C47E" if primary else DEEP,
                                activeforeground=NAVY if primary else CREAM, relief="flat", bd=0,
                                highlightthickness=1, highlightbackground=BRASS if primary else LINE,
                                padx=int(28 * self.s), pady=int(10 * self.s), cursor="hand2")
        widget.pack(side=side, padx=(int(14 * self.s), 0) if side == "right" else (0, int(14 * self.s)))
        return widget

    def keys(self, enter=None, escape=None):
        self.enter, self.escape = enter, escape

    def on_enter(self):
        if self.enter:
            self.enter()

    def on_escape(self):
        if self.escape:
            self.escape()

    # ---- worker plumbing ------------------------------------------------
    def poll(self):
        try:
            while True:
                event = self.events.get_nowait()
                getattr(self, "got_" + event[0])(*event[1:])
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    def run_checks(self):
        try:
            self.events.put(("checks", self.engine.prepare()))
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            text = str(error) if isinstance(error, ValueError) and str(error).endswith(".") else \
                "The installer USB could not be read. Write the image again and retry."
            self.events.put(("problem", "Fish³ can't start the installer", text, None))

    # ---- screens --------------------------------------------------------
    def checking(self):
        body, _ = self.page("Starting")
        self.heading(body, "Checking the USB stick…")
        self.keys(None, None)

    def got_checks(self, facts):
        if facts["problem"]:
            self.got_problem("settings.ini needs a fix", facts["problem"],
                             "Fix it on the USB stick from any computer, then start the installer again.")
            return
        self.facts = facts
        self.welcome()

    def welcome(self):
        facts = self.facts
        body, foot = self.page("Step 1 of 4")
        self.heading(body, "This turns the computer into a dedicated aquarium.", 40)
        self.para(body, "Fish³ takes over one whole internal disk. There is no dual boot, no partition "
                        "choices and nothing to customise. When it is done, the computer starts straight "
                        "into Marine Aquarium 3 every time.")
        if not self.short:
            self.para(body, "Want to try it without changing anything? Use the Fish³ Live USB instead.")
        cards = self.tk.Frame(body, bg=NAVY)
        cards.pack(anchor="w", fill="x", pady=(int(22 * self.s), 0))
        settings_text = "settings.ini checked" if not facts["warnings"] else \
            f"{len(facts['warnings'])} line(s) will be ignored"
        for column, (title, text) in enumerate((("Settings file", settings_text),
                                                ("Registration", facts["key"]),
                                                ("Aquarium", facts["summary"]))):
            card = self.tk.Frame(cards, bg=NAVY, highlightthickness=1, highlightbackground=LINE)
            card.grid(row=0, column=column, sticky="nsew", padx=(0, int(14 * self.s)))
            cards.columnconfigure(column, weight=1, uniform="cards")
            self.tk.Label(card, text=title.upper(), font=self.font(13, "bold"), fg=BRASS, bg=NAVY,
                          anchor="w").pack(anchor="w", padx=int(18 * self.s), pady=(int(12 * self.s), 0))
            self.tk.Label(card, text=text, font=self.font(16), fg=CREAM, bg=NAVY, anchor="w", justify="left",
                          wraplength=max(int(300 * self.s), self.wrap // 3 - int(60 * self.s))).pack(
                anchor="w", padx=int(18 * self.s), pady=(int(4 * self.s), int(12 * self.s)))
        if facts.get("secure_boot_blocks"):
            self.para(body, "Secure Boot is on. This computer uses 32-bit UEFI, where the installed aquarium "
                            "cannot start with it: after installing, turn Secure Boot off in the firmware setup (BIOS).",
                      16, WARN, (12, 0))
        elif facts.get("secure_boot"):
            self.para(body, "Secure Boot is on. That's fine: the installed aquarium starts with it on.", 15, MUTED, (12, 0))
        for number, line in facts["warnings"][:3]:
            self.para(body, f"Line {number}: {line}  (not understood, will be ignored)", 15, WARN, (8, 0))
        self.button(foot, "Continue ▶", self.disk_screen, primary=True)
        self.button(foot, "Cancel and power off", self.power_off, side="left")
        self.keys(self.disk_screen, None)

    def disk_screen(self):
        try:
            self.usable, small = self.engine.disks()
        except (OSError, ValueError, subprocess.SubprocessError):
            self.usable, small = [], []
        if not self.usable:
            names = ", ".join(f"{d.model} ({checks.size_text(d.capacity)})" for d in small) or "none found"
            need = checks.size_text(self.engine.package.minimum_capacity)
            self.got_problem("No disk is big enough", f"Fish³ needs an internal disk of at least {need}. "
                             f"Internal disks: {names}.", "USB sticks and SD cards are never offered.")
            return
        body, foot = self.page("Step 2 of 4")
        self.heading(body, "Which disk should become the aquarium?")
        self.para(body, "Everything on the disk you pick will be erased. The USB stick you started from is not listed.")
        holder = self.tk.Frame(body, bg=NAVY)
        holder.pack(anchor="w", fill="x", pady=(int(18 * self.s), 0))
        self.rows = []
        for index, disk in enumerate(self.usable):
            row = self.tk.Frame(holder, bg=NAVY, highlightthickness=2)
            row.pack(fill="x", pady=(0, int(10 * self.s)))
            title = self.tk.Label(row, text=disk.model, font=self.font(21, "bold"), fg=CREAM, anchor="w")
            title.pack(anchor="w", padx=int(22 * self.s), pady=(int(12 * self.s), 0))
            detail = self.tk.Label(row, text=f"{checks.describe(disk)} · ID {disk.persistent_id}",
                                   font=self.font(14), fg=MUTED, anchor="w")
            detail.pack(anchor="w", padx=int(22 * self.s), pady=(int(2 * self.s), int(12 * self.s)))
            for widget in (row, title, detail):
                widget.bind("<Button-1>", lambda _e, i=index: self.pick(i))
            self.rows.append((row, title, detail))
        for disk in small[:2]:
            self.para(holder, f"{disk.model} · {checks.size_text(disk.capacity)} · too small", 15, MUTED, (0, 0))
        self.selected = 0
        self.pick(0)
        self.button(foot, "Use this disk ▶", self.confirm_screen, primary=True)
        self.button(foot, "Back", self.welcome)
        self.button(foot, "Cancel and power off", self.power_off, side="left")
        self.keys(self.confirm_screen, self.welcome)

    def pick(self, index):
        self.selected = index
        for i, (row, title, detail) in enumerate(self.rows):
            on = i == index
            for widget in (row, title, detail):
                widget.configure(bg=DEEP if on else NAVY)
            row.configure(highlightbackground=BRASS if on else LINE, highlightcolor=BRASS if on else LINE)

    def move(self, step):
        if self.rows and self.enter == self.confirm_screen:
            self.pick((self.selected + step) % len(self.rows))

    def confirm_screen(self):
        target = self.usable[self.selected]
        body, foot = self.page("Step 3 of 4")
        self.heading(body, "Last check before erasing")
        box = self.tk.Frame(body, bg=WARN_BG, highlightthickness=2, highlightbackground="#E08A5A")
        box.pack(anchor="w", fill="x", pady=(int(18 * self.s), 0))
        self.tk.Label(box, text="EVERYTHING ON THIS DISK WILL BE ERASED", font=self.font(14, "bold"), fg=WARN,
                      bg=WARN_BG).pack(anchor="w", padx=int(26 * self.s), pady=(int(16 * self.s), 0))
        self.tk.Label(box, text=target.model, font=self.font(26, "bold"), fg=CREAM, bg=WARN_BG).pack(anchor="w", padx=int(26 * self.s))
        self.tk.Label(box, text=f"{checks.describe(target)} · ID {target.persistent_id}", font=self.font(15),
                      fg="#D9C9C0", bg=WARN_BG).pack(anchor="w", padx=int(26 * self.s), pady=(0, int(16 * self.s)))
        self.para(body, "Files, programs and any other operating system on it will be gone. This cannot be undone.")
        self.tk.Label(body, text=f"Type {checks.CONFIRM_WORD} and press Enter to continue", font=self.font(18),
                      fg=CREAM, bg=NAVY).pack(anchor="w", pady=(int(14 * self.s), int(6 * self.s)))
        self.word = self.tk.StringVar()
        entry = self.tk.Entry(body, textvariable=self.word, font=self.font(24, "bold"), width=12, bg="#0A1422",
                              fg=CREAM, insertbackground=CREAM, relief="flat", highlightthickness=2,
                              highlightbackground=BRASS, highlightcolor=BRASS)
        entry.pack(anchor="w")
        entry.focus_set()
        go = self.button(foot, "Erase and install", self.start_install, primary=True)
        self.button(foot, "Back", self.disk_screen)
        self.button(foot, "Cancel and power off", self.power_off, side="left")

        def refresh(*_):
            ready = checks.confirmed(self.word.get())
            go.configure(bg=BRASS if ready else LINE, fg=NAVY if ready else MUTED)
        self.word.trace_add("write", refresh)
        refresh()
        self.keys(self.start_install, self.disk_screen)

    def start_install(self):
        if not checks.confirmed(self.word.get()):
            return
        target, phrase = self.usable[self.selected], self.word.get()
        self.touched_disk = True
        self.progress_screen()
        self.progress = Progress(self.events.put)
        threading.Thread(target=self.run_install, args=(target, phrase), daemon=True).start()

    def run_install(self, target, phrase):
        try:
            self.engine.install(target, phrase, self.progress)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            if self.progress.erasing:
                self.events.put(("failed", self.progress.stage))
            else:
                text = str(error) if isinstance(error, ValueError) else "The installer could not read the USB stick."
                self.events.put(("problem", "Installation stopped", text, "Nothing has been erased."))
            return
        self.events.put(("done",))

    STAGES = ("Checking settings.ini and license.txt", "Erasing and preparing the disk",
              "Copying the aquarium system", "Copying your settings and key", "Checking the copy")

    def progress_screen(self):
        body, _ = self.page("Step 4 of 4")
        self.heading(body, "Installing Fish³")
        self.para(body, "This takes a few minutes. Leave the USB stick in and the power on until this finishes.")
        bar = self.tk.Frame(body, bg=NAVY, highlightthickness=1, highlightbackground=BRASS, height=int(20 * self.s))
        bar.pack(fill="x", pady=(int(24 * self.s), int(8 * self.s)))
        bar.pack_propagate(False)
        self.fill = self.tk.Frame(bar, bg=BRASS)
        self.fill.place(x=2, y=2, relheight=1, height=-4, relwidth=0.0)
        self.stage_label = self.tk.Label(body, text="Starting…", font=self.font(16), fg=MUTED, bg=NAVY, anchor="w")
        self.stage_label.pack(anchor="w")
        self.keys(None, None)

    def got_progress(self, stage, done, total):
        if not hasattr(self, "stage_label") or not self.stage_label.winfo_exists():
            return
        detail = f"  {done * 100 // total}%" if total else ""
        self.stage_label.configure(text=stage + detail)
        if total:
            self.fill.place_configure(relwidth=max(0.02, min(1.0, done / total)))

    def got_done(self):
        body, foot = self.page("Done")
        self.heading(body, "Fish³ is installed.", 44)
        if getattr(self, "facts", {}).get("secure_boot_blocks"):
            self.para(body, "Remove the USB stick and press Enter. As the computer restarts, open its firmware "
                            "setup (BIOS) and turn Secure Boot off, then save and start.", 20, WARN, (14, 0))
        else:
            self.para(body, "Remove the USB stick, then press Enter to restart.", 22, CREAM, (14, 0))
        rule = self.tk.Frame(body, bg=LINE, height=1)
        rule.pack(fill="x", pady=(int(22 * self.s), int(12 * self.s)))
        self.para(body, "On the first start Marine Aquarium 3 sets itself up and registers, then Fish³ measures "
                        "which graphics mode and resolution run smoothest. The screen restarts a few times "
                        "while it does this. After that it goes straight to the aquarium.", 17)
        self.para(body, "Settings later: Ctrl+Alt+F while the aquarium runs. Fish, crystal and sound: Space.", 17)
        self.button(foot, "Restart ▶", self.reboot, primary=True)
        self.button(foot, "Power off", self.power_off)
        self.keys(self.reboot, None)

    def got_failed(self, stage):
        body, foot = self.page("Stopped")
        self.heading(body, "Installation did not finish")
        self.para(body, f"It stopped while: {stage or 'writing the disk'}.", 20, CREAM)
        self.para(body, "The disk was being written, so it may not start on its own now. Leave the USB stick in, "
                        "restart and choose Install again. If it stops again, try another disk or USB stick.")
        self.button(foot, "Restart", self.reboot, primary=True)
        self.button(foot, "Power off", self.power_off)
        self.keys(self.reboot, None)

    def got_problem(self, title, text, extra):
        body, foot = self.page("Stopped")
        self.heading(body, title)
        self.para(body, "Nothing has been erased.", 20, CREAM)
        self.para(body, text, 19)
        if extra:
            self.para(body, extra, 17, MUTED)
        self.button(foot, "Power off", self.power_off, primary=True)
        self.button(foot, "Restart", self.reboot)
        self.keys(self.power_off, None)

    # The live system runs from the USB stick, which the person may already
    # have removed: systemctl and the shutdown binaries can no longer be read.
    # Before anything is erased a normal shutdown is used; afterwards (and as
    # a fallback) the kernel is asked directly, which needs no files. The
    # target disk is unmounted and verified, and the USB is read-only.
    def _kernel(self, action):
        try:
            os.sync()
            with open("/proc/sysrq-trigger", "w") as trigger:
                trigger.write("s")
                trigger.flush()
                trigger.write("u")
                trigger.flush()
                trigger.write(action)
        except OSError:
            pass

    def _leave(self, verb, action):
        if not getattr(self, "touched_disk", False):
            try:
                if subprocess.run(["systemctl", verb], timeout=20).returncode == 0:
                    self.root.after(20000, lambda: self._kernel(action))
                    return
            except (OSError, subprocess.SubprocessError):
                pass
        self._kernel(action)

    def reboot(self):
        self._leave("reboot", "b")

    def power_off(self):
        self._leave("poweroff", "o")


class PreviewEngine:
    """Canned facts and disks for screenshots (--preview). Never reads or writes disks."""

    def __init__(self):
        from collections import namedtuple
        disk = namedtuple("Disk", "model transport capacity persistent_id")
        self.usable = [disk("SanDisk SDSSDA120G", "sata", 120_034_123_776, "ata-SanDisk_SDSSDA120G_1713"),
                       disk("BIWIN eMMC 32GB", "mmc", 31_268_536_320, "mmc-BIWIN_0x8a1f")]
        self.small = [disk("Kingston eMMC 4GB", "mmc", 3_909_091_328, "mmc-KING_0x22")]

    def prepare(self):
        time.sleep(10 ** 6)   # screens are driven by preview(), not by the check thread

    def disks(self):
        return self.usable, self.small


PREVIEW_FACTS = {"problem": None, "summary": "Clock crystal · 16 random fish · nightly restart",
                 "key": "license.txt found (key is checked by Marine Aquarium 3)", "lines": [],
                 "warnings": ((14, "bubles=false (unknown key, ignored)"),),
                 "secure_boot": True, "secure_boot_blocks": False}


def preview(out):
    """Every installer screen as a PNG (layout CI job)."""
    import tkinter as tk
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    app = App(tk, PreviewEngine())
    app.power_off = app.reboot = lambda: None

    problems = []

    def check(name):
        """Clipped, squeezed or overlapping text, as in the Settings layout test."""
        width, height, boxes = app.root.winfo_width(), app.root.winfo_height(), []

        def walk(widget):
            for child in widget.winfo_children():
                if not child.winfo_ismapped():
                    continue
                if child.winfo_class() in ("Label", "Button", "Entry"):
                    x, y, w, h = child.winfo_rootx(), child.winfo_rooty(), child.winfo_width(), child.winfo_height()
                    text = child.cget("text") if child.winfo_class() != "Entry" else "entry"
                    if w + 1 < child.winfo_reqwidth() or h + 1 < child.winfo_reqheight():
                        problems.append(f"{name}: squeezed {text!r}")
                    if x < 0 or y < 0 or x + w > width or y + h > height:
                        problems.append(f"{name}: off screen {text!r}")
                    boxes.append((text, x, y, w, h))
                walk(child)
        walk(app.root)
        for i, (a, ax, ay, aw, ah) in enumerate(boxes):
            for b, bx, by, bw, bh in boxes[i + 1:]:
                if min(ax + aw, bx + bw) - max(ax, bx) > 2 and min(ay + ah, by + bh) - max(ay, by) > 2:
                    problems.append(f"{name}: overlap {a!r} and {b!r}")

    def shot(name):
        app.root.update()
        time.sleep(0.1)
        app.root.update()
        check(name)
        subprocess.run(["import", "-window", "root", str(out / f"installer-{name}.png")], check=False, timeout=20)
    shot("1-checking")
    app.facts = dict(PREVIEW_FACTS)
    app.welcome()
    shot("2-welcome")
    app.disk_screen()
    shot("3-disk")
    app.confirm_screen()
    shot("4-confirm")
    app.word.set("ERASE")
    shot("5-confirm-typed")
    app.progress_screen()
    app.got_progress("Copying the aquarium system", 37, 100)
    shot("6-progress")
    app.got_done()
    shot("7-done")
    app.got_failed("Copying the aquarium system")
    shot("8-failed")
    app.got_problem("settings.ini needs a fix", "Line 9: crystal=clok is not a crystal (use logo, hidden or "
                    "digital_clock).", "Fix it on the USB stick from any computer, then start the installer again.")
    shot("9-problem")
    app.facts = dict(PREVIEW_FACTS, secure_boot_blocks=True)
    app.welcome()
    shot("10-welcome-32bit-secure-boot")
    app.engine.usable = []
    app.engine.package = type("P", (), {"minimum_capacity": 6_300_000_000})()
    app.disk_screen()
    shot("11-no-disk")
    app.root.destroy()
    for problem in problems:
        print("INSTALLER_LAYOUT_PROBLEM " + problem)
    return 1 if problems else 0


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--preview":
        return preview(sys.argv[2])
    arguments = Path("/proc/cmdline").read_text().split()
    if [a for a in arguments if a.partition("=")[0] == "fishtank.action"] != ["fishtank.action=install"] \
            or os.geteuid() != 0:
        return 64
    try:
        import tkinter as tk
    except ImportError:
        return 70
    subprocess.run(["xset", "s", "off", "-dpms"], check=False)
    rotate_portrait_panel()
    try:
        app = App(tk, Engine())
    except tk.TclError:
        return 70
    STATUS.write_text("FISH3_INSTALLER_GUI_STARTED\n")
    app.root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
