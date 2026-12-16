"""Offline, evidence-ranked renderer policy: pure functions, no side effects.

Inputs are facts already observed on this boot (DRM render nodes and the
OpenGL renderer string Mesa reports). Output is an ordered candidate list;
the caller must still validate every non-WineD3D candidate on the real
hardware (device creation plus texture integrity) before MA3 uses it.
No machine-specific profile is stored: the same facts always give the same
plan, and different hardware always gets a fresh assessment.
"""
from pathlib import Path
import hashlib
import json
import re

LIB = Path(__file__).resolve().parent
POLICY = LIB / "graphics-policy-v4.json"
CONFIDENCE = ("physical_ma3_verified", "capability_inferred", "unknown", "observed_defect")
PUBLIC = ("auto", "wined3d_gl", "gallium_nine", "dxvk", "dxvk2", "dxvk1")
SOFTWARE = re.compile(r"llvmpipe|softpipe|swrast|lavapipe|software rasterizer", re.I)
CODENAME = re.compile(r"\(([A-Z][A-Z0-9]{1,5})\b")
GALLIUM_AMD = re.compile(r"\((?:radeonsi|r600),\s*([a-z][a-z0-9_]+)", re.I)
# Real t520 string (owner log 2026-12-03): "KABINI (radeonsi, , ACO, DRM 2.50, ...)":
# Mesa puts the codename first when it has no marketing name.
# Codename first when there is no marketing name: "KABINI (radeonsi, , ACO, ...)"
# (Mesa 25) or "RENOIR (renoir, LLVM 14.0.6, ...)" (Mesa 22).
GALLIUM_AMD_LEAD = re.compile(r"^([A-Z][A-Z0-9_]{2,15}) \((?:radeonsi|r600|[a-z][a-z0-9_]*)\b")
# Marketing name then lowercase codename: "AMD Radeon RX 560 Series (polaris11, LLVM ...)".
AMD_LOWER = re.compile(r"\(([a-z][a-z0-9_]+),\s*(?:LLVM|ACO|DRM)\b")
# r600-era strings: "AMD ARUBA (DRM 2.50.0 / 6.12..., LLVM 19.1.7)".
R600_LEAD = re.compile(r"^AMD ([A-Z][A-Z0-9_]{2,15}) \(DRM\b")
NOT_CODENAMES = {"DRM", "LLVM", "ACO", "TM", "R"}

class PolicyError(ValueError):
    pass

def load(path=POLICY):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise PolicyError("POLICY_UNREADABLE") from exc
    validate(data)
    return data

def validate(data):
    if not isinstance(data, dict) or data.get("schema") != 1:
        raise PolicyError("POLICY_SCHEMA")
    engines = data.get("engines")
    rules = data.get("rules")
    if not isinstance(engines, dict) or "wined3d_gl" not in engines:
        raise PolicyError("POLICY_ENGINES")
    if not isinstance(rules, list) or not rules or rules[-1].get("match") != {}:
        raise PolicyError("POLICY_NO_FALLBACK_RULE")
    for rule in rules:
        cands = rule.get("candidates")
        if not isinstance(cands, list) or not cands:
            raise PolicyError("POLICY_RULE_EMPTY")
        if cands[-1].get("engine") != "wined3d_gl":
            raise PolicyError("POLICY_RULE_NO_WINED3D_FALLBACK")
        for c in cands + list(rule.get("avoid", [])):
            if c.get("engine") not in engines or c.get("confidence") not in CONFIDENCE:
                raise PolicyError("POLICY_CANDIDATE")
        if any(c["confidence"] == "observed_defect" for c in cands):
            raise PolicyError("POLICY_DEFECT_AS_CANDIDATE")
        vk = rule.get("vulkan")
        if vk is not None and vk not in data.get("vulkan_icds", {}):
            raise PolicyError("POLICY_ICD")
        sm = rule.get("start_max")
        if not (isinstance(sm, list) and len(sm) == 2 and all(isinstance(v, int) and v >= 320 for v in sm)):
            raise PolicyError("POLICY_START_MAX")
    return data

def renderer_string(gl_info):
    m = re.search(r"^OpenGL renderer string:\s*(.+)$", gl_info or "", re.M)
    return m.group(1).strip() if m else ""

def facts(devices, gl_info):
    """Normalise observations. devices: set of (vendor_id, kernel_driver)."""
    renderer = renderer_string(gl_info)
    drivers = sorted({d for _, d in devices})
    vendors = sorted({v for v, _ in devices})
    m = (GALLIUM_AMD_LEAD.search(renderer) or R600_LEAD.search(renderer)
         or CODENAME.search(renderer) or GALLIUM_AMD.search(renderer) or AMD_LOWER.search(renderer))
    if m and m.group(1).upper() in NOT_CODENAMES:
        m = None
    accelerated = "Accelerated: yes" in (gl_info or "")
    software = (not devices) or (not accelerated) or bool(SOFTWARE.search(renderer))
    return {
        "drivers": drivers,
        "vendors": vendors,
        "renderer": renderer,
        "codename": m.group(1).upper() if m else "",
        "software_gl": software,
        "multi_gpu": len(devices) > 1,
    }

def _matches(match, f):
    if "software_gl" in match and bool(match["software_gl"]) != f["software_gl"]:
        return False
    if f["software_gl"] and "software_gl" not in match and match:
        return False
    if "driver" in match and not set(match["driver"]) & set(f["drivers"]):
        return False
    if "codename" in match and f["codename"].upper() not in match["codename"]:
        return False
    return True

def fingerprint(f, policy):
    """Stable key for 'same hardware, same policy' (current-result reuse only)."""
    raw = json.dumps({"f": f, "p": policy.get("policy_version")}, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]

def plan(f, policy, requested="auto"):
    """Return the ordered candidate engines for this hardware and request.

    Manual requests are honoured even if the policy would avoid them (the
    owner asked); their only fallback is WineD3D. 'dxvk' expands to the DXVK versions the hardware rule
    allows, newest first; if the rule allows none, both are tried in order
    and the hardware probe decides.
    """
    if requested not in PUBLIC:
        raise PolicyError("RENDERER_VALUE")
    rule = next(r for r in policy["rules"] if _matches(r["match"], f))
    allowed = [c["engine"] for c in rule["candidates"]]
    if requested == "auto":
        order = list(allowed)
        reason = rule.get("reason", "POLICY_" + rule["id"].upper().replace("-", "_"))
    else:
        want = policy.get("aliases", {}).get(requested, [requested])
        # A manual choice falls back only to WineD3D, never to a different
        # experimental engine the owner did not ask for.
        order = [e for e in want if e in allowed] or list(want)
        reason = "MANUAL_" + requested.upper()
    if f["software_gl"]:
        # Never send a software-GL machine down a Vulkan or Nine path.
        order = ["wined3d_gl"]
        reason = "SOFTWARE_GL"
    if "wined3d_gl" in order:
        order.remove("wined3d_gl")
    order.append("wined3d_gl")
    conf = {c["engine"]: c["confidence"] for c in rule["candidates"]}
    conf.update({c["engine"]: c["confidence"] for c in rule.get("avoid", [])})
    icd = policy.get("vulkan_icds", {}).get(rule.get("vulkan")) if rule.get("vulkan") else None
    return {
        "rule": rule["id"],
        "reason": reason,
        "order": order,
        "confidence": {e: conf.get(e, "unknown") for e in order},
        "vulkan_icd": icd,
        "start_max": tuple(rule["start_max"]),
        "policy_version": policy.get("policy_version"),
        "fingerprint": fingerprint(f, policy),
    }
