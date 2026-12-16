"""Opt-in read-only appliance diagnostics. No raw Wine text or registry export."""
import csv
from collections import deque
import io
import importlib.util
import os
from pathlib import Path
import re
import select
import statistics
import subprocess
import threading
import time

FPS = re.compile(rb"\btrace:fps:[^\r\n]{0,160}?@\s*approx\s+(\d{1,4}(?:\.\d{1,3})?)\s*fps\b")
NUM = re.compile(r"\d{1,12}(?:\.\d{1,3})?")
TOKEN = re.compile(r"[A-Za-z0-9_.-]{1,32}")
MODE = re.compile(r"\d{3,5}x\d{3,5}")
HEADER = ("window","elapsed_s","mode","refresh_hz","fps","fps_samples","cpu_pct_by_core",
          "cpu_khz_by_policy","cpu_governor_by_policy","cpu_min_khz_by_policy",
          "cpu_max_khz_by_policy","cpu_driver_by_policy","app_thread_pct_max",
          "gpu_busy_pct","gpu_core_khz","gpu_memory_khz","gpu_profile",
          "thermal_millic_by_zone","mem_available_kib","swap_free_kib","app_rss_kib")
MAX_ROWS = 900
MAX_BYTES = 524288

def read(path):
    try:
        with open(path, "r", encoding="ascii") as f:
            return f.read(4096).strip()
    except (OSError, UnicodeError):
        return ""

def num(value):
    return value if NUM.fullmatch(value) else "NA"

def token(value):
    return value if TOKEN.fullmatch(value) else "NA"

def values(items):
    return ";".join(items) or "NA"

def cpu_stat(proc):
    out = {}
    for line in read(proc / "stat").splitlines():
        parts = line.split()
        if parts and re.fullmatch(r"cpu\d{1,3}", parts[0]) and len(parts) >= 9:
            try:
                a = list(map(int, parts[1:9]))
                out[parts[0]] = (sum(a), a[3]+a[4])
            except ValueError:
                pass
    return out

def cpu_delta(old, new):
    out = []
    for key, (total, idle) in sorted(new.items(), key=lambda kv:int(kv[0][3:]))[:64]:
        before = old.get(key)
        if not before or total <= before[0] or not 0 <= idle-before[1] <= total-before[0]:
            out.append("NA")
        else:
            out.append("%.1f" % (100*(1-(idle-before[1])/(total-before[0]))))
    return values(out)

def task_ticks(proc, pid):
    out = {}
    try:
        tasks = list((proc / str(pid) / "task").iterdir())[:256]
    except OSError:
        return out
    for task in tasks:
        tail = read(task / "stat").rpartition(") ")[2].split()
        try:
            out[task.name] = (int(tail[11])+int(tail[12]), int(tail[19]))
        except (IndexError, ValueError):
            pass
    return out

def task_delta(old, new, seconds):
    vals = [(v[0]-old[k][0])*100/os.sysconf("SC_CLK_TCK")/seconds
            for k,v in new.items() if k in old and v[1]==old[k][1] and v[0]>=old[k][0]]
    return "%.1f" % max(vals) if vals and seconds>0 else "NA"

def display(text):
    # XRandR current output mode/refresh, not an assertion of D3D backbuffer size.
    current = re.search(r"current (\d{1,5}) x (\d{1,5})", text)
    size = "x".join(current.groups()) if current else "NA"
    if not MODE.fullmatch(size): size="NA"
    modes = []
    hz = "NA"
    inside = False
    chosen = False
    for line in text.splitlines():
        if not line[:1].isspace():
            inside = not chosen and bool(re.match(r"\S+ connected\b",line))
            chosen = chosen or inside
        elif inside:
            parts=line.split()
            if parts and MODE.fullmatch(parts[0]):
                modes.append(parts[0])
                for rate in parts[1:]:
                    if "*" in rate:
                        hz=num(rate.rstrip("*+"))
    return size,hz,",".join(dict.fromkeys(modes[:32])) or "NA"

def xquery():
    try:
        return display(subprocess.run(["xrandr","--query"],capture_output=True,text=True,
                           timeout=2,check=False).stdout)
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return "NA","NA","NA"

