import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from bee_assets import cli, compatibility, demo, project


class CompatibilityTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.inputs = self.root / "source"
        self.inputs.mkdir()
        demo.create(self.inputs)
        self.manifest = self.inputs / "project.json"
        self.runtime = self.root / "host.json"
        self.inventory = self.root / "map.zone"
        self.out = self.root / "build"

    def configure(self, **changes):
        cfg = json.loads(self.manifest.read_text())
        self.manifest.write_text(json.dumps(cfg | changes))

    def run_cli(self, *args, status=0):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main([str(arg) for arg in args])
        self.assertEqual(code, status, err.getvalue())
        return json.loads(out.getvalue())

    def test_report_is_portable_and_not_packed(self):
        self.configure(required_functions=["OnContact"])
        with patch("bee_assets.compiler.subprocess.run") as run:
            report = self.run_cli("build", self.manifest, self.out)
            run.assert_not_called()
        self.assertEqual(report.pop("output"), str(self.out))
        self.assertEqual(report["references"]["status"], "unchecked")
        self.assertEqual(report["functions"]["status"], "unchecked")
        self.assertIsNone(report["zonetool"])
        self.assertFalse(report["verified"])
        self.assertNotIn(self.root.name, json.dumps(report))
        self.assertEqual(report, json.loads((self.out / "compatibility.json").read_text()))
        self.assertNotIn("compatibility", (self.out / "zone_source/mod.csv").read_text())

    def test_strict_mode_leaves_no_partial_output(self):
        report = self.run_cli("build", self.manifest, self.out, "--strict", status=1)
        self.assertFalse(self.out.exists())
        self.assertIsNone(report["references"]["missing"])
        self.assertEqual(report["functions"]["status"], "not_required")
        self.inventory.write_text("material,,$default\nimage,$default\n")
        self.runtime.write_text('{"functions":["lower"]}')
        self.out.mkdir()
        report = self.run_cli("build", self.manifest, self.out, "--strict",
                              "--runtime", self.runtime, "--require-function", "Raise",
                              "--inventory", self.inventory, status=1)
        self.assertEqual(report["references"]["missing"], [["material", "$default"]])
        self.assertEqual(report["functions"]["missing"], ["raise"])
        self.assertEqual(list(self.out.iterdir()), [])

    def test_shared_zones_and_runtime(self):
        self.configure(required_functions=["Raise", "lower"], references={"image": ["glass"]})
        self.runtime.write_text('{"functions":["RAISE","lower","idle"]}')
        self.inventory.write_text('image,glass\nmaterial,,$default\n')
        shared = self.root / "common.zone"
        shared.write_text('// common\n\nMATERIAL,"$default"\nimage,,glass\n', encoding="utf-8-sig")
        result = self.run_cli("build", self.manifest, "--check", "--strict",
                              "--inventory", self.inventory, "--inventory", shared,
                              "--runtime", self.runtime, "--require-function", "LOWER")
        self.assertEqual(result["functions"]["required"], ["lower", "raise"])
        self.assertEqual(result["functions"]["status"], "passed")
        self.assertEqual(result["references"], {"status": "passed", "inventories": 2,
                                                "source": "project", "missing": []})
        self.assertIsNone(result["output"])
        self.assertFalse((self.inputs / "compatibility.json").exists())

    def test_compiler_discovered_references(self):
        self.inventory.write_text("material,$default\nsound,wind\n")
        tool = {"external": [["sound", "wind"], ["material", "$default"], ["xanim", "open"]],
                "version": None, "capabilities": [], "confirmed": []}
        with patch("bee_assets.compiler.compile_zone", return_value=tool):
            result = project.build(self.manifest, inventories=[self.inventory], zonetool="compiler.exe")
        self.assertTrue(result["verified"])
        self.assertEqual(result["references"]["source"], "packed")
        self.assertEqual(result["references"]["missing"], [["xanim", "open"]])
        self.assertEqual(result["external"], [["material", "$default"], ["sound", "wind"], ["xanim", "open"]])

    def test_invalid_inputs(self):
        for contents in ("bad", "type,name,extra", 'image,"unclosed', "x" * 16385):
            self.inventory.write_text(contents)
            with self.subTest(contents=contents[:24]), self.assertRaises(ValueError):
                compatibility.references([], [self.inventory])
        for invalid in ("open", [None], ["../file"], ["a()"], [1], ["a\nb"]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                compatibility.functions({"required_functions": invalid}, [], None)
        for invalid in ('{}', '{"functions":true}', '{"functions":[],"exe":"x"}'):
            self.runtime.write_text(invalid)
            with self.subTest(profile=invalid), self.assertRaises(ValueError):
                compatibility.functions({}, [], self.runtime)
        self.configure(runtime="host.json")
        with self.assertRaisesRegex(ValueError, "Unknown project"):
            project.build(self.manifest)

    def test_probe_needs_explicit_tool(self):
        with patch("bee_assets.compiler.probe_zonetool", return_value={"version": None}) as probe:
            result = self.run_cli("probe", "--zonetool", "my tool")
        probe.assert_called_once_with(Path("my tool"))
        self.assertIsNone(result["version"])

    def test_scripts_need_explicit_requirements_for_strict_mode(self):
        (self.inputs / "scripts").mkdir()
        (self.inputs / "scripts/start.gsc").write_text("main() {}")
        self.manifest.write_text(json.dumps({"sounds": "sounds.json", "mod": {
            "name": "Demo", "mode": "zm", "version": "1", "scripts": ["start.gsc"],
        }}))
        self.runtime.write_text('{"functions":[]}')
        with self.assertRaises(compatibility.IncompatibleTarget) as failure:
            project.build(self.manifest, runtime=self.runtime, strict=True)
        self.assertEqual(failure.exception.report["functions"]["status"], "unchecked")
        self.configure(required_functions=[])
        self.assertEqual(project.build(self.manifest, strict=True)["functions"]["status"], "not_required")

    def test_ui_requirements(self):
        tracked = {"weapons": {"sample": {"animationTracks": {"rotor": "turn"}}}}
        self.assertEqual(compatibility.functions(tracked, [], None)["status"], "unchecked")
        self.assertEqual(compatibility.functions({"mod": {"ui_scripts": ["a.lua"]}}, [], None)["status"],
                         "unchecked")
        for name in (".foo", "foo.", "foo..bar", "a.*", "foo.1", "foo/bar", "a." + "b" * 127):
            with self.subTest(name=name), self.assertRaises(ValueError):
                compatibility.functions({}, [name], None)
        self.runtime.write_text('{"functions":["Foo","mods.SetTime"]}')
        result = compatibility.functions({}, ["foo", "mods.settime"], self.runtime)
        self.assertEqual(result["missing"], ["mods.settime"])

    def test_no_requirements(self):
        self.manifest.write_text('{"sounds":"sounds.json"}')
        result = project.build(self.manifest, strict=True)
        for key in ("references", "functions"):
            self.assertEqual(result[key]["status"], "not_required")
