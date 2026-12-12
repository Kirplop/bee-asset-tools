import json
import unittest
from pathlib import Path
from struct import pack, pack_into, unpack_from
from tempfile import TemporaryDirectory

from bee_assets import cli, effects, project


SPRITE = {"material": "halo", "color": [1, 1, 0], "size": [3, 8], "opacity": [1, 0], "lifetime": 200}


def dump_element(typ, visual, count=1, *, child=None):
    """A synthetic one-element S2 dump with non-canonical pointer values."""
    def array(length):
        return pack("<BBI", 8, 1, length)

    size = 72 + 360 + 296 + 240 + 1
    header, elem = bytearray(72), bytearray(360)
    pack_into("<Q", header, 0, 123)
    pack_into("<Q", header, 64, 456)
    pack_into("<I", header, 24, 1)
    pack_into("<I", elem, 8, 1)
    pack_into("<I", elem, 52, 200)
    pack_into("<5B", elem, 188, typ, 3, count, 1, 1)
    for offset in (200, 208, 352):
        pack_into("<Q", elem, offset, 789)
    extended = b"\x08\0"
    if typ == 12:
        pack_into("<Q", elem, 288, 789)
        extended = array(1) + pack("<24xQ", 456) + b"\x06\x01\0"
        size += 33
    else:
        pack_into("<Q", elem, 216, 789)
        if count > 1:
            visual = array(count) + pack("<Q", 345) * count + visual
            size += count * 8
    on_death = b"\x06\0"
    if child:
        on_death = b"\x06\x01" + child.encode() + b"\0"
        pack_into("<Q", elem, 256, 123)
        size += len(child) + 1
    pack_into("<I", header, 12, size)
    return (array(1) + header + b"\x06\x01src\0" + array(1) + elem
            + array(296) + bytes(296) + array(240) + bytes(240) + visual
            + b"\x06\0" + on_death + b"\x06\0" + extended + b"\x06\x01\0")


class FXTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.path = self.base / "source.bin"

    def test_looping_group_and_atlas(self):
        animated = dict(SPRITE, material="spark", flat=True, interval=125, atlas=[4, 2])
        data, materials = effects.encode("glow", [SPRITE, animated])
        self.assertEqual(materials, {"spark", "halo"})
        self.assertEqual(unpack_from("<4i", data, 6 + 16), (0x7fffffff, 1, 1, 0))
        first = data.index(b"glow\0") + 5 + 6
        self.assertEqual(unpack_from("<2i", data, first + 8), (125, 0x7fffffff))
        self.assertEqual(unpack_from("<6Bh", data, first + 180), (4, 0, 0, 1, 2, 1, 8))
        self.assertEqual(unpack_from("<2i", data, first + 360 + 8), (1, 0))
        self.assertLess(data.index(b"spark\0"), data.index(b"halo\0"))
        self.path.write_bytes(data)
        self.assertEqual(cli.inspect(self.path)["elements"], ["oriented", "billboard"])
        self.assertEqual(effects.prepare(self.base, "glow", self.path.name)[0], data)

    def test_invalid_loop_and_atlas(self):
        for key, values in (("interval", [0, -1, 120001, 1.5, True, None]),
                            ("atlas", [[2], [0, 1], [2, 3], [32, 16], [1, 2.0], [True, 2]])):
            for value in values:
                with self.subTest(value=value), self.assertRaisesRegex(ValueError, key):
                    effects.encode("glow", [SPRITE | {key: value}])

    def test_import_renames_normalizes_and_resolves_aliases(self):
        # Entry 6 is the first model, after header, name, elements, two samples and visuals.
        visual = b"\x07\x01confetti\0" + pack("<BII", 9, 6, 0)
        source = dump_element(11, visual, 2, child="vfx/end")
        self.path.write_bytes(source)
        data, deps = effects.prepare(self.base, "vfx/new", {"source": self.path.name})
        self.assertEqual(self.path.read_bytes(), source)
        self.assertEqual(deps, {("xmodel", "confetti"), ("fx", "vfx/end")})
        self.assertEqual(unpack_from("<Q", data, 6)[0], 1)
        self.assertNotIn(pack("<Q", 789), data)
        self.assertIn(pack("<QQ", 1, 1) + visual, data)
        self.path.write_bytes(data)
        self.assertEqual(effects.inspect(self.path)["name"], "vfx/new")

    def test_mixed_project_and_cycle(self):
        self.path.write_bytes(dump_element(17, b"\x06\x01child\0"))
        (self.base / "bell.bin").write_bytes(dump_element(14, b"\x06\x01chime\0"))
        (self.base / "light.bin").write_bytes(dump_element(12, b""))
        manifest = self.base / "project.json"
        entries = {"parent": self.path.name, "bell": "bell.bin", "light": "light.bin", "child": [SPRITE]}
        manifest.write_text(json.dumps({"effects": entries}))
        report = project.build(manifest, self.base / "out")
        self.assertEqual(report["external"], [["material", "halo"], ["sound", "chime"]])
        rows = (self.base / "out/zone_source/mod.csv").read_text().splitlines()
        self.assertLess(rows.index("fx,child"), rows.index("fx,parent"))
        entries["child"] = "back.bin"
        (self.base / "back.bin").write_bytes(dump_element(17, b"\x06\x01parent\0"))
        manifest.write_text(json.dumps({"effects": entries}))
        with self.assertRaisesRegex(ValueError, "Circular effect"):
            project.build(manifest)
        with self.assertRaisesRegex(ValueError, "Self-referencing"):
            effects.prepare(self.base, "CHILD", self.path.name)

    def test_invalid_records(self):
        valid = dump_element(4, b"\x07\x01halo\0")
        self.path.write_bytes(valid)
        self.assertEqual(effects.inspect(self.path)["elements"], ["line"])
        elem = 6 + 72 + 6 + 6
        for offset, change in [(0, b"\x09"), (18, pack("<i", 500)), (30, pack("<i", -1)),
                               (30, pack("<i", 256)), (elem + 188, b"\x05"), (elem + 190, b"\0"),
                               (elem + 191, b"\xff"), (elem + 216, bytes(8)), (elem + 288, b"\1"),
                               (elem + 362, pack("<I", 0xffffffff)), (elem + 366, pack("<f", float("nan")))]:
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                self.path.write_bytes(valid[:offset] + change + valid[offset + len(change):])
                effects.inspect(self.path)
        for invalid in (valid[:-1], valid + b"\0", valid.replace(b"halo", b"../a"),
                        dump_element(11, b"\x07\x01x\0" + pack("<BII", 9, 6, 1), 2),
                        dump_element(11, pack("<BII", 9, 1, 0)),
                        dump_element(11, pack("<BII", 9, 99, 0))):
            self.path.write_bytes(invalid)
            with self.assertRaises(ValueError):
                effects.inspect(self.path)

    def test_input_boundaries(self):
        for spec in ("../outside.bin", {"source": self.path.name, "extra": 0}, {}):
            with self.assertRaises(ValueError):
                effects.prepare(self.base, "test", spec)
        with self.path.open("wb") as stream:
            stream.truncate((16 << 20) + 1)
        with self.assertRaisesRegex(ValueError, "exceeds"):
            effects.inspect(self.path)
