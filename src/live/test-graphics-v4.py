import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

def load(name):
    spec=importlib.util.spec_from_file_location(name,Path(__file__).with_name(name+".py"))
    m=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m
g=load("graphics-v4")
prefs=load("preferences-v4")
gp=load("graphics-policy-v4")
KABINI="Accelerated: yes\nOpenGL renderer string: AMD Radeon HD 8400 / R3 Series (radeonsi, kabini, LLVM 19.1.7)\n"
GLK="Accelerated: yes\nOpenGL renderer string: Mesa Intel(R) UHD Graphics 600 (GLK 2)\n"
CHV="Accelerated: yes\nOpenGL renderer string: Mesa Intel(R) HD Graphics 400 (CHV)\n"
NAVI="Accelerated: yes\nOpenGL renderer string: AMD Radeon RX 6600 (radeonsi, navi23, LLVM 19.1.7)\n"

def payload(root):
    for rel in g.FILES.values():
        (root/rel).parent.mkdir(parents=True,exist_ok=True)
        (root/rel).write_bytes(b"synthetic dll")
    (root/"graphics-probe.exe").write_bytes(b"synthetic probe")

class icds:
    """Point the shipped policy's ICD paths at synthetic files."""
    def __init__(self, root):
        self.root=root
    def __enter__(self):
        real=gp.load
        root=self.root
        def fake(path=gp.POLICY):
            data=real(path)
            for k in data["vulkan_icds"]:
                f=root/(k+".json"); f.write_text("{}"); data["vulkan_icds"][k]=str(f)
            return data
        mod=g.load_policy()
        mod.load=fake
        self.p=patch.object(g,"load_policy",return_value=mod); self.p.start(); return self
    def __exit__(self,*a):
        self.p.stop()
