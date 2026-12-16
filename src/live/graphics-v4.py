"""Per-launch renderer selection; never replace a Wine system DLL or edit registry.
Experimental engines must pass the local hardware D3D9 probe before MA3 starts.
The copied application retains its basename for native registration helpers.
No credential or registry contents are copied; only the installed executable.
"""
from pathlib import Path
import importlib.util
import os
import re
import select
import shutil
import subprocess
import tempfile
import time

LIB = Path(__file__).resolve().parent
PAYLOAD = LIB / "graphics"
RENDERERS = ("auto", "wined3d_gl", "gallium_nine", "dxvk", "dxvk2", "dxvk1")
FILES = {"gallium_nine":"nine/d3d9-nine.dll.so","dxvk2":"dxvk/d3d9.dll","dxvk1":"dxvk-1.10.3/d3d9.dll"}
ADAPTER = Path("/usr/lib/i386-linux-gnu/d3d/d3dadapter9.so.1")
PASS = b"D3D9_PROBE_CLEAR_READBACK_PRESENT_PASS"

def hardware(sysroot=Path("/sys"), devroot=Path("/dev/dri")):
    """Known active DRM render devices, not X display spoofed vendor IDs."""
    out=set()
    for node in sorted((sysroot/"class/drm").glob("renderD*")):
        try:
            if not (devroot/node.name).exists(): continue
            dev=node/"device"
            out.add(((dev/"vendor").read_text().strip().lower(),(dev/"driver").resolve(strict=True).name))
        except OSError: pass
    return out

def pci_ids(sysroot=Path("/sys")):
    """vendor:device of each render node's GPU (hardware IDs only)."""
    out = set()
    for node in sorted((sysroot / "class/drm").glob("renderD*"))[:8]:
        try:
            dev = node / "device"
            vendor = (dev / "vendor").read_text().strip().lower().removeprefix("0x")
            device = (dev / "device").read_text().strip().lower().removeprefix("0x")
        except OSError:
            continue
        if re.fullmatch(r"[0-9a-f]{4}", vendor) and re.fullmatch(r"[0-9a-f]{4}", device):
            out.add(vendor + ":" + device)
    return sorted(out)

def gl_info():
    try:
        s=subprocess.run(["glxinfo","-B"],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                         timeout=5,check=False,text=True).stdout
        return s if isinstance(s, str) else ""
    except (OSError,subprocess.SubprocessError,UnicodeError):
        return ""

def check_gl(info=None):
    if info is None:
        info = gl_info()
    return "Accelerated: yes" in info and not re.search(r"llvmpipe|softpipe|swrast", info, re.I)

VK_OVERLAY_MANIFEST = Path("/usr/share/vulkan/explicit_layer.d/VkLayer_MESA_overlay.json")
FPS_FILES = {"MESA_VK_OVERLAY": "vk-overlay.txt", "GALLIUM_HUD_DUMP": "fps"}
FPS_NUMBER = re.compile(r"[0-9]{1,4}(?:\.[0-9]{1,6})?")

def native_fps_env(child, kind, directory):
    """Add a rendered-frame counter for a non-WineD3D engine; return its name.

    DXVK: Mesa's Vulkan overlay layer, display disabled, writing per-second
    FPS to a private file. Nine: Gallium HUD dump of the fps graph, HUD hidden.
    Only numbers are ever read back. Returns None when no counter exists, in
    which case calibration must not run (no invented measurements).
    """
    directory = Path(directory)
    if "," in str(directory) or "=" in str(directory):
        return None
    if kind == "dxvk":
        if not VK_OVERLAY_MANIFEST.is_file():
            return None
        # DXVK's own log records the real swap-chain size; only numbers are read.
        child["DXVK_LOG_LEVEL"] = "info"
        # DXVK runs inside Wine: a bare /tmp path is resolved against C:, so give
        # the Unix directory through Wine's Z: drive (T430 run 2026-12-03 found
        # no log at the Unix path).
        child["DXVK_LOG_PATH"] = "Z:" + str(directory).replace("/", "\\")
        child["VK_INSTANCE_LAYERS"] = "VK_LAYER_MESA_overlay"
        child["VK_LAYER_MESA_OVERLAY_CONFIG"] = ("no_display=1,fps_sampling_period=1000,output_file="
                                                 + str(directory / FPS_FILES["MESA_VK_OVERLAY"]))
        return "MESA_VK_OVERLAY"
    if kind == "nine":
        child["GALLIUM_HUD"] = "fps"
        child["GALLIUM_HUD_PERIOD"] = "1"
        child["GALLIUM_HUD_VISIBLE"] = "false"
        child["GALLIUM_HUD_DUMP_DIR"] = str(directory)
        return "GALLIUM_HUD_DUMP"
    return None