def gpu_sample(sysroot):
    cards = sorted((sysroot / "class/drm").glob("card[0-9]*"))
    # Prefer a device with a render node over a firmware framebuffer, and
    # avoid attributing metrics to an arbitrary GPU on multi-GPU machines.
    render_devices = {
        (node / "device").resolve() for node in (sysroot / "class/drm").glob("renderD*")
        if (node / "device/driver").exists()
    }
    if len(render_devices) != 1:
        return "NA", "NA", "NA", "NA"
    device, = render_devices
    driver = (device / "driver").resolve().name
    busy = num(read(device / "gpu_busy_percent"))
    if busy != "NA" and float(busy) > 100:
        busy = "NA"
    clocks = {}
    for name, field in (("pp_dpm_sclk", "sclk"), ("pp_dpm_mclk", "mclk")):
        match = re.search(r"^\s*\d+:\s*(\d{1,5})\s*mhz\s*\*", read(device / name), re.M | re.I)
        if match:
            clocks[field] = str(int(match.group(1)) * 1000)
    for hwmon in sorted((device / "hwmon").glob("hwmon*"))[:8]:
        for label in sorted(hwmon.glob("freq[0-9]*_label"))[:8]:
            name = read(label).lower()
            if name in ("sclk", "mclk") and name not in clocks:
                hz = read(label.with_name(label.name.replace("_label", "_input")))
                if re.fullmatch(r"[1-9]\d{0,11}", hz):
                    clocks[name] = str(int(hz) // 1000)
    if driver == "i915" and "sclk" not in clocks:
        card = next((c for c in cards if c.name[4:].isdigit() and (c / "device").resolve() == device), None)
        if card is not None:
            mhz = read(card / "gt_cur_freq_mhz")
            if re.fullmatch(r"[1-9]\d{0,4}", mhz):
                clocks["sclk"] = str(int(mhz) * 1000)
    profile = token(read(device / "power_dpm_force_performance_level") or read(device / "power_profile"))
    return busy, clocks.get("sclk", "NA"), clocks.get("mclk", "NA"), profile

def sample(sysroot, proc, pid):
    policies = sorted((sysroot/"devices/system/cpu/cpufreq").glob("policy[0-9]*"),
                      key=lambda p:int(p.name[6:]) if p.name[6:].isdigit() else 9999)[:64]
    fields = []
    for name, parse in (("scaling_cur_freq",num),("scaling_governor",token),
                        ("scaling_min_freq",num),("scaling_max_freq",num),("scaling_driver",token)):
        fields.append(values([parse(read(p/name)) for p in policies]))
    busy, core, memory, profile = gpu_sample(sysroot)
    therm=values([num(read(z/"temp")) for z in sorted((sysroot/"class/thermal").glob("thermal_zone[0-9]*"))[:16]])
    if therm == "NA":
        therm=values([num(read(z)) for z in sorted((sysroot/"class/hwmon").glob("hwmon*/temp[0-9]*_input"))[:16]])
    mem=dict(re.findall(r"^(MemAvailable|SwapFree):\s+(\d+)\s+kB",read(proc/"meminfo"),re.M))
    rss=re.search(r"^VmRSS:\s+(\d+)\s+kB",read(proc/str(pid)/"status"),re.M)
    return fields+[busy,core,memory,profile,therm,num(mem.get("MemAvailable","")),
                   num(mem.get("SwapFree","")),num(rss.group(1)) if rss else "NA"]

def atomic(state,name,data):
    tmp=state/(name+".tmp")
    tmp.write_text(data,encoding="ascii")
    os.replace(tmp,state/name)

def parse_fps(line):
    m=FPS.search(line)
    if not m: return None
    value=float(m.group(1))
    return value if 0 <= value <= 2000 else None

def csv_text(rows):
    f=io.StringIO()
    w=csv.writer(f,lineterminator="\n")
    w.writerow(HEADER)
    w.writerows(rows)
    return f.getvalue()

def validate_csv(data):
    if len(data)>MAX_BYTES: return False
    try:
        rows=list(csv.reader(io.StringIO(data),strict=True))
    except csv.Error: return False
    if not rows or tuple(rows[0])!=HEADER or not 1<=len(rows)-1<=MAX_ROWS: return False
    for row in rows[1:]:
        if len(row)!=len(HEADER): return False
        for i,field in enumerate(row):
            if field=="NA": continue
            if i==2:
                if not MODE.fullmatch(field): return False
            elif i in (8,11,16):
                if not all(TOKEN.fullmatch(x) for x in field.split(";")): return False
            elif not all(x=="NA" or NUM.fullmatch(x) for x in field.split(";")): return False
    return True

def export_csv(state):
    # Called by the FAT exporter AS aquarium. Fixed grammar; no arbitrary file copy.
    path=state/"performance.csv"
    if path.is_symlink() or not path.is_file(): return
    try:
        with path.open(encoding="ascii") as f: data=f.read(MAX_BYTES+1)
        if validate_csv(data): print(data,end="")
    except (OSError,UnicodeError): pass

def png_pixels(data):
    """Minimal 8-bit RGB/RGBA non-interlaced PNG decoder (scrot thumbnails)."""
    import struct, zlib
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("PNG_SIGNATURE")
    pos, idat, head = 8, [], None
    while pos + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if kind == b"IHDR":
            head = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat.append(body)
        elif kind == b"IEND":
            break
    if head is None:
        raise ValueError("PNG_HEADER")
    w, h, depth, ctype, _, _, interlace = head
    if depth != 8 or ctype not in (2, 6) or interlace or not (0 < w <= 1024 and 0 < h <= 1024):
        raise ValueError("PNG_FORMAT")
    bpp = 3 if ctype == 2 else 4
    raw = zlib.decompress(b"".join(idat), bufsize=(w * bpp + 1) * h)
    stride, prev, rows = w * bpp, bytearray(w * bpp), []
    for y in range(h):
        f, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride):
            a = line[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            if f == 1: line[i] = (line[i] + a) & 255
            elif f == 2: line[i] = (line[i] + b) & 255
            elif f == 3: line[i] = (line[i] + ((a + b) >> 1)) & 255
            elif f == 4:
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
            elif f != 0:
                raise ValueError("PNG_FILTER")
        rows.append([tuple(line[x * bpp:x * bpp + 3]) for x in range(w)])
        prev = line
    return rows

def frame_detail(frame):
    """Mean absolute difference between horizontal neighbours (0..255):
    textured scenes score well above flat-shaded ones."""
    total = count = 0
    for row in frame:
        for a, b in zip(row, row[1:]):
            total += max(abs(a[0] - b[0]), abs(a[1] - b[1]), abs(a[2] - b[2]))
            count += 1
    return total / count if count else 0.0

def frame_stats(first, second):
    """(lit %, distinct coarse colours, changed %) between two frames."""
    a = [p for row in first for p in row]
    b = [p for row in second for p in row]
    if not a or len(a) != len(b):
        raise ValueError("FRAME_SIZE")
    lit = sum(1 for p in b if max(p) > 24) * 100.0 / len(b)
    colors = len({(p[0] >> 4, p[1] >> 4, p[2] >> 4) for p in b})
    changed = sum(1 for p, q in zip(a, b) if max(abs(p[i] - q[i]) for i in range(3)) > 24) * 100.0 / len(b)
    return lit, colors, changed

def frame_check(directory, env, run=subprocess.run, sleep=time.sleep):
    """Record-only evidence: V4_FRAME_CHECK=lit:colors:changed:detail or UNAVAILABLE."""
    stats = frame_measure(directory, env, run=run, sleep=sleep)
    if stats is None:
        return "V4_FRAME_CHECK=UNAVAILABLE"
    return "V4_FRAME_CHECK=%.1f:%d:%.1f:%.1f" % stats

PICTURES = ("baseline-wined3d", "gallium_nine", "dxvk1", "dxvk2")
MAX_PICTURE = 524288


def retain_picture(state, name, rows):
    """Re-encode the measured RGB thumbnail only, stripping metadata."""
    import struct, tempfile, zlib
    if name not in PICTURES:
        return
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    header = struct.pack(">IIBBBBB", len(rows[0]), len(rows), 8, 2, 0, 0, 0)
    raw = b"".join(b"\0" + bytes(v for pixel in row for v in pixel) for row in rows)
    data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) +
            chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    if len(data) <= MAX_PICTURE:
        with tempfile.NamedTemporaryFile(dir=state, delete=False) as f:
            f.write(data)
        os.replace(f.name, state / ("fish3-" + name + ".png"))


