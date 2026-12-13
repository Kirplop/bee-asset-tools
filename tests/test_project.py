import contextlib
import io
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bee_assets import cast, cli, compiler, demo, paths, project


class ProjectTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.inputs = self.root / "input files"
        self.inputs.mkdir()
        demo.create(self.inputs)
        self.manifest = self.inputs / "project.json"
        self.output = self.root / "output files"

    def write(self, data):
        self.manifest.write_text(json.dumps(data), encoding="utf-8")

    def invoke(self, *args, success=True):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(map(str, args)))
        self.assertEqual(code, 0 if success else 1, err.getvalue())
        if success:
            return json.loads(out.getvalue())
        self.assertNotIn("Traceback", err.getvalue())
        return err.getvalue()

    def test_track_demo(self):
        sample = self.root / "tracks"
        self.invoke("demo", sample, "--tracks")
        slots = self.invoke("inspect", sample / "base.json")
        self.assertEqual(slots["blocked"], {"RECHAMBER_ALT": "boltAction", "ADS_RECHAMBER": "boltAction"})
        self.assertEqual(len(slots["available"]), 17)
        manifest = sample / "project.json"
        report = self.invoke("build", manifest, "--check")
        self.assertEqual(report["functions"]["status"], "unchecked")
        self.assertEqual(report["viewmodelAnimations"]["demo_zm"]["reservations"],
                         {"RELOAD_START_ALT": "demo_dial", "HYBRID_SIGHT_ON": "demo_rotor"})
        runtime = self.root / "runtime.json"
        names = report["functions"]["required"]
        runtime.write_text(json.dumps({"functions": [name.upper() for name in names]}))
        self.invoke("build", manifest, self.output, "--strict", "--runtime", runtime, success=False)
        self.assertFalse(self.output.exists())
        runtime.write_text(json.dumps({"functions": names}))
        result = self.invoke("build", manifest, self.output, "--strict", "--runtime", runtime)
        self.assertEqual(result["functions"]["status"], "passed")
        self.assertEqual(result["viewmodelAnimations"], report["viewmodelAnimations"])
        script = Path("ui_scripts/mp/demo_tracks/__init__.lua")
        self.assertEqual((sample / script).read_bytes(), (self.output / script).read_bytes())
        for name in ("dial", "rotor"):
            path = self.output / "zonetool/mod/xanim" / f"demo_{name}.cast"
            clip = self.invoke("inspect", path)["animations"][0]
            self.assertEqual(clip["tracks"], ["j_" + name])
            self.assertEqual(clip["loop"], name == "rotor")
            self.assertEqual(clip["last_frame"], 30)

    def test_demo_end_to_end(self):
        self.invoke("demo", self.root / "new")
        result = self.invoke("build", self.manifest, "--check", "--zone", "trial")
        self.assertEqual(result["assets"], 3)
        self.assertIsNone(result["output"])
        self.invoke("build", self.manifest, self.output, "--zone", "trial")
        inputs = self.output / "zonetool/trial"
        self.assertEqual(self.invoke("inspect", inputs / "loaded_sound/demo_tone.wav")["rate"], 48000)
        model = self.invoke("inspect", inputs / "xmodel/demo_triangle.cast")
        self.assertEqual(model["models"][0]["meshes"], 1)
        clip = self.invoke("inspect", inputs / "xanim/demo_bob.cast")["animations"][0]
        self.assertEqual(clip["notes"], [["demo_peak", 15], ["end", 30]])
        zone = (self.output / "zone_source/trial.csv").read_text()
        self.assertIn("material,,$default\n", zone)
        self.assertIn("xanim,demo_bob\n", zone)

    def test_standalone_commands(self):
        for command, filename in [("model", "triangle.glb"), ("anim", "bob.xanim")]:
            target = self.output / (command + ".cast")
            self.invoke("inspect", self.inputs / filename)
            self.invoke(command, self.inputs / filename, target)
            data = target.read_bytes()
            self.invoke(command, self.inputs / filename, target, success=False)
            self.assertEqual(data, target.read_bytes())
        self.invoke("sounds", self.inputs / "sounds.json", self.root / "sounds")
        self.assertTrue((self.root / "sounds/zone.csv").is_file())

    def test_material_slots_and_csv_order(self):
        self.write({"materials": {"mo/panel": {"template": "table.json", "textures": {"color": "bright"}}},
                    "models": {"panel": {"source": "triangle.glb", "materials": {"$default": "mo/panel"}}}})
        table = {"techniqueSet": "mat", "textureTable": [{"nameHash": 2695565377, "image": "old"}]}
        (self.inputs / "table.json").write_text(json.dumps(table))
        project.build(self.manifest, self.output)
        self.assertEqual((self.output / "zone_source/mod.csv").read_text().splitlines(),
                         ["image,,bright", "techset,,mat", "material,mo/panel", "xmodel,panel"])

    def test_no_overwrite_or_partial_build(self):
        self.output.mkdir()
        keep = self.output / "keep"
        keep.write_bytes(b"original")
        with self.assertRaisesRegex(ValueError, "empty"):
            project.build(self.manifest, self.output)
        self.assertEqual(keep.read_bytes(), b"original")
        self.write({"models": {"first": "triangle.glb", "second": "missing.glb"}})
        dest = self.root / "unused"
        self.assertIn("second", self.invoke("build", self.manifest, dest, success=False))
        self.assertFalse(dest.exists())

    def test_scope_and_cleanup(self):
        self.write({"models": {"sample": "../shared.glb"}})
        (self.root / "shared.glb").write_bytes((self.inputs / "triangle.glb").read_bytes())
        with self.assertRaisesRegex(ValueError, "outside"):
            project.build(self.manifest)
        self.invoke("build", self.manifest, "--input-root", self.root, "--check")
        with self.assertRaisesRegex(ValueError, "outside"):
            project.build(self.manifest)
        with self.assertRaises(ValueError):
            paths.input_file(self.inputs, "file:alternate")

    def test_reject_symlink(self):
        try:
            (self.inputs / "link").symlink_to(self.inputs / "triangle.glb")
        except OSError:
            self.skipTest("Symlink creation unavailable")
        with self.assertRaisesRegex(ValueError, "Linked"):
            paths.input_file(self.inputs, "link")

    def test_invalid_names(self):
        for bad in ["../bad", ".", "C:/out", "//share/path", r"..\bad", "nul", "COM1.txt",
                    "file:stream", "out.", "name\nx", "-option"]:
            with self.subTest(name=bad), self.assertRaises(ValueError):
                paths.asset_name(bad, nested=True)
        self.write({"animations": {"spin": "bob.xanim", "Spin": "bob.xanim"}})
        with self.assertRaisesRegex(ValueError, "collision"):
            project.build(self.manifest)

    def test_manifests_cannot_run_commands(self):
        with patch("bee_assets.compiler.subprocess.run") as run:
            self.write({"zonetool": "tool.exe", "sounds": "sounds.json"})
            self.assertIn("zonetool", self.invoke("build", self.manifest, "--check", success=False))
            run.assert_not_called()
        self.manifest.write_text('{"models": {}, "models": {}}')
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            project.build(self.manifest)

    def test_inconclusive_verification_fails(self):
        exe = self.root / "test.exe"
        exe.touch()
        self.write({"sounds": "sounds.json"})
        with patch("bee_assets.compiler.subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = 'zone "mod" has not passed'
            with self.assertRaisesRegex(ValueError, "inconclusive"):
                project.build(self.manifest, self.output, zonetool=exe)
        self.assertFalse(self.output.exists())

    def test_unknown_format(self):
        bad = self.inputs / "corrupt"
        bad.write_bytes(b"other")
        self.assertIn("Unknown format", self.invoke("inspect", bad, success=False))
        bad.write_bytes(b"cast")
        self.assertIn("CAST", self.invoke("inspect", bad, success=False))


class BinaryTests(unittest.TestCase):
    def test_model_base_guard(self):
        data = b"\x08\x01\x01\0\0\0" + bytes(0x378) + b"\x06\x01panel_base\0"
        fixed = compiler._model_base(data, "panel_base")
        self.assertEqual(fixed[6 + 0x301], 255)
        self.assertEqual(sum(a != b for a, b in zip(data, fixed)), 1)
        self.assertEqual(fixed, compiler._model_base(fixed, "panel_base"))
        nonempty = bytearray(data)
        nonempty[6 + 0x302] = 2
        self.assertEqual(compiler._model_base(bytes(nonempty), "panel_base"), nonempty)
        for item in [data[1:], data[:-1], data.replace(b"panel", b"other"),
                     data[:6 + 0x308] + b"\x01" + data[6 + 0x309:]]:
            with self.assertRaises(ValueError):
                compiler._model_base(item, "panel_base")

    def test_cast_bounds(self):
        root = cast.CastNode(b"root", 0, {"kv": cast.field("f", [1, 2])}, [])
        root.set_text("n", "sample")
        data = cast.HEADER + root.encode()
        self.assertEqual(cast.loads(data).text("n"), "sample")
        for item in (data[:-1], data + b"x", data[:20] + struct.pack("<I", 9) + data[24:],
                     data.replace(b"sample\0", b"samplex")):
            with self.assertRaises(ValueError):
                cast.loads(item)
        for n in (-1, 256, 1.2):
            with self.assertRaises(ValueError):
                cast.field("b", n)
