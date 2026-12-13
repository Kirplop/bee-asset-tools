import json
import struct
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

from bee_assets import project, sound


class SoundTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.out = self.base / "out"
        self.out.mkdir()
        self.source = np.array([[-32768, 32767], [-45, 47], [0, 0]], dtype=np.int16)
        wavfile.write(self.base / "chime.wav", 48000, self.source)
        self.template = {"aliases": [{
            "flags": 128,
            "secondaryAliasName": "donor",
            "chainAliasName": "donor_chain",
            "volumeFalloffCurve": "$default",
            "subtitle": "unused",
            "speakerMap": {"name": "stereo"},
        }]}
        self.alias = {"template": "tone.json", "samples": ["chime"]}
        self.manifest = {"samples": {"chime": "chime.wav"}, "aliases": {"tone": self.alias}}

    def build(self):
        (self.base / "tone.json").write_text(json.dumps(self.template))
        source = self.base / "manifest.json"
        source.write_text(json.dumps(self.manifest))
        return sound.build(source, self.out)

    def test_pcm_and_alias_graph(self):
        self.alias.update(mode="2d", loop=False, volume_db=[-6, 0], pitch_cents=1200,
                          secondary="bass", samples=["chime", "chime", {"sample": "chime", "context": "room"}])
        self.manifest["aliases"]["bass"] = {"template": "tone.json", "samples": ["chime"]}
        self.assertEqual(self.build(), {"aliases": 2, "samples": 1, "zone": "zone.csv"})
        path = self.out / "loaded_sound/chime.wav"
        self.assertEqual(sound.inspect(path)["frames"], 3)
        self.assertEqual(sound.inspect(path)["channels"], 2)
        np.testing.assert_array_equal(wavfile.read(path)[1], self.source)
        zone = (self.out / "zone.csv").read_text().splitlines()
        self.assertEqual(zone, ["sndcontext,,room", "sndcurve,,$default", "loaded_sound,chime",
                                "sound,bass", "sound,tone"])
        data = json.loads((self.out / "sounds/tone.json").read_text())
        self.assertEqual(data["contextList"], [{"aliasOffset": 0, "count": 2}, {"aliasOffset": 2, "count": 1}])
        self.assertEqual([r["sequence"] for r in data["aliases"]], [1, 2, 3])
        row = data["aliases"][0]
        self.assertAlmostEqual(row["volMin"], 10 ** (-6/20))
        self.assertEqual(row["pitchMax"], 2)
        self.assertEqual(row["speakerMap"], {"name": "stereo"})
        self.assertIsNone(row["chainAliasName"])
        self.assertIsNone(row["subtitle"])
        self.assertEqual(row["secondaryAliasName"], "bass")
        self.assertEqual(row["soundFile"]["loadedSound"], "chime")
        self.assertIsNone(json.loads((self.out / "sounds/bass.json").read_text())["aliases"][0]["secondaryAliasName"])

    def test_project_matches_sound_fragment(self):
        self.build()
        manifest = self.base / "project.json"
        manifest.write_text(json.dumps({"sounds": "manifest.json"}))
        dest = self.base / "project"
        report = project.build(manifest, dest)
        self.assertEqual(report["external"], [["sndcurve", "$default"]])
        self.assertEqual((dest / "zone_source/mod.csv").read_bytes(), (self.out / "zone.csv").read_bytes())
        for name in ("sounds/tone.json", "loaded_sound/chime.wav"):
            self.assertEqual((dest / "zonetool/mod" / name).read_bytes(), (self.out / name).read_bytes())

    def test_resample_only(self):
        wavfile.write(self.base / "sine.wav", 44100, np.sin(np.arange(4410) * 0.1).astype("float32"))
        self.manifest = {"samples": {"lead": "sine.wav"}}
        self.assertEqual(self.build()["aliases"], 0)
        rate, data = wavfile.read(self.out / "loaded_sound/lead.wav")
        self.assertEqual((rate, data.shape, data.dtype), (48000, (4800,), np.int16))
        self.assertGreater(np.max(data), 30000)

    def test_looping_spatial_layers(self):
        self.template["aliases"][0]["flags"] = 1
        self.alias.update(mode="3d", distance=[0, 100], loop=True, polyphony=4, falloff="test_curve")
        wavfile.write(self.base / "tick.wav", 48000, np.array([32000, 80, -160], dtype="int16"))
        self.manifest["samples"]["chime"] = {
            "fps": 24,
            "layers": [
                {"file": "chime.wav"},
                {"file": "tick.wav", "frame": 2},
                {"file": "tick.wav", "frame": 2, "gain_db": -6},
            ],
        }
        self.build()
        _, mix = wavfile.read(self.out / "loaded_sound/chime.wav")
        self.assertEqual(mix.shape, (4003,))
        self.assertTrue(np.all(mix[3:4000] == 0))
        np.testing.assert_array_equal(mix[4000:], [32767, 82, -164])
        row = json.loads((self.out / "sounds/tone.json").read_text())["aliases"][0]
        self.assertEqual((row["distMax"], row["length"], row["flags"]), (100, 83, 1))
        self.assertEqual((row["polyCount"], row["volumeFalloffCurve"]), (4, "test_curve"))

    def test_validation_leaves_output_empty(self):
        for fields in ({"loop": True}, {"mode": "3d"}, {"distance": [50, 150]},
                       {"polyphony": 0}, {"polyphony": 256}, {"polyphony": True}, {"falloff": "x"},
                       {"samples": ["missing"]}, {"samples": []}, {"secondary": "absent"},
                       {"secondary": "tone"}, {"pitch_cents": [5, 0]}, {"volume_db": "1"},
                       {"volume": 12}, {"samples": [{"sample": "chime", "context": "room"}]},
                       {"samples": ["chime", {"sample": "chime", "context": "room"}, "chime"]}):
            self.manifest["aliases"]["tone"] = {**self.alias, **fields}
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.build()
            self.assertEqual(list(self.out.iterdir()), [])

    def test_invalid_names_and_output(self):
        for name in ("../escape", "x\\y", "CON", "lpt4", "a:b", "a,b", "CHIME"):
            self.manifest["samples"] = {"chime": "chime.wav", name: "chime.wav"}
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.build()
        (self.out / "existing").write_text("keep")
        with self.assertRaisesRegex(ValueError, "empty directory"):
            self.build()
        self.assertEqual((self.out / "existing").read_text(), "keep")

    def test_malformed_input(self):
        (self.base / "bad.wav").write_bytes(b"NOPE")
        (self.base / "short.wav").write_bytes((self.base / "chime.wav").read_bytes()[:-4])
        (self.base / "broken.wav").write_bytes(b"RIFF")
        wavfile.write(self.base / "nan.wav", 48000, np.array([np.nan], dtype="float32"))
        wavfile.write(self.base / "many.wav", 48000, np.zeros((48, 3), dtype="int16"))
        for path in ("missing.wav", "bad.wav", "nan.wav", "many.wav", "short.wav", "broken.wav"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                sound.inspect(self.base / path)
        config = self.base / "bad.json"
        config.write_text('{"samples": {}, "samples": {}}')
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            sound.build(config, self.out)

    def test_wav_header_checked_before_decode(self):
        source = self.base / "chime.wav"
        raw = source.read_bytes()
        for offset, fmt, value in ((4, "I", 0xffffffff), (16, "I", 0xffffffff),
                                   (20, "H", 2), (22, "H", 0), (24, "I", 0),
                                   (28, "I", 0), (32, "H", 1), (34, "H", 12),
                                   (40, "I", 0xffffffff), (40, "I", 6)):
            damaged = bytearray(raw)
            struct.pack_into("<" + fmt, damaged, offset, value)
            source.write_bytes(damaged)
            with self.subTest(offset=offset), patch.object(sound.np, "frombuffer") as decode:
                with self.assertRaises(ValueError):
                    sound.inspect(source)
                decode.assert_not_called()
        wavfile.write(source, 47999, self.source)
        with patch.object(sound, "resample_poly") as resample:
            with self.assertRaisesRegex(ValueError, "ratio"):
                self.build()
            resample.assert_not_called()

    def test_24_bit_extensible_pcm(self):
        pcm = bytes.fromhex("000080 ffff7f 000000")
        subtype = bytes.fromhex("01000000 00001000 800000aa 00389b71")
        fmt = struct.pack("<HHIIHHHHI", 0xfffe, 1, 48000, 144000, 3, 24, 22, 24, 4) + subtype
        chunks = b"fmt " + struct.pack("<I", len(fmt)) + fmt
        chunks += b"data" + struct.pack("<I", len(pcm)) + pcm + b"\0"
        (self.base / "chime.wav").write_bytes(b"RIFF" + struct.pack("<I", 4 + len(chunks)) + b"WAVE" + chunks)
        self.build()
        _, data = wavfile.read(self.out / "loaded_sound/chime.wav")
        np.testing.assert_array_equal(data, [-32767, 32767, 0])

    def test_resource_limits(self):
        for manifest in (
            {"samples": {str(i): "chime.wav" for i in range(1025)}},
            {"samples": {"a": {"layers": [{"file": "chime.wav"}] * 129}}},
            {"samples": {"a": {"layers": [{"file": "chime.wav", "frame": 3600}]}}},
            {"samples": {"a": "chime.wav"}, "aliases": {str(i): self.alias for i in range(1025)}},
            {"samples": {"a": "chime.wav"},
             "aliases": {str(i): {"samples": ["a"] * 255} for i in range(33)}},
        ):
            self.manifest = manifest
            with self.assertRaises(ValueError):
                self.build()
            self.assertEqual(list(self.out.iterdir()), [])
        with patch.object(sound, "_MAX_VALUES", 4), patch.object(sound.np, "frombuffer") as decode:
            with self.assertRaisesRegex(ValueError, "sample values"):
                sound.inspect(self.base / "chime.wav")
            decode.assert_not_called()

    def test_invalid_references(self):
        for key, value in (("volumeFalloffCurve", "../escape"), ("lpfCurve", "aux"),
                           ("parameterModifiers", ["bad,path"]), ("speakerMap", {"name": "/abs"})):
            with self.subTest(key=key), patch.dict(self.template["aliases"][0], {key: value}):
                with self.assertRaises(ValueError):
                    self.build()
        self.alias["samples"] = ["chime", {"sample": "chime", "context": "../escape"}]
        with self.assertRaises(ValueError):
            self.build()