def picture_bytes(state, name):
    import stat
    if name not in PICTURES:
        return b""
    path = state / ("fish3-" + name + ".png")
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
            info = os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_PICTURE:
                return b""
            data = f.read(MAX_PICTURE + 1)
        if len(data) == info.st_size and data.startswith(b"\x89PNG\r\n\x1a\n") and data.endswith(b"IEND\xaeB`\x82"):
            return data
    except OSError:
        pass
    return b""


def frame_measure(directory, env, run=subprocess.run, sleep=time.sleep, picture=None):
    """(lit %, colours, changed %, detail) from two scrot 10% thumbnails one
    second apart in a private directory, or None if capture fails."""
    frames = []
    for n in range(2):
        target = Path(directory) / ("frame%d.png" % n)
        thumb = Path(directory) / ("frame%d-thumb.png" % n)
        try:
            run(["scrot", "-o", "-t", "10", str(target)], env=env, timeout=10, check=False,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            frames.append(png_pixels(thumb.read_bytes()[:4194304]))
        except Exception:  # evidence only; never disturb the aquarium
            return None
        finally:
            target.unlink(missing_ok=True)
            thumb.unlink(missing_ok=True)
        if n == 0:
            sleep(1)
    try:
        lit, colors, changed = frame_stats(*frames)
    except ValueError:
        return None
    if picture:
        try:
            retain_picture(*picture, frames[0])
        except OSError:
            pass  # A full state partition must not change renderer eligibility.
    return lit, colors, changed, (frame_detail(frames[0]) + frame_detail(frames[1])) / 2

def picture_verdict(reference, trial):
    """Compare a trial's frame statistics with the WineD3D reference.
    MISMATCH when both colour variety and detail fall below half of the
    reference (missing textures flatten both); UNKNOWN without data."""
    if not reference or not trial or reference[1] <= 0 or reference[3] <= 0:
        return "UNKNOWN", None, None
    colors = trial[1] / reference[1]
    detail = trial[3] / reference[3]
    verdict = "MISMATCH" if colors < 0.5 and detail < 0.5 else "MATCH"
    return verdict, colors, detail

class Monitor:
    def __init__(self,state,options):
        self.state=state
        opts=options or {}
        self.enabled=opts.get("performance_logging",False)
        self.requested_renderer=opts.get("renderer","auto")
        self.selection=None
        # Resolution calibration trial: count frames even without logging.
        self.calibrating=False
        self.trace_fps=self.enabled
        self.warmup=opts.get("performance_warmup_seconds",60)
        self.duration=opts.get("performance_sample_seconds",300)
        self.repeat=opts.get("performance_repeat",True)
        self.stop_event=threading.Event()
        self.fps=deque(maxlen=256)
        self.reader=self.worker=None
        self.app=None

    def start_app(self,scr,env,*,startup_check=None,stop_app=None,previous_fallback=None):
        child_env=dict(env)
        self.trace_fps=self.enabled or self.calibrating
        # Automatic selection runs a probe only on proven hardware. WineD3D
        # retains the original command and environment.
        if self.requested_renderer != "wined3d_gl" and startup_check is not None:
            spec=importlib.util.spec_from_file_location("fishtank_graphics_v4",Path(__file__).with_name("graphics-v4.py"))
            mod=importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            self.selection=mod.Selection(scr,env,self.requested_renderer)
            if previous_fallback:
                self.selection.fall_back(previous_fallback)
            else:
                self.selection.prepare()
            # Rendered-frame counter for Nine/DXVK only when measuring; WineD3D
            # keeps its existing Wine present trace.
            native = self.selection.enable_native_fps() if (self.enabled or self.calibrating) else None
            if self.calibrating:
                self.selection.uncap()
            scr,child_env=self.selection.scr,self.selection.env
            if self.selection.effective != "wined3d_gl":
                trial = subprocess.Popen(["wine", str(scr), "/R"], env=child_env,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, start_new_session=True)
                ready = False
                try:
                    ready = startup_check(trial, scr, env)
                finally:
                    if not ready:
                        stop_app(trial)
                if ready:
                    self.app = trial
                    self.trace_fps = False
                    self.selection.report(self.state)
                    if native is not None:
                        self.reader = threading.Thread(target=self.poll_native, args=(native,), daemon=True)
                        self.reader.start()
                    return trial
                self.selection.fall_back("APP_START_FAILED")
                scr,child_env=self.selection.scr,self.selection.env
            if self.selection.reason != "DEFAULT":
                self.selection.report(self.state)
        if self.trace_fps: child_env["WINEDEBUG"]="-all,+fps"
        # Calibration trial on WineD3D: measure without vsync (Mesa GL).
        if self.calibrating: child_env["vblank_mode"]="0"
        app=subprocess.Popen(["wine",str(scr),"/R"],env=child_env,
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE if self.trace_fps else subprocess.DEVNULL,start_new_session=True)
        self.app=app
        if self.trace_fps:
            self.reader=threading.Thread(target=self.drain,daemon=True)
            self.reader.start()
        return app

    def drain(self):
        # Drain bounded chunks throughout startup and rendering; keep only numeric
        # FPS samples, never Wine text. A long/malformed line cannot grow memory.
        pending=b""
        fd=self.app.stderr.fileno()
        try:
            while not self.stop_event.is_set():
                if not select.select([fd],[],[],0.25)[0]: continue
                chunk=os.read(fd,4096)
                if not chunk: break
                parts=(pending+chunk).split(b"\n")
                pending=parts.pop()[-512:]
                for line in parts:
                    value=parse_fps(line)
                    if value is not None: self.fps.append((time.monotonic(),value))
        except (OSError,ValueError): pass

    def poll_native(self, native):
        # Numbers only; the counter file is private to this launch.
        try:
            while not self.stop_event.wait(1):
                now = time.monotonic()
                for value in native.poll():
                    self.fps.append((now, value))
        except (OSError, ValueError):
            pass

    def begin(self):
        if not self.enabled or self.app.poll() is not None: return
        self.worker=threading.Thread(target=self.collect_safe,daemon=True)
        self.worker.start()

    def close(self):
        self.stop_event.set()
        for t in (self.reader,self.worker):
            if t is not None: t.join(timeout=4)
        if self.trace_fps and self.app and self.app.stderr: self.app.stderr.close()
        if self.selection is not None: self.selection.close()

    def collect_safe(self):
        try: self.collect()
        except Exception:
            try: atomic(self.state,"v4-performance.txt","V4_PERF_STATUS=ERROR\n")
            except OSError: pass

    def collect(self):
        proc=Path("/proc")
        sysroot=Path("/sys")
        pid=self.app.pid
        if self.stop_event.wait(self.warmup): return
        history=deque(maxlen=MAX_ROWS)
        seq=0
        while not self.stop_event.is_set() and self.app.poll() is None:
            seq+=1
            start=time.monotonic()
            previous=start
            old=cpu_stat(proc)
            tasks=task_ticks(proc,pid)
            size,hz,modes=xquery()
            rows=[]
            fps_all=[]
            while not self.stop_event.wait(1) and self.app.poll() is None:
                now=time.monotonic()
                next_size,next_hz,next_modes=xquery()
                if (next_size,next_hz)!=(size,hz): break
                new=cpu_stat(proc)
                new_tasks=task_ticks(proc,pid)
                # Snapshot deque with copy (one operation under CPython GIL).
                fs=[v for stamp,v in self.fps.copy() if previous<stamp<=now]
                fps_all.extend(fs)
                hw=sample(sysroot,proc,pid)
                row=[str(seq),str(round(now-start,1)),size,hz,
                     "%.2f"%statistics.mean(fs) if fs else "NA",str(len(fs)),
                     cpu_delta(old,new),*hw[:5],task_delta(tasks,new_tasks,now-previous),*hw[5:]]
                rows.append(row)
                old,tasks,previous=new,new_tasks,now
                if now-start>=self.duration: break
            if not rows:
                if self.stop_event.is_set() or self.app.poll() is not None: return
                continue
            complete=previous-start>=self.duration
            if complete:
                history.extend(rows)
                data=csv_text(history)
                while len(data)>MAX_BYTES and history:
                    history.popleft()
                    data=csv_text(history)
                if not validate_csv(data): raise ValueError("invalid telemetry")
                atomic(self.state,"performance.csv",data)
                fields=["V4_PERF_STATUS=COMPLETE","V4_PERF_WINDOW="+str(seq),
                        "V4_PERF_SAMPLES="+str(len(rows)),"V4_PERF_MODE="+size,
                        "V4_PERF_REFRESH="+hz,"V4_PERF_MODES="+modes,
                        "V4_PERF_FPS_COUNT="+str(len(fps_all))]
                for name,fn in (("MIN",min),("MEDIAN",statistics.median),("MEAN",statistics.mean),("MAX",max)):
                    fields.append("V4_PERF_FPS_"+name+"="+("%.2f"%fn(fps_all) if fps_all else "NA"))
                atomic(self.state,"v4-performance.txt","\n".join(fields)+"\n")
                # Existing bounded same-USB immediate-export path.
                atomic(self.state,"export-request.txt","REQUEST %d\n"%(100000+seq))
                if not self.repeat: return
            else:
                # Mixed modes never enter a completed benchmark. New mode settles again.
                if self.stop_event.wait(self.warmup): return

if __name__=="__main__":
    import sys
    if len(sys.argv) == 3 and sys.argv[1] == "--picture":
        sys.stdout.buffer.write(picture_bytes(Path.home()/".local/share/fishtank-squared", sys.argv[2]))
    elif sys.argv[1:]==["--export"]:
        export_csv(Path.home()/".local/share/fishtank-squared")
