"""Bounded resolution calibration on measured, rendered FPS. Pure logic.

The renderer is chosen first (graphics-policy-v4); this module then picks the
largest advertised display mode that sustains the target frame rate with
that renderer. It never invents a measurement: without a working FPS
counter it reports CALIBRATION_UNAVAILABLE and the caller keeps the
starting mode.

Only the current result for the current hardware/renderer/policy is kept
(fingerprint match). Different hardware, a different renderer, a policy
change or an explicit recalibration request means a fresh assessment.
No per-machine history is stored.
"""
import re
import statistics

MODE = re.compile(r"([1-9][0-9]{2,4})x([1-9][0-9]{2,4})")
TARGET_FPS = 60.0
TARGET_FRACTION = 0.95       # 57 FPS counts as 60 (owner: benefit of the doubt over a lower mode)
FLOOR_FPS = 30.0             # lowest acceptable steady rate
MAX_TRIALS = 4
MIN_MODE_HZ = 50.0           # never calibrate onto a mode that cannot refresh this fast
MIN_SAMPLES = 10             # one-second counter samples per trial
RESULT_KEYS = ("fingerprint", "renderer", "mode", "fps", "status")
OPTIONAL_KEYS = ("engine",)    # present only when a speed comparison chose the renderer

STATUSES = ("TARGET_MET", "FLOOR_MET", "BELOW_FLOOR", "CALIBRATION_UNAVAILABLE",
            "NO_MODES", "MANUAL_RESOLUTION", "SINGLE_MODE")

def parse_mode(name):
    m = MODE.fullmatch(name or "")
    return (int(m.group(1)), int(m.group(2))) if m else None

def pixels(name):
    size = parse_mode(name)
    return size[0] * size[1] if size else 0

def refresh_for(refresh_hz):
    try:
        hz = float(refresh_hz)
    except (TypeError, ValueError):
        return TARGET_FPS
    return hz if 20.0 <= hz <= 500.0 else TARGET_FPS

def target_for(refresh_hz):
    """95% of min(refresh, 60). Trials run without vsync so the measurement is
    the GPU's real rate, but the pass mark stays at ~57 FPS: owner prefers a
    near-60 result at a higher mode over a drop to a lower one."""
    return min(refresh_for(refresh_hz), TARGET_FPS) * TARGET_FRACTION

def ladder(listed, native, start_max):
    """Candidate modes, largest first, no larger than start_max (in either
    orientation). Modes above the native one are allowed: projectors and TVs
    often accept more than their panel and scale down, which looks cleaner if
    the GPU keeps up (owner NUC projector: 720p panel, 1080p input, 2026-12-03).
    The native mode decides the shape; other shapes are kept only if nothing
    matches. Duplicates removed."""
    nat = parse_mode(native)
    cap_w, cap_h = max(start_max), min(start_max)
    seen, out = set(), []
    for name in listed:
        size = parse_mode(name)
        if not size or name in seen:
            continue
        seen.add(name)
        long_side, short_side = max(size), min(size)
        if long_side > cap_w or short_side > cap_h:
            continue
        out.append(name)
    if nat:
        ratio = nat[0] / nat[1]
        same = [m for m in out if abs(parse_mode(m)[0] / parse_mode(m)[1] - ratio) < 0.02]
        out = same or out
    out.sort(key=pixels, reverse=True)
    return out

def summarize(samples):
    """Median of a trial's per-second FPS samples, or None if too few."""
    values = [v for v in samples if isinstance(v, (int, float)) and 0 < v <= 2000]
    if len(values) < MIN_SAMPLES:
        return None
    return statistics.median(values)

class Calibration:
    """Step-wise search. Call next_mode(), measure it, then record()."""

    def __init__(self, listed, native, start_max, refresh_hz=None, max_trials=MAX_TRIALS):
        self.modes = ladder(listed, native, start_max)
        self.target = target_for(refresh_hz)
        self.refresh = refresh_for(refresh_hz)
        self.max_trials = max_trials
        self.results = []          # (mode, median fps or None, applied ok)
        self.index = 0
        # Nothing to choose (e.g. a bar panel whose other advertised modes are
        # a different shape): no trial, keep the monitor's own mode.
        self.done = len(self.modes) <= 1
        self.unavailable = False
        # Set by the session: hardware key, renderer in use, picture reference.
        self.key = None
        self.effective = "wined3d_gl"
        self.reference = None
        self.reference_tried = True
        # Speed comparison state (set by the session in automatic renderer mode).
        self.order, self.compare, self.compared = [], [], False
        self.verdicts = {}
        self.engine_fps, self.engine_samples, self.chosen = {}, {}, None
        self.summarize = summarize

    def met(self, fps):
        return fps >= self.target

    def next_mode(self):
        if self.done or len(self.results) >= self.max_trials or self.index >= len(self.modes):
            self.done = True
            return None
        return self.modes[self.index]

    def record(self, mode, samples, applied=True):
        if mode != self.next_mode():
            raise ValueError("CALIBRATION_ORDER")
        fps = summarize(samples) if applied else None
        self.results.append((mode, fps, applied))
        if not applied:
            self.index += 1          # unsupported mode: skip it
            return
        if fps is None:
            # A working mode with no counter data: the counter is the problem,
            # not the mode. Stop rather than guess.
            self.unavailable = True
            self.done = True
            return
        if self.met(fps):
            self.done = True
            return
        # Predict the next mode from the measured fill-rate deficit rather
        # than stepping one mode at a time; bounded by the ladder.
        wanted = pixels(mode) * fps / self.target
        self.index += 1
        while self.index < len(self.modes) - 1 and pixels(self.modes[self.index]) > wanted:
            self.index += 1

    def outcome(self):
        """(mode, fps, status). Mode None means keep the starting mode."""
        if not self.modes:
            return None, None, "NO_MODES"
        if len(self.modes) == 1:
            return None, None, "SINGLE_MODE"
        if self.unavailable:
            return None, None, "CALIBRATION_UNAVAILABLE"
        measured = [(m, f) for m, f, ok in self.results if ok and f is not None]
        if not measured:
            return None, None, "CALIBRATION_UNAVAILABLE"
        met = [(m, f) for m, f in measured if self.met(f)]
        if met:
            m, f = max(met, key=lambda x: pixels(x[0]))
            return m, f, "TARGET_MET"
        floor = [(m, f) for m, f in measured if f >= FLOOR_FPS]
        if floor:
            m, f = max(floor, key=lambda x: pixels(x[0]))
            return m, f, "FLOOR_MET"
        m, f = max(measured, key=lambda x: x[1])
        return m, f, "BELOW_FLOOR"

