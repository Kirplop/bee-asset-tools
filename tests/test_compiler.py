import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bee_assets import compiler


class CompilerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.exe = self.root / "fake tool.exe"
        self.exe.touch()
        self.commands = []
        self.help = b"commands:\n  buildzone   Build a zone\n  dumpasset   Export\n  listzones\n"
        self.version = b"v1.2.3"
        self.listing = "material,,wood\nxanim,sample\nimage,,b\nimage,,b\n"

    def run_tool(self, args, *, cwd, stdin, stdout, timeout, **options):
        self.assertEqual(args[:5], [str(self.exe), "-game", "s2", "-path", str(cwd)])
        self.assertEqual(stdin, subprocess.DEVNULL)
        self.assertFalse(options.get("shell"))
        self.commands.append(args[5:])
        if args[-1] in ("help", "--version"):
            self.assertLessEqual(timeout, 5)
            self.assertFalse((cwd / "zonetool").exists())
            data = self.help if args[-1] == "help" else self.version
            if data is None:
                raise subprocess.TimeoutExpired(args, timeout)
            stdout.write(data)
            return subprocess.CompletedProcess(args, 0)
        if args[-2] == "buildzone":
            (cwd / "zone").mkdir()
            (cwd / "zone/mod.ff").write_bytes(b"zone")
        elif args[-2] == "listzone":
            (cwd / "asset_listing/s2").mkdir(parents=True)
            (cwd / "asset_listing/s2/mod.zone").write_text(self.listing)
        elif args[5] == "dumpasset":
            self.assertEqual(args[6:], ["weapon", "sample", "mod"])
            folder = cwd / "dump/assets/weapons"
            folder.mkdir(parents=True)
            (folder / "sample.json").write_text(json.dumps(self.packed))
        else:
            self.assertEqual(args[5:], ["verifyzone", "mod"])
            return subprocess.CompletedProcess(args, 0, 'zone "mod" passed\n')
        return subprocess.CompletedProcess(args, 0, f"local path {cwd}")

    def probe(self, file_version=None):
        with patch.object(compiler, "_file_version", return_value=file_version), \
                patch.object(subprocess, "run", self.run_tool):
            return compiler.probe_zonetool(self.exe)

    def test_version_sources_and_commands(self):
        report = self.probe("0.0.0.748")
        self.assertEqual(report, {"version": "0.0.0.748", "version_source": "file",
                                  "capabilities": ["buildzone", "dumpasset"], "confirmed": []})
        self.assertEqual(self.commands, [["help"]])
        self.help += b"X64-ZoneTool version: 0.2.0\n"
        self.assertEqual(self.probe()["version"], "0.2.0")
        self.assertEqual(self.commands, [["help"], ["help"]])
        self.help = b"ZoneTool at C:/private/9.8.7/\n"
        report = self.probe()
        self.assertEqual((report["version"], report["version_source"]), ("1.2.3", "--version"))
        self.assertNotIn("private", json.dumps(report))

    def test_unrecognized_or_excessive_output(self):
        self.help = b"\xff" * 65536 + b"\nbuildzone\n"
        self.version = b"unknown command --version\nBuilt with library 3.1.4"
        self.assertEqual(self.probe(), {"version": None, "version_source": None,
                                       "capabilities": [], "confirmed": []})

    def test_probe_requires_local_file(self):
        with patch.object(subprocess, "run") as run:
            for path in (self.root, self.root / "missing.exe", r"\\server\share\tool.exe"):
                with self.assertRaises((OSError, ValueError)):
                    compiler.probe_zonetool(path)
            run.assert_not_called()

    def compile(self):
        (self.root / "zonetool").mkdir()
        (self.root / "zone_source").mkdir()
        (self.root / "zone_source/mod.csv").write_text("xanim,sample\nmaterial,,wood\n")
        with patch.object(subprocess, "run", self.run_tool):
            return compiler.compile_zone(self.root, "mod", self.exe)

    def test_compile_with_unavailable_help_and_version(self):
        self.help = self.version = None
        report = self.compile()
        self.assertEqual(report["confirmed"], ["buildzone", "listzone", "verifyzone"])
        self.assertEqual(report["capabilities"], report["confirmed"])
        self.assertIsNone(report["version"])
        self.assertEqual(report["external"], [["image", "b"], ["material", "wood"]])
        self.assertNotIn("local path", json.dumps(report))
        self.assertEqual((self.root / "zone/mod.ff").read_bytes(), b"zone")

    def test_packed_reservations(self):
        template = {"szInternalName": "sample", "szXAnims": {"RECHAMBER_ALT": "dial"}}
        folder = self.root / "zonetool/mod/weapons"
        folder.mkdir(parents=True)
        (folder / "sample.json").write_text(json.dumps(template))
        (self.root / "zone_source").mkdir()
        self.listing = "weapon,sample\n"
        (self.root / "zone_source/mod.csv").write_text(self.listing)
        profiles = {"sample": {}, "sample:alt": {}}
        with patch.object(subprocess, "run", self.run_tool):
            self.packed = template | {"szXAnims": {"RECHAMBER_ALT": ""}}
            with self.assertRaisesRegex(ValueError, "differs in szXAnims"):
                compiler.compile_zone(self.root, "mod", self.exe, profiles=profiles)
            self.assertFalse((self.root / "zone").exists())
            self.packed = template
            self.commands.clear()
            compiler.compile_zone(self.root, "mod", self.exe, profiles=profiles)
            self.assertEqual(self.commands.count(["dumpasset", "weapon", "sample", "mod"]), 1)

    def test_compile_checks_packed_references(self):
        self.listing = "xanim,sample\n"
        with self.assertRaisesRegex(ValueError, "missing"):
            self.compile()
        self.assertFalse((self.root / "zone").exists())