RENDER_SIZE = re.compile(rb"(?:Buffer|Image) size:\s*([1-9][0-9]{2,4})x([1-9][0-9]{2,4})")

def render_size(directory):
    """Last swap-chain size DXVK logged in this launch's private directory."""
    found = None
    try:
        logs = sorted(Path(directory).glob("*_d3d9.log"))[:4]
    except OSError:
        return None
    for log in logs:
        try:
            fd = os.open(log, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
            try:
                data = os.read(fd, 262144)
            finally:
                os.close(fd)
        except OSError:
            continue
        for match in RENDER_SIZE.finditer(data):
            found = "%dx%d" % (int(match.group(1)), int(match.group(2)))
    return found

def uncapped_env(child, kind, directory):
    """Calibration trials only: present without vsync so the measured FPS shows
    the GPU's real headroom. Mesa GL (WineD3D) and Gallium Nine honour
    vblank_mode=0; DXVK takes d3d9.presentInterval from a private config file
    (Windows path through Z:, as DXVK runs inside Wine). MA3's own vsync
    preference is never touched; normal launches keep it."""
    child["vblank_mode"] = "0"
    if kind == "dxvk":
        conf = Path(directory) / "dxvk.conf"
        try:
            conf.write_text("d3d9.presentInterval = 0\n", encoding="ascii")
        except OSError:
            return False
        child["DXVK_CONFIG_FILE"] = "Z:" + str(conf).replace("/", "\\")
    return True

class NativeFps:
    """Incremental, bounded reader of a native FPS counter file."""
    MAX_TOTAL = 4 * 1024 * 1024
    MAX_READ = 65536

    def __init__(self, directory, source):
        self.path = Path(directory) / FPS_FILES[source]
        self.source = source
        self.offset = 0
        self.pending = b""
        self.column = None if source == "MESA_VK_OVERLAY" else 0

    def poll(self):
        if self.offset >= self.MAX_TOTAL:
            return []
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        except OSError:
            return []
        try:
            os.lseek(fd, self.offset, os.SEEK_SET)
            chunk = os.read(fd, self.MAX_READ)
        except OSError:
            return []
        finally:
            os.close(fd)
        self.offset += len(chunk)
        lines = (self.pending + chunk).split(b"\n")
        self.pending = lines.pop()[-256:]
        out = []
        for raw in lines:
            try:
                fields = [f.strip() for f in raw.decode("ascii").split(",")]
            except UnicodeError:
                continue
            if self.column is None:
                # Overlay header names its columns; fps is normally first.
                if fields and not FPS_NUMBER.fullmatch(fields[0]):
                    self.column = fields.index("fps") if "fps" in fields else 0
                    continue
                self.column = 0
            if len(fields) <= self.column or not FPS_NUMBER.fullmatch(fields[self.column]):
                continue
            value = float(fields[self.column])
            if 0 < value <= 2000:
                out.append(value)
        return out

def probe(app, env, expected):
    """Fixed synthetic EXE; no MA3 process or registration transport involved."""
    try:
        # The fixed probe renders one clear/readback/present and exits. Collect
        # only in memory; never emit trace strings or persist them.
        trial=dict(env,WINEDEBUG="-all,+loaddll")
        deadline = time.monotonic() + 35
        data = bytearray()
        with subprocess.Popen(["wine", str(app)], env=trial, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as child:
            try:
                while len(data) < 262144:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not select.select([child.stdout], [], [], remaining)[0]:
                        return "TIMEOUT"
                    chunk = os.read(child.stdout.fileno(), min(4096, 262144 - len(data)))
                    if not chunk:
                        break
                    data.extend(chunk)
                else:
                    return "OUTPUT_LIMIT"
                rc = child.wait(timeout=max(0.01, deadline - time.monotonic()))
            finally:
                if child.poll() is None:
                    child.kill()
        return probe_result(data, rc, expected)
    except subprocess.TimeoutExpired:
        return "TIMEOUT"
    except (OSError, subprocess.SubprocessError):
        return "EXEC_ERROR"

TEXTURE_PASS = b"D3D9_PROBE_TEXTURE_PASS"
TEXTURE_FAIL = re.compile(rb"^D3D9_PROBE_TEXTURE_FAILED=([A-Z0-9_]{1,24})\r?$", re.M)

def probe_result(data, rc, expected):
    """PASS only when the device works, the intended DLL loaded and every
    texture case rendered correctly. TEXTURE_<case> when only textures failed."""
    stage = re.search(rb"^D3D9_PROBE_FAILED=(WINDOW|D3D9|ADAPTER|MODE|DEVICE|CLEAR|TARGET|READBACK|PRESENT)\r?$", data, re.M)
    lines = data.splitlines()
    lines = [l.rstrip(b"\r") for l in lines]
    if rc or PASS not in lines:
        return stage.group(1).decode("ascii") if stage else "NO_RESULT"
    if expected in ("dxvk", "dxvk1", "dxvk2"):
        loaded = re.search(rb"Loaded .*d3d9\.dll.*: native", data, re.I)
    else:
        loaded = re.search(rb"load_so_dll Loaded .*d3d9\.dll.*: builtin", data, re.I)
    if not loaded:
        return "DLL_IDENTITY"
    if TEXTURE_PASS in lines:
        return "PASS"
    failed = TEXTURE_FAIL.search(data)
    return "TEXTURE_" + failed.group(1).decode("ascii") if failed else "TEXTURE_NO_RESULT"

def load_policy():
    spec = importlib.util.spec_from_file_location("fishtank_graphics_policy_v4", LIB / "graphics-policy-v4.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

class Selection:
    def __init__(self,scr,env,requested="auto",payload=PAYLOAD):
        self.original=Path(scr)
        self.scr=self.original
        self.baseline_env=dict(env)
        self.env=self.baseline_env
        self.requested=requested if requested in RENDERERS else "auto"
        self.effective="wined3d_gl"
        self.reason="DEFAULT"
        self.probe_stage=None
        self.temp=None
        self.payload=Path(payload)
        self.plan=None
        self.facts=None
        self.trials=[]
        self.fps_source="WINE_PRESENT"

    def enable_native_fps(self):
        """Attach a native counter to the staged engine; return a reader or None."""
        if self.effective == "wined3d_gl" or self.temp is None or self.plan is None:
            return None
        kind = load_policy().load()["engines"][self.effective]["kind"]
        directory = Path(self.temp.name) / "fps"
        try:
            directory.mkdir(mode=0o700, exist_ok=True)
        except OSError:
            self.fps_source = "UNAVAILABLE"; return None
        env = dict(self.env)
        source = native_fps_env(env, kind, directory)
        if source is None:
            self.fps_source = "UNAVAILABLE"; return None
        self.env = env
        self.fps_source = source
        self.fps_dir = directory
        return NativeFps(directory, source)

    def uncap(self):
        """Disable vsync for this (trial) launch of the staged engine."""
        if self.effective == "wined3d_gl" or self.temp is None:
            return False
        kind = load_policy().load()["engines"][self.effective]["kind"]
        directory = Path(self.temp.name) / "fps"
        try:
            directory.mkdir(mode=0o700, exist_ok=True)
        except OSError:
            return False
        env = dict(self.env)
        if not uncapped_env(env, kind, directory):
            return False
        self.env = env
        return True

    def render_size(self):
        directory = getattr(self, "fps_dir", None)
        return render_size(directory) if directory is not None else None

    def candidate_env(self, engine, kind, info):
        """Child environment for one engine, or a status string if ineligible."""
        child=dict(self.baseline_env)
        if kind == "dxvk":
            icd = self.plan.get("vulkan_icd") if self.plan else None
            if not icd:
                return "NO_VULKAN_DRIVER"
            icd = Path(icd)
            if not icd.is_file():
                return "ICD_MISSING"
            # Exactly one hardware ICD: no lavapipe or alternate driver fallback.
            child["VK_DRIVER_FILES"]=str(icd)
            child.pop("VK_ICD_FILENAMES",None)
            child.pop("VK_ADD_DRIVER_FILES",None)
            child["DXVK_LOG_LEVEL"]="none"
            child["DXVK_HUD"]=""
            child["WINEDLLOVERRIDES"]="mscoree,mshtml=;d3d9=n"
            # HASVK (Ivy Bridge..Broadwell, Cherry Trail) reports Vulkan 1.2,
            # which DXVK 2.x refuses. Its driconf option claims 1.3 on request;
            # whether DXVK 2.6.2 then renders correctly is exactly what the
            # texture probe decides (owner: Rock Pi X, measure for sure).
            if engine == "dxvk2" and icd.name == "intel_hasvk_icd.json":
                child["hasvk_report_vk_1_3_version"] = "true"
        else:
            if not check_gl(info):
                return "NEEDS_HARDWARE_GL"
            if not ADAPTER.is_file():
                return "ADAPTER_MISSING"
            child["D3D_MODULE_PATH"]=str(ADAPTER)
            child["WINEDLLOVERRIDES"]="mscoree,mshtml=;d3d9=b"
        return child

    def trial(self, engine, kind, child, accept_texture_defect):
        dll=self.payload/FILES[engine]
        exe=self.payload/"graphics-probe.exe"
        if not dll.is_file() or not exe.is_file():
            return "PAYLOAD_MISSING"
        try:
            self.temp=tempfile.TemporaryDirectory(prefix="fishtank-render-")
            directory=Path(self.temp.name)
            (directory/"d3d9.dll").symlink_to(dll)
            test=directory/"graphics-probe.exe"
            shutil.copyfile(exe,test)
            result = probe(test, child, engine)
            self.probe_stage = result
            texture_only = result.startswith("TEXTURE_")
            if result != "PASS" and not (texture_only and accept_texture_defect):
                self.close()
                return result
            test.unlink()
            # Copy the pinned installed program, not its prefix or settings.
            # Keep helpers on the baseline environment and share the same prefix.
            target=directory/self.original.name
            shutil.copyfile(self.original,target)
            self.scr=target
            self.env=child
            self.effective=engine
            return "PASS" if result == "PASS" else "ACCEPTED_" + result
        except OSError:
            self.close()
            return "STAGING_FAILED"

    def prepare(self):
        if self.requested == "wined3d_gl": return self
        try:
            policy_mod = load_policy()
            policy = policy_mod.load()
            info = gl_info()
            self.facts = policy_mod.facts(hardware(), info)
            self.plan = policy_mod.plan(self.facts, policy, self.requested)
        except (OSError, ValueError, ImportError, SyntaxError):
            self.reason = "POLICY_ERROR"; return self
        engines = policy["engines"]
        last = "DEFAULT"
        for engine in self.plan["order"]:
            if engine == "wined3d_gl":
                break
            kind = engines[engine]["kind"]
            child = self.candidate_env(engine, kind, info)
            if isinstance(child, str):
                self.trials.append((engine, child)); last = child; continue
            # Physically verified engines keep working even if the new texture
            # stage reports a defect; that is recorded as evidence, not acted on.
            verified = self.plan["confidence"].get(engine) == "physical_ma3_verified"
            result = self.trial(engine, kind, child, verified)
            self.trials.append((engine, result))
            if result == "PASS" or result.startswith("ACCEPTED_"):
                self.reason = "PROBE_PASS"
                return self
            last = "TEXTURE_FAILED" if result.startswith("TEXTURE_") else (
                result if result in ("PAYLOAD_MISSING", "STAGING_FAILED") else "PROBE_FAILED")
        if self.plan["order"] == ["wined3d_gl"]:
            self.reason = self.plan["reason"] if self.plan["reason"] == "SOFTWARE_GL" else "POLICY_WINED3D"
        else:
            self.reason = last
        return self

    def fall_back(self, reason):
        self.close()
        self.scr = self.original
        self.env = self.baseline_env
        self.effective = "wined3d_gl"
        self.reason = reason

    def close(self):
        if self.temp is not None:
            self.temp.cleanup()
            self.temp=None

    def report(self,state):
        """Best effort: provenance must never prevent MA3 from starting."""
        try:
            self._report(Path(state))
        except OSError:
            pass

    def _report(self,state):
        tmp=state/"v4-renderer.tmp"
        tmp.write_text("V4_RENDERER_REQUESTED="+self.requested+"\n"
                       "V4_RENDERER_EFFECTIVE="+self.effective+"\n"
                       "V4_RENDERER_STATUS="+self.reason+"\n"
                       "V4_RENDERER_FPS_SOURCE="+("WINE_PRESENT" if self.effective=="wined3d_gl" else
                                                  (self.fps_source if self.fps_source != "WINE_PRESENT" else "NONE"))+"\n",
                       encoding="ascii")
        with tmp.open("a", encoding="ascii") as report:
            if self.probe_stage:
                report.write("V4_RENDERER_PROBE=" + self.probe_stage + "\n")
            if self.plan:
                report.write("V4_RENDERER_POLICY=" + str(self.plan["policy_version"]) + "\n"
                             "V4_RENDERER_RULE=" + self.plan["rule"] + "\n"
                             "V4_RENDERER_REASON=" + self.plan["reason"] + "\n"
                             "V4_RENDERER_CONFIDENCE=" + self.plan["confidence"].get(self.effective, "unknown") + "\n"
                             "V4_RENDERER_FINGERPRINT=" + self.plan["fingerprint"] + "\n")
            if self.facts:
                gpu = "SOFTWARE" if self.facts["software_gl"] else (self.facts["codename"] or "UNKNOWN")
                report.write("V4_RENDERER_GPU=" + gpu + "\n")
                for driver in self.facts["drivers"]:
                    report.write("V4_RENDERER_DRIVER=" + driver + "\n")
            for ident in pci_ids():
                report.write("V4_RENDERER_PCI=" + ident + "\n")
            for engine, result in self.trials:
                report.write("V4_RENDERER_TRIAL=" + engine + ":" + result + "\n")
        os.replace(tmp,state/"v4-renderer.txt")
