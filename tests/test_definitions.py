import json
import tempfile
import unittest
from pathlib import Path

from bee_assets import project


class DefinitionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.output = self.base / "out"
        self.template = {"szInternalName": "base", "szDisplayName": "Base",
                         "clips": ["idle", "open"], "options": {"enabled": True}, "count": 2}
        self.write("template.json", self.template)
        self.changes = {"clips": {"1": "close"}, "szDisplayName": "Test model"}
        self.spec = {"template": "template.json", "overrides": self.changes}
        self.config = {"weapons": {"example": self.spec}}

    def write(self, name, value):
        path = self.base / name
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def build(self):
        return project.build(self.write("project.json", self.config), self.output)

    def test_sections_and_staging(self):
        self.write("defs.json", self.config["weapons"])
        self.config["weapons"] = "defs.json"
        self.config["references"] = {"xanim": ["idle", "close"]}
        self.config["effects"] = {"vfx/glow": [
            {"material": "xv/halo", "color": [1, 1, 1], "size": [5, 0],
             "opacity": [1, 0], "lifetime": 120}]}
        self.config["mod"] = {"name": "Sample", "mode": "zm", "version": "1",
                              "scripts": ["mp/demo.gsc"], "ui_scripts": ["mp/demo/__init__.lua"]}
        script = Path("scripts/mp/demo.gsc")
        (self.base / script).parent.mkdir(parents=True)
        (self.base / script).write_bytes(b"main() {}\r\n")
        ui = Path("ui_scripts/mp/demo/__init__.lua")
        (self.base / ui).parent.mkdir(parents=True)
        (self.base / ui).write_bytes(b'\xef\xbb\xbferror("must not run")\r\n')
        (self.base / ui.parent / "extra.lua").write_bytes(b"return 1")
        result = self.build()
        self.assertEqual(result["assets"], 2)
        self.assertIn(["material", "xv/halo"], result["external"])
        self.assertIn(["xanim", "close"], result["external"])
        assets = self.output / "zonetool/mod"
        data = json.loads((assets / "weapons/example.json").read_text())
        self.assertEqual(data["clips"], ["idle", "close"])
        self.assertEqual(data["szInternalName"], "example")
        self.assertEqual(data["szDisplayName"], "Test model")
        self.assertEqual(json.loads((self.base / "template.json").read_text()), self.template)
        self.assertTrue((assets / "fx/vfx/glow.bin").is_file())
        self.assertEqual((self.output / script).read_bytes(), (self.base / script).read_bytes())
        self.assertEqual((self.output / ui).read_bytes(), (self.base / ui).read_bytes())
        self.assertFalse((self.output / ui.parent / "extra.lua").exists())
        self.assertEqual(json.loads((self.output / "meta.json").read_text()),
                         {"name": "Sample", "mode": "zm", "version": "1"})

    def test_invalid_override(self):
        for changes in ({"missing": 0}, {"options": {"enabled": 1}}, {"count": True},
                        {"clips": ["one"]}, {"clips": {"2": "x"}}, {"clips": {"00": "x"}},
                        {"clips": {"0": "../bad"}}, {"szInternalName": "other"},
                        {"count": 1 << 48}, {"count": 0.5}):
            self.spec["overrides"] = changes
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.build()
            self.assertFalse(self.output.exists())

    def test_invalid_references(self):
        for refs in ({"include": ["other"]}, {"image": ["../bad"]}, {"fx": "test"}):
            self.config["references"] = refs
            with self.subTest(refs=refs), self.assertRaises(ValueError):
                self.build()
            self.assertFalse(self.output.exists())

    def test_invalid_scripts(self):
        (self.base / "scripts").mkdir()
        (self.base / "scripts/a.gsc").write_bytes(b"main() {}")
        (self.base / "scripts/b.gsc").write_bytes(b"a\0b")
        for scripts in (["../a.gsc"], ["a.py"], ["a.gsc", "A.gsc"], ["b.gsc"]):
            self.config["mod"] = {"name": "Sample", "mode": "zm", "version": "1",
                                  "scripts": scripts}
            with self.subTest(scripts=scripts), self.assertRaises(ValueError):
                self.build()
            self.assertFalse(self.output.exists())

    def test_ui_script_paths(self):
        ui = self.base / "ui_scripts"
        ui.mkdir()
        (ui / "a.lua").write_bytes(b"return 1")
        mod = self.config["mod"] = {"name": "Sample", "mode": "zm", "version": "1"}
        for names in ("a.lua", [None], ["../a.lua"], ["mp/../../a.lua"], ["C:/a.lua"],
                      ["a.gsc"], ["a.lua", "A.lua"], ["nul.lua"]):
            mod["ui_scripts"] = names
            with self.subTest(names=names), self.assertRaises(ValueError):
                self.build()
            self.assertFalse(self.output.exists())
        name = "a" * 80 + "/" + "b" * 84 + ".lua"
        mod["ui_scripts"] = ["x" + name]
        with self.assertRaisesRegex(ValueError, "180 bytes"):
            self.build()
        mod["ui_scripts"] = [name]
        (ui / name).parent.mkdir()
        (ui / name).write_bytes(b"return 2")
        self.build()
        self.assertEqual((self.output / "ui_scripts" / name).read_bytes(), b"return 2")

    def test_ui_script_content_and_shared_limit(self):
        (self.base / "ui_scripts").mkdir()
        mod = self.config["mod"] = {"name": "Sample", "mode": "zm", "version": "1",
                                    "ui_scripts": ["a.lua"]}
        for data in (b" ", b"\xff", b"a\0b", b"x" * ((1 << 20) + 1)):
            (self.base / "ui_scripts/a.lua").write_bytes(data)
            with self.subTest(size=len(data)), self.assertRaises(ValueError):
                self.build()
            self.assertFalse(self.output.exists())
        mod["scripts"] = [f"{i}.gsc" for i in range(1024)]
        with self.assertRaisesRegex(ValueError, "1024 scripts"):
            self.build()
        self.assertFalse(self.output.exists())