class Test(unittest.TestCase):
    def test_options(self):
        for renderer in g.RENDERERS:
            _,opts=prefs.parse(("[preferences]\nrenderer="+renderer+"\n").encode())
            self.assertEqual(opts,{"renderer":renderer})
            self.assertEqual(prefs.operations(opts),[])
        _,opts=prefs.parse(b"[preferences]\nrenderer=bogus\n")
        self.assertEqual(opts,{})
    def test_default_exact(self):
        env={"WINEDEBUG":"-all","WINEPREFIX":"/prefix"}
        s=g.Selection(Path("original.scr"),env,"wined3d_gl")
        with patch.object(g,"hardware",side_effect=AssertionError("must not probe")):
            s.prepare()
        self.assertEqual(s.env,env)
        self.assertEqual(s.scr,Path("original.scr"))
        self.assertIsNone(s.temp)
    def test_probe_results_only_return_known_tokens(self):
        self.assertEqual(g.probe_result(b"D3D9_PROBE_FAILED=DEVICE\r\n", 1, "dxvk"), "DEVICE")
        self.assertEqual(g.probe_result(b"D3D9_PROBE_FAILED=UNTRUSTED\n", 1, "dxvk"), "NO_RESULT")
        self.assertEqual(g.probe_result(g.PASS + b"\n", 0, "dxvk2"), "DLL_IDENTITY")
        native = b"Loaded x d3d9.dll: native\r\n"
        self.assertEqual(g.probe_result(native + b"D3D9_PROBE_TEXTURE_PASS\r\n" + g.PASS + b"\r\n", 0, "dxvk2"), "PASS")
        self.assertEqual(g.probe_result(native + b"D3D9_PROBE_TEXTURE_FAILED=DXT1\n" + g.PASS + b"\n", 0, "dxvk1"), "TEXTURE_DXT1")
        self.assertEqual(g.probe_result(native + g.PASS + b"\n", 0, "dxvk2"), "TEXTURE_NO_RESULT")
        self.assertEqual(g.probe_result(native + b"D3D9_PROBE_TEXTURE_FAILED=bad;rm\n" + g.PASS + b"\n", 0, "dxvk2"), "TEXTURE_NO_RESULT")

    def test_bounded_probe_reads_pipe_and_caps_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            wine = root / "wine"
            wine.write_text("#!/bin/sh\nprintf '%s\\n' 'Loaded synthetic d3d9.dll: native' "
                            "'D3D9_PROBE_TEXTURE_PASS' 'D3D9_PROBE_CLEAR_READBACK_PRESENT_PASS'\n")
            wine.chmod(0o755)
            self.assertEqual(g.probe(root / "unused.exe", {"PATH": directory}, "dxvk"), "PASS")
            wine.write_text("#!/bin/sh\nexec /bin/dd if=/dev/zero bs=262145 count=1 status=none\n")
            self.assertEqual(g.probe(root / "unused.exe", {"PATH": directory}, "dxvk"), "OUTPUT_LIMIT")

    def test_no_software_vulkan(self):
        soft="Accelerated: no\nOpenGL renderer string: llvmpipe (LLVM 19)\n"
        with patch.object(g,"hardware",return_value=set()),patch.object(g,"gl_info",return_value=soft),\
             patch.object(g,"probe",side_effect=AssertionError("must not probe")):
            s=g.Selection(Path("original.scr"),{},"dxvk").prepare()
        self.assertEqual(s.reason,"SOFTWARE_GL")
        self.assertEqual(s.effective,"wined3d_gl")
        with tempfile.TemporaryDirectory() as d:
            s.report(d)
            text=(Path(d)/"v4-renderer.txt").read_text()
        self.assertIn("V4_RENDERER_GPU=SOFTWARE",text)
        self.assertNotIn("V4_RENDERER_TRIAL=",text)
    def test_nine_staging_and_cleanup(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            scr=root/"MarineAquarium3.scr"
            scr.write_bytes(b"synthetic scr")
            (root/"nine").mkdir()
            (root/g.FILES["gallium_nine"]).write_bytes(b"synthetic dll")
            (root/"graphics-probe.exe").write_bytes(b"synthetic probe")
            env={"WINEPREFIX":"/prefix","WINEDEBUG":"-all"}
            with patch.object(g,"hardware",return_value={("0x1002","radeon")}),patch.object(g,"gl_info",return_value=KABINI),patch.object(g,"ADAPTER",root/"graphics-probe.exe"),patch.object(g,"probe",return_value="PASS"):
                s=g.Selection(scr,env,"gallium_nine",root).prepare()
            self.assertEqual(s.effective,"gallium_nine")
            self.assertEqual(s.scr.name,scr.name)
            self.assertNotEqual(s.scr,scr)
            self.assertEqual(s.scr.read_bytes(),scr.read_bytes())
            self.assertEqual(s.env["WINEPREFIX"],env["WINEPREFIX"])
            self.assertNotIn("WINEDLLOVERRIDES",env)
            self.assertTrue((s.scr.parent/"d3d9.dll").is_symlink())
            staged=s.scr
            s.report(root)
            self.assertIn("V4_RENDERER_STATUS=PROBE_PASS",(root/"v4-renderer.txt").read_text())
            s.close()
            self.assertFalse(staged.exists())
            self.assertTrue(scr.exists())
    def test_failed_probe_restores_original(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            payload(root)
            scr=root/"original.scr"
            scr.touch()
            with patch.object(g,"hardware",return_value={("0x1002","amdgpu")}),patch.object(g,"gl_info",return_value=NAVI),\
                 icds(root),patch.object(g,"probe",return_value="DEVICE"):
                s=g.Selection(scr,{"WINEDEBUG":"-all"},"dxvk",root).prepare()
            self.assertEqual(s.effective,"wined3d_gl")
            self.assertEqual(s.reason,"PROBE_FAILED")
            self.assertEqual(s.trials,[("dxvk2","DEVICE")])
            self.assertEqual(s.scr,scr)
            self.assertEqual(s.env,{"WINEDEBUG":"-all"})
            self.assertIsNone(s.temp)
    def selection(self, root, devices, info, results, requested="auto"):
        scr=root/"MarineAquarium3.scr"; scr.write_bytes(b"synthetic scr")
        calls=[]
        def fake_probe(app, env, engine):
            calls.append((engine, env.get("VK_DRIVER_FILES"), env.get("D3D_MODULE_PATH")))
            return results.get(engine, "DEVICE")
        with patch.object(g,"hardware",return_value=devices),patch.object(g,"gl_info",return_value=info),\
             patch.object(g,"ADAPTER",scr),icds(root),patch.object(g,"probe",side_effect=fake_probe):
            s=g.Selection(scr,{"WINEDEBUG":"-all"},requested,root).prepare()
        return s, calls

    def test_t430_intel_dxvk_uses_anv_and_never_nine(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); payload(root)
            s,calls=self.selection(root,{("0x8086","i915")},GLK,{"dxvk2":"PASS"})
            self.assertEqual(s.effective,"dxvk2")
            self.assertEqual([c[0] for c in calls],["dxvk2"])
            self.assertTrue(calls[0][1].endswith("anv.json"))
            s.report(root)
            text=(root/"v4-renderer.txt").read_text()
            for line in ("V4_RENDERER_EFFECTIVE=dxvk2","V4_RENDERER_RULE=intel-gemini-lake",
                         "V4_RENDERER_GPU=GLK","V4_RENDERER_DRIVER=i915","V4_RENDERER_TRIAL=dxvk2:PASS",
                         "V4_RENDERER_CONFIDENCE=capability_inferred"):
                self.assertIn(line,text)
            s.close()

    def test_texture_defect_falls_through_to_next_engine(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); payload(root)
            s,calls=self.selection(root,{("0x8086","i915")},GLK,{"dxvk2":"TEXTURE_DXT1","dxvk1":"TEXTURE_L8"})
            self.assertEqual(s.effective,"wined3d_gl")
            self.assertEqual(s.reason,"TEXTURE_FAILED")
            self.assertEqual(s.trials,[("dxvk2","TEXTURE_DXT1"),("dxvk1","TEXTURE_L8")])
            self.assertIsNone(s.temp)

    def test_manual_dxvk2_on_hasvk_claims_vulkan_1_3_for_that_launch_only(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); payload(root)
            seen=[]
            scr=root/"MarineAquarium3.scr"; scr.write_bytes(b"x")
            def fake_probe(app, env, engine):
                seen.append((engine, env.get("hasvk_report_vk_1_3_version"), env.get("VK_DRIVER_FILES")))
                return "PASS"
            class Icds(icds):
                def __enter__(self):
                    real=gp.load; root=self.root
                    def fake(path=gp.POLICY):
                        data=real(path)
                        for k in data["vulkan_icds"]:
                            name={"anv":"intel_icd.json","hasvk":"intel_hasvk_icd.json","radv":"radeon_icd.json"}[k]
                            f=root/name; f.write_text("{}"); data["vulkan_icds"][k]=str(f)
                        return data
                    mod=g.load_policy(); mod.load=fake
                    self.p=patch.object(g,"load_policy",return_value=mod); self.p.start(); return self
            with patch.object(g,"hardware",return_value={("0x8086","i915")}),patch.object(g,"gl_info",return_value=CHV),\
                 Icds(root),patch.object(g,"probe",side_effect=fake_probe):
                s=g.Selection(scr,{"WINEDEBUG":"-all"},"dxvk2",root).prepare()
            self.assertEqual(seen[0][:2],("dxvk2","true"))
            self.assertTrue(seen[0][2].endswith("intel_hasvk_icd.json"))
            self.assertEqual(s.effective,"dxvk2")
            self.assertNotIn("hasvk_report_vk_1_3_version",s.baseline_env)
            s.close()
            # DXVK 1.10.3 on the same chip never gets the 1.3 claim.
            seen.clear()
            with patch.object(g,"hardware",return_value={("0x8086","i915")}),patch.object(g,"gl_info",return_value=CHV),\
                 Icds(root),patch.object(g,"probe",side_effect=fake_probe):
                s=g.Selection(scr,{"WINEDEBUG":"-all"},"dxvk1",root).prepare()
            self.assertEqual(seen,[("dxvk1",None,str(root/"intel_hasvk_icd.json"))])
            s.close()

    def test_rock_pi_uses_hasvk_legacy_dxvk_only(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); payload(root)
            s,calls=self.selection(root,{("0x8086","i915")},CHV,{"dxvk2":"DEVICE","dxvk1":"PASS"})
            self.assertEqual([c[0] for c in calls],["dxvk2","dxvk1"])
            self.assertTrue(calls[1][1].endswith("hasvk.json"))
            self.assertEqual(s.effective,"dxvk1")
            s.close()

    def test_t520_nine_survives_texture_stage_defect_but_records_it(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); payload(root)
            s,calls=self.selection(root,{("0x1002","radeon")},KABINI,{"gallium_nine":"TEXTURE_L8"})
            self.assertEqual(s.effective,"gallium_nine")
            self.assertEqual(s.trials,[("gallium_nine","ACCEPTED_TEXTURE_L8")])
            self.assertIsNone(calls[0][1])
            s.close()

    def test_manual_nine_on_intel_is_allowed_but_texture_gated(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); payload(root)
            s,_=self.selection(root,{("0x8086","i915")},GLK,{"gallium_nine":"TEXTURE_DXT1"},"gallium_nine")
            self.assertEqual(s.effective,"wined3d_gl")
            self.assertEqual(s.trials,[("gallium_nine","TEXTURE_DXT1")])
            s,_=self.selection(root,{("0x8086","i915")},GLK,{"gallium_nine":"PASS"},"gallium_nine")
            self.assertEqual(s.effective,"gallium_nine")
            s.close()

    def test_manual_dxvk_on_radeon_kernel_driver_has_no_vulkan(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); payload(root)
            s,calls=self.selection(root,{("0x1002","radeon")},KABINI,{},"dxvk")
            self.assertEqual(calls,[])
            self.assertEqual(s.reason,"NO_VULKAN_DRIVER")

    def test_native_fps_env(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); layer=root/"layer.json"; layer.write_text("{}")
            env={}
            with patch.object(g,"VK_OVERLAY_MANIFEST",layer):
                self.assertEqual(g.native_fps_env(env,"dxvk",root),"MESA_VK_OVERLAY")
            self.assertEqual(env["VK_INSTANCE_LAYERS"],"VK_LAYER_MESA_overlay")
            self.assertIn("no_display=1",env["VK_LAYER_MESA_OVERLAY_CONFIG"])
            env={}
            with patch.object(g,"VK_OVERLAY_MANIFEST",root/"absent.json"):
                self.assertIsNone(g.native_fps_env(env,"dxvk",root))
            self.assertEqual(env,{})
            env={}
            self.assertEqual(g.native_fps_env(env,"nine",root),"GALLIUM_HUD_DUMP")
            self.assertEqual(env["GALLIUM_HUD_VISIBLE"],"false")
            self.assertIsNone(g.native_fps_env({},"nine",root/"a,b"))
            self.assertIsNone(g.native_fps_env({},"wined3d",root))

    def test_native_fps_reader_is_incremental_bounded_and_numeric(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            r=g.NativeFps(root,"MESA_VK_OVERLAY")
            self.assertEqual(r.poll(),[])
            f=root/"vk-overlay.txt"
            f.write_text("frame, fps, gpu\n1, 59.8, 3\n2, 60.1")
            self.assertEqual(r.poll(),[59.8])
            with f.open("a") as w: w.write(", 4\n3, bad, 1\n4, 99999, 1\n5, 30.5, 1\n")
            self.assertEqual(r.poll(),[60.1,30.5])
            h=g.NativeFps(root,"GALLIUM_HUD_DUMP")
            (root/"fps").write_bytes(b"48.25\n\xff\xfe\n51\n")
            self.assertEqual(h.poll(),[48.25,51.0])
            link=root/"link"; link.mkdir(); (link/"fps").symlink_to(root/"fps")
            self.assertEqual(g.NativeFps(link,"GALLIUM_HUD_DUMP").poll(),[])

    def test_dxvk_render_size_from_its_own_log_numbers_only(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            self.assertIsNone(g.render_size(root))
            (root/"MarineAquarium3_d3d9.log").write_bytes(
                b"info:  DXVK: v2.6.2\ninfo:  Some GPU name\ninfo:    Buffer size:  1440x900\n"
                b"info:    Buffer size:  1920x1200\n")
            self.assertEqual(g.render_size(root),"1920x1200")
            env={}
            layer=root/"layer.json"; layer.write_text("{}")
            with patch.object(g,"VK_OVERLAY_MANIFEST",layer):
                g.native_fps_env(env,"dxvk",root)
            self.assertEqual(env["DXVK_LOG_LEVEL"],"info")
            self.assertEqual(env["DXVK_LOG_PATH"],"Z:"+str(root).replace("/","\\"))

    def test_pci_ids_from_render_nodes_only(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            for node,vendor,device in (("renderD128","0x8086","0x3185"),("renderD129","0x10de","0x1e07"),("renderD130","bad","0x1")):
                dev=root/"devices"/node; dev.mkdir(parents=True)
                (dev/"vendor").write_text(vendor+"\n"); (dev/"device").write_text(device+"\n")
                (root/"class/drm").mkdir(parents=True,exist_ok=True); (root/"class/drm"/node).mkdir()
                (root/"class/drm"/node/"device").symlink_to(dev)
            self.assertEqual(g.pci_ids(root),["10de:1e07","8086:3185"])

    def test_uncapped_env_for_trials(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); env={}
            self.assertTrue(g.uncapped_env(env,"nine",root))
            self.assertEqual(env,{"vblank_mode":"0"})
            env={}
            self.assertTrue(g.uncapped_env(env,"dxvk",root))
            self.assertEqual(env["vblank_mode"],"0")
            self.assertEqual(env["DXVK_CONFIG_FILE"],"Z:"+str(root/"dxvk.conf").replace("/","\\"))
            self.assertEqual((root/"dxvk.conf").read_text(),"d3d9.presentInterval = 0\n")

if __name__=="__main__": unittest.main()
