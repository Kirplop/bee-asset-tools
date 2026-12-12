import struct
import tempfile
import unittest
from pathlib import Path

import numpy as np

from bee_assets import cast, motion


def header(count=3, *, loop=False, flip=0, half=0, fps=30):
    return struct.pack("<3H2BH2B", 19, count, 1, int(loop), 1, fps, flip, half) + b"root\0"


def event(name, frame):
    return name.encode() + b"\0" + struct.pack("<H", frame)


class MotionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.source = Path(folder.name) / "motion"

    def test_sparse_rotation_and_byte_translation(self):
        rotation = struct.pack("<H2B6h", 2, 0, 2, 0, 0, 0, 32767, 0, 0)
        movement = struct.pack("<H2BB6f6B", 2, 0, 2, 1, -1, 1, 0, 6, 2, 3,
                               0, 255, 0, 255, 0, 255)
        self.source.write_bytes(header() + rotation + movement + b"\0")
        clip = motion.Clip(self.source)
        self.assertEqual(clip.tracks["root"][0], [0, 2])
        pos, rot = motion.samples(clip, "root")
        np.testing.assert_allclose(pos, [[-1, 3, 0], [2, 2, 1.5], [5, 1, 3]])
        np.testing.assert_allclose(rot.apply([0, 1, 0]), [[0, 1, 0], [0, 0, 1], [0, -1, 0]],
                                   atol=1e-7)

    def test_dense_half_rotation_and_constant_translation(self):
        rotation = struct.pack("<H2h", 2, 32000, -32000)
        movement = struct.pack("<H3f", 1, 1, 2, 3)
        self.source.write_bytes(header(2, flip=1, half=1) + rotation + movement + b"\0")
        clip = motion.Clip(self.source)
        keys, values, _, _ = clip.tracks["root"]
        self.assertEqual(keys, [0, 1])
        self.assertLess(values[0, 3], 0)
        self.assertGreater(values[0] @ values[1], 0)
        np.testing.assert_allclose(np.linalg.norm(values, axis=1), 1)
        np.testing.assert_allclose(motion.samples(clip, "root")[0], [[1, 2, 3], [1, 2, 3]])

    def test_long_cast_curve_and_events(self):
        movement = struct.pack("<3HB6f6H", 2, 0, 320, 0, -1, 0, 0, 8, 0, 0,
                               0, 0, 0, 65535, 0, 0)
        notes = b"\x02" + event("mark", 256) + event("late", 319)
        self.source.write_bytes(header(320, loop=True) + b"\0\0" + movement + notes)
        data = motion.convert(self.source, name="long")
        root = cast.loads(data)
        desc = cast.describe(root)["animations"][0]
        self.assertEqual(desc["notes"], [["mark", 256], ["late", 319], ["end", 320]])
        self.assertTrue(desc["loop"])
        anim = next(n for n in root.children if n.kind == b"anim")
        curve = next(n for n in anim.children if n.kind == b"curv" and n.text("kp") == "tx")
        self.assertEqual(curve.array("kb").dtype.itemsize, 2)
        np.testing.assert_array_equal(curve.array("kb"), np.arange(321))
        np.testing.assert_allclose(curve.array("kv")[[0, 160, 320]], [-1, 3, 7])

    def test_direct_conversion_with_event_map(self):
        notes = b"\x03" + event("a", 1) + event("b", 2) + event("end", 2)
        self.source.write_bytes(header() + b"\0" * 4 + notes)
        data = motion.convert(self.source, name="spin", cues={"b": "click"}, fps=24, loop=True)
        root = cast.loads(data)
        desc = cast.describe(root)["animations"][0]
        self.assertEqual(desc["name"], "spin")
        self.assertEqual(desc["fps"], 24)
        self.assertTrue(desc["loop"])
        self.assertEqual(desc["notes"], [["click", 2], ["end", 2]])
        self.assertEqual(cast.HEADER + root.encode(), data)

    def test_invalid_binary(self):
        valid = header() + b"\0" * 5
        for reason, data in {
            "version": b"\x12" + valid[1:],
            "zero fps": header(fps=0) + b"\0" * 5,
            "truncated": valid[:-1],
            "trailing bytes": valid + b"\0",
            "unterminated name": header()[:-1],
            "key order": header() + struct.pack("<H2B", 2, 2, 1),
            "key count": header() + struct.pack("<H", 4),
            "bad encoding": header() + struct.pack("<HH3B", 0, 2, 0, 2, 2),
            "nonfinite": header() + struct.pack("<HH3fB", 0, 1, 0, np.nan, 0, 0),
            "late note": valid[:-1] + b"\x01" + event("late", 3),
        }.items():
            with self.subTest(reason=reason), self.assertRaises(ValueError):
                self.source.write_bytes(data)
                motion.Clip(self.source)

    def test_invalid_options(self):
        self.source.write_bytes(header() + b"\0" * 5)
        for options in ({"fps": -1}, {"fps": np.nan}, {"fps": True}, {"fps": 1e-60}, {"loop": 1},
                        {"config": {}}, {"idle": self.source}, {"reference": self.source}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                motion.convert(self.source, name="bad", **options)
