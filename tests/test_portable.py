import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from bee_assets import cli, demo


class PortableTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        self.source = root / "sample"
        self.source.mkdir()
        demo.create(self.source)
        self.manifest = self.source / "project.json"
        self.output = root / "copy"

    def invoke(self, *args, status=0):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(map(str, args)))
        self.assertEqual(code, status, err.getvalue())
        if status:
            self.assertNotIn("Traceback", err.getvalue())
            return err.getvalue()
        return json.loads(out.getvalue())

    def test_preview_and_rebuild(self):
        names = {"project.json", "triangle.glb", "bob.xanim", "sounds.json", "tone.wav"}
        (self.source / "notes.txt").write_text("private")
        lock = self.invoke("sources", self.manifest)
        self.assertEqual({p.name for p in self.source.iterdir()}, names | {"notes.txt"})
        self.assertEqual(lock["manifest"], "project.json")
        self.assertEqual(lock["external"], [["material", "$default"]])
        self.assertEqual(set(lock["files"]), names)
        self.assertEqual(self.invoke("sources", self.manifest, self.output), lock)
        self.assertEqual(json.loads((self.output / "project.lock.json").read_text()), lock)
        self.assertTrue((self.output / ".gitattributes").is_file())
        self.assertFalse((self.output / "notes.txt").exists())
        for name, entry in lock["files"].items():
            data = (self.source / name).read_bytes()
            self.assertEqual((self.output / name).read_bytes(), data)
            self.assertEqual(entry["sha256"], hashlib.sha256(data).hexdigest())
            self.assertEqual(entry["bytes"], len(data))
        report = self.invoke("build", self.output / "project.json", "--locked", "--check")
        self.assertEqual(report["assets"], 3)

    def test_local_inputs(self):
        names = ("tone.wav", "triangle.glb")
        lock = self.invoke("sources", self.manifest, self.output, "--local", names[0], "--local", names[1])
        ignore = (self.output / ".gitignore").read_text()
        args = ("build", self.output / "project.json", "--locked", "--check")
        self.assertIn("tone.wav", self.invoke(*args, status=1))
        for name in names:
            self.assertTrue(lock["files"][name]["local"])
            self.assertIn(name, ignore)
            self.assertFalse((self.output / name).exists())
            (self.output / name).write_bytes((self.source / name).read_bytes())
        self.invoke(*args)
        copied = self.output.parent / "second"
        self.invoke("sources", self.output / "project.json", copied)
        self.assertFalse(any((copied / name).exists() for name in names))

    def test_invalid_exclusions(self):
        for name in ("not-used.wav", "project.json"):
            self.invoke("sources", self.manifest, self.output, "--local", name, status=1)
            self.assertFalse(self.output.exists())

    def test_lock_cannot_exclude_manifest(self):
        lock = self.invoke("sources", self.manifest, self.output)
        lock["files"]["project.json"]["local"] = True
        (self.output / "project.lock.json").write_text(json.dumps(lock))
        manifest = self.output / "project.json"
        for args in (("sources", manifest), ("build", manifest, "--locked", "--check")):
            self.assertIn("manifest must be included", self.invoke(*args, status=1))

    def test_scripts_only(self):
        (self.source / "scripts").mkdir()
        (self.source / "scripts/demo.gsc").write_text("main() {}")
        mod = {"name": "Sample", "version": "1", "mode": "zm", "scripts": ["demo.gsc"]}
        self.manifest.write_text(json.dumps({"mod": mod}))
        lock = self.invoke("sources", self.manifest, self.output)
        self.assertEqual(set(lock["files"]), {"project.json", "scripts/demo.gsc"})
        with patch("bee_assets.compiler.compile_zone") as compile_zone:
            self.invoke("build", self.output / "project.json", "--locked", "--check", "--zonetool", "tool.exe")
            compile_zone.assert_not_called()

    def test_unsafe_paths(self):
        for value in ("../sample/sounds.json", ".git/config", "sub\\sounds.json"):
            path = self.source / value
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.is_file():
                path.write_bytes((self.source / "sounds.json").read_bytes())
            self.manifest.write_text(json.dumps({"sounds": value}))
            self.invoke("sources", self.manifest, self.output, status=1)
            self.assertFalse(self.output.exists())

    def test_lock_cannot_inject_inputs(self):
        self.invoke("sources", self.manifest, self.output)
        path = self.output / "project.lock.json"
        lock = json.loads(path.read_bytes())
        lock["files"]["../unknown"] = lock["files"]["tone.wav"]
        path.write_text(json.dumps(lock))
        err = self.invoke("build", self.output / "project.json", "--locked", "--check", status=1)
        self.assertIn("Source list differs", err)

    def test_nested_project(self):
        manifest = self.source / "work/project.json"
        manifest.parent.mkdir()
        manifest.write_text('{"sounds":"../sounds.json","models":"../models.json"}')
        (self.source / "models.json").write_text('{"demo":"../triangle.glb"}')
        lock = self.invoke("sources", manifest, self.output, "--input-root", self.source)
        self.assertEqual(lock["manifest"], "work/project.json")
        expected = {"work/project.json", "models.json", "triangle.glb", "sounds.json", "tone.wav"}
        self.assertEqual(set(lock["files"]), expected)
        self.invoke("build", self.output / lock["manifest"], "--locked", "--check", "--input-root", self.output)

    def test_nested_sound_reports_the_checkout_path(self):
        audio = self.source / "audio"
        audio.mkdir()
        (self.source / "tone.wav").rename(audio / "tone.wav")
        (self.source / "sounds.json").rename(audio / "sounds.json")
        self.manifest.write_text('{"sounds":"audio/sounds.json"}')
        name = "audio/tone.wav"
        self.invoke("sources", self.manifest, self.output, "--local", name)
        error = self.invoke("build", self.output / "project.json", "--locked", "--check", status=1)
        self.assertIn(name, error)

    def test_local_file_protection_survives_root_change(self):
        self.invoke("sources", self.manifest, self.output, "--input-root", self.source.parent,
                    "--local", "sample/tone.wav")
        nested = self.output / "sample"
        (nested / "tone.wav").write_bytes((self.source / "tone.wav").read_bytes())
        self.assertIn("--input-root", self.invoke("sources", nested / "project.json", status=1))
        path = nested / "project.lock.json"
        lock = json.loads(path.read_bytes())
        lock["files"]["sample/tone.wav"]["local"] = "yes"
        path.write_text(json.dumps(lock))
        self.invoke("sources", nested / "project.json", "--input-root", self.output, status=1)

    def test_overridden_default_still_has_to_be_portable(self):
        config = json.loads(self.manifest.read_bytes())
        config["animation_defaults"] = {"cues": str(self.source / "unused.json")}
        self.manifest.write_text(json.dumps(config))
        self.invoke("sources", self.manifest, self.output, status=1)
        self.assertFalse(self.output.exists())

    def test_absolute_input_under_root(self):
        self.manifest.write_text(json.dumps({"sounds": str(self.source / "sounds.json")}))
        self.invoke("sources", self.manifest, self.output, "--input-root", self.source, status=1)
        self.assertFalse(self.output.exists())
        self.invoke("build", self.manifest, "--check")

    def test_changed_source_fails_before_compilation(self):
        self.invoke("sources", self.manifest, self.output)
        path = self.output / "sounds.json"
        path.write_bytes(path.read_bytes().replace(b"demo_tone", b"test_tone"))
        manifest = self.output / "project.json"
        self.invoke("build", manifest, "--locked", "--check", status=1)
        with patch("bee_assets.compiler.compile_zone") as compile_zone:
            self.invoke("build", manifest, "--locked", "--check", "--zonetool", "tool.exe", status=1)
            compile_zone.assert_not_called()
        self.invoke("build", manifest, "--check")
