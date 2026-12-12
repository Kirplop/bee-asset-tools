import struct
import unittest

from bee_assets.effects import encode


class EffectTests(unittest.TestCase):
    def setUp(self):
        self.sprite = {"material": "xv/halo", "color": [0.5, 1, 0.25],
                       "size": [4, 8], "opacity": [1, 0], "lifetime": 250}

    def test_layout(self):
        spec = dict(self.sprite, flat=True, delay=21, intensity=3, position=[2, -3, 1])
        data, materials = encode("vfx/glow", [spec])
        self.assertEqual(materials, {"xv/halo"})
        self.assertEqual(struct.unpack_from("<BBI", data), (8, 1, 1))
        self.assertEqual(struct.unpack_from("<I", data, 6 + 12)[0], 72 + 360 + 296 + 240 + 1)
        self.assertEqual(struct.unpack_from("<I", data, 6 + 24)[0], 1)
        offset = 6 + 72
        name = b"\x06\x01vfx/glow\0"
        self.assertEqual(data[offset:offset + len(name)], name)
        offset += len(name)
        self.assertEqual(struct.unpack_from("<BBI", data, offset), (8, 1, 1))
        offset += 6
        self.assertEqual(struct.unpack_from("<i4xi", data, offset + 44), (21, 250))
        self.assertEqual(struct.unpack_from("<6f", data, offset + 60), (2, 0, -3, 0, 1, 0))
        self.assertEqual(data[offset + 188:offset + 193], bytes([1, 3, 1, 1, 1]))
        offset += 360
        self.assertEqual(struct.unpack_from("<BBI", data, offset), (8, 1, 296))
        offset += 6 + 296
        self.assertEqual(struct.unpack_from("<BBI", data, offset), (8, 1, 240))
        offset += 6
        self.assertEqual(struct.unpack_from("<7f", data, offset), (0.5, 1, 0.25, 1, 1.5, 3, 0.75))
        self.assertEqual(struct.unpack_from("<2f", data, offset + 36), (4, 4))
        self.assertEqual(struct.unpack_from("<f", data, offset + 120 + 12), (0,))
        self.assertEqual(struct.unpack_from("<2f", data, offset + 120 + 36), (8, 8))
        self.assertEqual(data[offset + 240:], b"\x07\x01xv/halo\0" + b"\x06\0" * 3 + b"\x08\0\x06\x01\0")

    def test_multiple_sprites(self):
        wide = dict(self.sprite, material="xv/rim", size=[5] * 256, opacity=[1] * 256)
        data, materials = encode("vfx/glow", [self.sprite, wide, self.sprite])
        self.assertEqual(materials, {"xv/halo", "xv/rim"})
        self.assertEqual(struct.unpack_from("<I", data, 30)[0], 3)
        first = data.index(b"vfx/glow\0") + 9 + 6
        self.assertEqual(data[first + 360 + 192], 255)
        self.assertEqual(data.count(b"xv/halo\0"), 2)
        self.assertLess(data.index(b"xv/halo\0"), data.index(b"xv/rim\0"))

    def test_invalid_properties(self):
        bad = [
            {"color": [1, 0]}, {"color": [0, 1, float("nan")]}, {"size": [1]},
            {"size": [1, 2, 3]}, {"size": [4, -2]}, {"opacity": [2, 0]},
            {"size": [1] * 257, "opacity": [1] * 257}, {"intensity": float("inf")},
            {"intensity": True}, {"lifetime": 0}, {"lifetime": 3.5}, {"delay": -5},
            {"position": [0, 0, 1e9]}, {"flat": 1}, {"material": "../bad"},
            {"material": "xv/test\0end"}, {"unknown": 1},
        ]
        for fields in bad:
            with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, "sprite 1"):
                encode("vfx/glow", [self.sprite, self.sprite | fields])

    def test_invalid_effects(self):
        for invalid in ("../path", "nul", "vfx//bad", "/bad", "a:b", "vfx,other"):
            with self.subTest(name=invalid), self.assertRaises(ValueError):
                encode(invalid, [self.sprite])
        for value in ([], {}, [self.sprite] * 256, [None]):
            with self.assertRaises(ValueError):
                encode("vfx/glow", value)
