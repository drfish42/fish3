import copy
import importlib.util
import unittest
from pathlib import Path

LIB = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("gp", LIB / "graphics-policy-v4.py")
gp = importlib.util.module_from_spec(spec); spec.loader.exec_module(gp)

def gl(renderer, accel=True):
    return f"    Accelerated: {'yes' if accel else 'no'}\nOpenGL renderer string: {renderer}\n"

T430 = ({("0x8086", "i915")}, gl("Mesa Intel(R) UHD Graphics 600 (GLK 2)"))
ROCK = ({("0x8086", "i915")}, gl("Mesa Intel(R) HD Graphics 400 (CHV)"))
T520 = ({("0x1002", "radeon")}, gl("AMD Radeon HD 8400 / R3 Series (radeonsi, kabini, LLVM 19.1.7, DRM 2.50, 6.12.57)"))
T520_MESA = ({("0x1002", "radeon")}, gl("AMD Radeon HD 8400 (KABINI, LLVM 19.1.7, DRM 2.50)"))
# Exact string from the owner's t520 log (2026-12-03).
T520_REAL = ({("0x1002", "radeon")}, gl("KABINI (radeonsi, , ACO, DRM 2.50, 6.12.118+deb13-amd64)"))
TGL = ({("0x8086", "i915")}, gl("Mesa Intel(R) Xe Graphics (TGL GT2)"))
HSW = ({("0x8086", "i915")}, gl("Mesa Intel(R) HD Graphics 4600 (HSW GT2)"))
RDNA = ({("0x1002", "amdgpu")}, gl("AMD Radeon RX 6600 (radeonsi, navi23, LLVM 19.1.7)"))
NOUV = ({("0x10de", "nouveau")}, gl("NV126"))
SOFT = (set(), gl("llvmpipe (LLVM 19.1.7, 256 bits)", accel=False))

class Policy(unittest.TestCase):
    def setUp(self):
        self.p = gp.load()

    def run_plan(self, hw, req="auto"):
        return gp.plan(gp.facts(*hw), self.p, req)

    def test_shipped_policy_validates(self):
        self.assertEqual(self.p["schema"], 1)

    def test_t430_prefers_dxvk_never_nine(self):
        r = self.run_plan(T430)
        self.assertEqual(r["rule"], "intel-gemini-lake")
        self.assertEqual(r["order"], ["dxvk2", "dxvk1", "wined3d_gl"])
        self.assertNotIn("gallium_nine", r["order"])
        self.assertTrue(r["vulkan_icd"].endswith("intel_icd.json"))
        self.assertEqual(r["confidence"]["wined3d_gl"], "physical_ma3_verified")

    def test_rock_pi_uses_legacy_dxvk_on_hasvk(self):
        r = self.run_plan(ROCK)
        self.assertEqual(r["order"], ["dxvk2", "dxvk1", "wined3d_gl"])   # dxvk2 with the 1.3 claim
        self.assertTrue(r["vulkan_icd"].endswith("intel_hasvk_icd.json"))

    def test_t520_keeps_nine(self):
        for hw in (T520, T520_MESA, T520_REAL):
            with self.subTest(hw=hw[1]):
                r = self.run_plan(hw)
                self.assertEqual(r["order"], ["gallium_nine", "wined3d_gl"])
                self.assertEqual(r["rule"], "amd-kabini-radeon")
                self.assertEqual(r["confidence"]["gallium_nine"], "physical_ma3_verified")
                self.assertIsNone(r["vulkan_icd"])

    def test_r600_trinity_codename_and_rule(self):
        f = gp.facts({("0x1002", "radeon")}, gl("AMD ARUBA (DRM 2.50.0 / 6.12.118+deb13-amd64, LLVM 19.1.7)"))
        self.assertEqual(f["codename"], "ARUBA")
        r = gp.plan(f, self.p)
        self.assertEqual((r["rule"], r["order"]), ("amd-radeon-other", ["gallium_nine", "wined3d_gl"]))
        self.assertIsNone(r["vulkan_icd"])
        # Never report a version token as a GPU name.
        self.assertEqual(gp.facts({("0x1002", "radeon")}, gl("Something (DRM 3.0)"))["codename"], "")

    def test_gen12_and_legacy_intel(self):
        self.assertEqual(self.run_plan(TGL)["rule"], "intel-gen9-plus")
        self.assertEqual(self.run_plan(HSW)["order"], ["wined3d_gl"])
        self.assertEqual(self.run_plan(HSW)["rule"], "intel-haswell")
        self.assertEqual(self.run_plan(HSW)["confidence"]["wined3d_gl"], "physical_ma3_verified")

    def test_amdgpu_and_nvidia(self):
        self.assertEqual(self.run_plan(RDNA)["order"][0], "dxvk2")
        self.assertEqual(self.run_plan(NOUV)["order"], ["wined3d_gl"])

    def test_software_gl_is_wined3d_only_even_when_manual(self):
        for req in ("auto", "dxvk", "gallium_nine"):
            r = self.run_plan(SOFT, req)
            self.assertEqual(r["order"], ["wined3d_gl"])
        self.assertEqual(self.run_plan(SOFT)["reason"], "SOFTWARE_GL")

    def test_unaccelerated_intel_is_software(self):
        hw = ({("0x8086", "i915")}, gl("Mesa Intel(R) UHD Graphics 600 (GLK 2)", accel=False))
        self.assertEqual(self.run_plan(hw)["order"], ["wined3d_gl"])

    def test_manual_precedes_policy_but_wined3d_stays_last(self):
        r = self.run_plan(T430, "gallium_nine")
        self.assertEqual(r["order"], ["gallium_nine", "wined3d_gl"])
        self.assertEqual(r["confidence"]["gallium_nine"], "observed_defect")
        self.assertEqual(r["reason"], "MANUAL_GALLIUM_NINE")
        self.assertEqual(self.run_plan(ROCK, "dxvk")["order"], ["dxvk2", "dxvk1", "wined3d_gl"])
        self.assertEqual(self.run_plan(T520, "dxvk")["order"], ["dxvk2", "dxvk1", "wined3d_gl"])
        self.assertEqual(self.run_plan(T430, "dxvk1")["order"], ["dxvk1", "wined3d_gl"])
        self.assertEqual(self.run_plan(T430, "wined3d_gl")["order"], ["wined3d_gl"])

    def test_bad_value_rejected(self):
        with self.assertRaises(gp.PolicyError):
            self.run_plan(T430, "vulkan")

    def test_fingerprint_changes_with_hardware_not_restart(self):
        a = self.run_plan(T430)["fingerprint"]
        self.assertEqual(a, self.run_plan(T430)["fingerprint"])
        self.assertNotEqual(a, self.run_plan(ROCK)["fingerprint"])

    def test_validation_rejects_unsafe_policies(self):
        bad = copy.deepcopy(self.p); bad["rules"][2]["candidates"].append({"engine": "gallium_nine", "confidence": "observed_defect"})
        with self.assertRaises(gp.PolicyError): gp.validate(bad)
        bad = copy.deepcopy(self.p); bad["rules"][2]["candidates"] = [{"engine": "dxvk2", "confidence": "capability_inferred"}]
        with self.assertRaises(gp.PolicyError): gp.validate(bad)
        bad = copy.deepcopy(self.p); bad["rules"].pop()
        with self.assertRaises(gp.PolicyError): gp.validate(bad)
        bad = copy.deepcopy(self.p); bad["rules"][2]["vulkan"] = "lavapipe"
        with self.assertRaises(gp.PolicyError): gp.validate(bad)

if __name__ == "__main__":
    unittest.main()