def choose_engine(order, fps, verdicts):
    """Fastest eligible median. Keep policy order for exact ties only."""
    eligible = (e for e in order if fps.get(e) is not None and
                (e == "wined3d_gl" or verdicts.get(e) == "MATCH"))
    return max(eligible, key=fps.get, default="wined3d_gl")


def display_key(report, preferred, modes):
    """Use the first connected panel as in xrandr_facts. Never log raw EDID."""
    import hashlib
    output = re.search(r"^(\S+) connected\b[^\n]*((?:\n[ \t]+[^\n]*)*)", report, re.M)
    props = output[2] if output else ""
    match = re.search(r"EDID:[ \t]*((?:\n[ \t]+[0-9a-fA-F]{32}[ \t]*)+)", props)
    edid = "".join(match[1].split()).lower() if match else ""
    native = next((line.split()[0] for line in props.splitlines()
                   if "+" in line and re.match(r"\s+\d+x\d+\s", line)), preferred)
    fallback = (output[1] if output else "unknown", sorted(set(modes)))
    identity = edid if len(edid) >= 256 else fallback
    return hashlib.sha256(repr((identity, native, preferred)).encode()).hexdigest()[:16]


def result_text(fingerprint, renderer, mode, fps, status, engine=None):
    text = ("V4_CALIBRATION_FINGERPRINT=%s\nV4_CALIBRATION_RENDERER=%s\n"
            "V4_CALIBRATION_MODE=%s\nV4_CALIBRATION_FPS=%s\nV4_CALIBRATION_STATUS=%s\n"
            % (fingerprint, renderer, mode or "NONE",
               "%.2f" % fps if fps is not None else "NA", status))
    if engine is not None:
        text += "V4_CALIBRATION_ENGINE=%s\n" % engine
    return text

def parse_result(text):
    found = {}
    pattern = {
        "fingerprint": r"[0-9a-f]{16}", "renderer": r"wined3d_gl|gallium_nine|dxvk2|dxvk1",
        "mode": r"NONE|[1-9][0-9]{2,4}x[1-9][0-9]{2,4}", "fps": r"NA|[0-9]{1,4}\.[0-9]{2}",
        "status": "|".join(STATUSES),
        "engine": r"wined3d_gl|gallium_nine|dxvk2|dxvk1",
    }
    for line in (text or "").splitlines():
        key, sep, value = line.partition("=")
        name = key.removeprefix("V4_CALIBRATION_").lower()
        if sep and key.startswith("V4_CALIBRATION_") and name in pattern and re.fullmatch(pattern[name], value):
            found[name] = value
    return found if set(RESULT_KEYS) <= set(found) <= set(RESULT_KEYS + OPTIONAL_KEYS) else None

def reusable(text, fingerprint, renderer=None):
    """Current result only: same fingerprint (hardware, requested renderer and
    policy) and, when given, the same effective renderer."""
    r = parse_result(text)
    if not r or r["fingerprint"] != fingerprint:
        return None
    return r if renderer is None or r["renderer"] == renderer else None

def xrandr_facts(text):
    """First connected output: (listed modes, preferred mode, current refresh).
    Modes are listed before rotation, as display() applies them."""
    listed, preferred, refresh, inside, chosen = [], None, None, False, False
    for line in (text or "").splitlines():
        if not line[:1].isspace():
            inside = not chosen and bool(re.match(r"\S+ connected\b", line))
            chosen = chosen or inside
            continue
        if not inside:
            continue
        parts = line.split()
        if not parts or not MODE.fullmatch(parts[0]):
            continue
        rates = " ".join(parts[1:])
        values = [float(v) for v in re.findall(r"([0-9]{2,3}(?:\.[0-9]{1,3})?)", rates)]
        # Modes that cannot refresh at 50 Hz or more (e.g. TV 4K@30) would judder.
        if values and max(values) < MIN_MODE_HZ:
            continue
        listed.append(parts[0])
        if "+" in rates and preferred is None:
            preferred = parts[0]
        current = re.search(r"([0-9]{2,3}(?:\.[0-9]{1,3})?)\*", rates)
        if current:
            refresh = current.group(1)
    return listed, preferred or (listed[0] if listed else None), refresh

def key(fingerprint, requested):
    import hashlib
    return hashlib.sha256((fingerprint + ":" + requested).encode()).hexdigest()[:16]
