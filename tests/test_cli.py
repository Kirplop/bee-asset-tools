import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import bee_assets
from bee_assets import cli, demo, effects, project, tracks


class StartupTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def invoke(self, *args, status=0):
        package = Path(bee_assets.__file__).resolve().parents[1]
        result = subprocess.run(
            [sys.executable, "-B", "-S", "-X", "utf8", "-m", "bee_assets", *args],
            cwd=self.root, env=dict(os.environ, PYTHONPATH=str(package)),
            capture_output=True, encoding="utf-8", timeout=15,
        )
        self.assertEqual(result.returncode, status, result.stderr)
        return result

    def test_help_and_version_without_site_packages(self):
        help_text = self.invoke("--help").stdout
        for command in ("demo", "inspect", "model", "anim", "sounds", "sources", "build", "probe"):
            self.assertIn(command, help_text)
        self.assertEqual(self.invoke("--version").stdout.strip(), f"bee-assets {bee_assets.__version__}")

    def test_template_and_effect_without_site_packages(self):
        template = {"szInternalName": "demo", "szXAnims": dict.fromkeys(tracks.SLOTS, "")}
        (self.root / "base.json").write_text(json.dumps(template))
        self.assertEqual(json.loads(self.invoke("inspect", "base.json").stdout), tracks.inspect(template))
        sprite = {"material": "halo", "color": [1, 1, 1], "size": [4, 8], "opacity": [1, 0], "lifetime": 250}
        (self.root / "halo.bin").write_bytes(effects.encode("glow", [sprite])[0])
        self.assertEqual(json.loads(self.invoke("inspect", "halo.bin").stdout)["elements"], ["billboard"])

    def test_probe_error_without_site_packages(self):
        result = self.invoke("probe", "--zonetool", "missing.exe", status=1)
        self.assertEqual(result.stdout, "")
        self.assertIn("bee-assets:", result.stderr)
        self.assertNotIn("Traceback", result.stderr)


class ConversionTests(unittest.TestCase):
    def test_standalone_matches_project(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        demo.create(root)
        (root / "materials.json").write_text('{"$default": "demo/panel"}')
        (root / "cues.json").write_text('{"apex": "peak"}')
        manifest = root / "project.json"
        manifest.write_text(json.dumps({
            "models": {"panel": {"source": "triangle.glb", "materials": "materials.json", "scale": 2}},
            "animation_defaults": {"fps": 60, "loop": False},
            "animations": {"jump": {"source": "bob.xanim", "cues": "cues.json", "loop": True}},
        }))
        model, clip = root / "panel.cast", root / "jump.cast"
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["model", str(root / "triangle.glb"), str(model),
                                       "--materials", str(root / "materials.json"), "--scale", "2"]), 0)
            self.assertEqual(cli.main(["anim", str(root / "bob.xanim"), str(clip),
                                       "--cues", str(root / "cues.json"), "--fps", "60", "--loop"]), 0)
        project.build(manifest, root / "build")
        assets = root / "build/zonetool/mod"
        self.assertEqual(model.read_bytes(), (assets / "xmodel/panel.cast").read_bytes())
        self.assertEqual(clip.read_bytes(), (assets / "xanim/jump.cast").read_bytes())
        self.assertEqual(cli.inspect(model)["models"][0]["materials"], ["demo/panel"])
        anim = cli.inspect(clip)["animations"][0]
        self.assertEqual((anim["fps"], anim["loop"], anim["notes"][0]), (60, True, ["peak", 15]))
