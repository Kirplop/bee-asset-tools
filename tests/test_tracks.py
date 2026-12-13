import json
import tempfile
import unittest
from pathlib import Path

from bee_assets import demo, project, tracks


def definition():
    return {"szInternalName": "base", "szXAnims": dict.fromkeys(tracks.SLOTS, ""),
            "boltAction": False, "rechamberWhileAds": False, "segmentedReload": False,
            "multipleReload": False, "useFastReloadAnims": False}


class TrackTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.output = self.root / "output"
        self.data = definition()
        self.spec = {"template": "base.json", "animationTracks": {"dial": "turn"}}
        self.manifest = {"mod": {"name": "Sample", "version": "1", "mode": "zm"},
                         "references": {"xanim": ["turn", "spin", "sweep"]},
                         "weapons": {"sample": self.spec}}

    def build(self, check=False):
        (self.root / "base.json").write_text(json.dumps(self.data))
        path = self.root / "project.json"
        path.write_text(json.dumps(self.manifest))
        return project.build(path, None if check else self.output)["viewmodelAnimations"]

    def reject(self, message):
        with self.assertRaisesRegex(ValueError, message):
            self.build()
        self.assertFalse(self.output.exists())

    def test_pin_first_then_stable_labels(self):
        demo.create(self.root)
        self.manifest["animations"] = {"turn": "bob.xanim"}
        self.manifest["references"]["xanim"].remove("turn")
        self.data["szXAnims"]["IDLE"] = "rest"
        self.spec.update(idle="rest", trackMode="both")
        requested = {"dial": "turn", "gear": {"slot": "RECHAMBER_ALT", "clip": "spin"},
                     "arrow": "sweep"}
        self.spec["animationTracks"] = requested
        dry = self.build(check=True)
        self.assertFalse(self.output.exists())
        self.spec["animationTracks"] = dict(reversed(requested.items()))
        report = self.build()
        self.assertEqual(report, dry)
        self.assertEqual(report["sample"], report["sample:alt"])
        expected = {"RECHAMBER_ALT": "spin", "RELOAD_START_ALT": "sweep", "HYBRID_SIGHT_ON": "turn"}
        self.assertEqual(report["sample"], {"idle": "rest", "reservations": expected})
        meta = json.loads((self.output / "meta.json").read_text())
        self.assertEqual(meta["viewmodelAnimations"], report)
        data = json.loads((self.output / "zonetool/mod/weapons/sample.json").read_text())
        self.assertEqual(data["szXAnims"], self.data["szXAnims"] | expected)
        self.assertEqual(json.loads((self.root / "base.json").read_text()), self.data)

    def test_full_capacity_and_protected_nodes(self):
        self.assertEqual(len(set(tracks.SLOTS)), 188)
        allowed = {7, 8, 48, 49, 63, *range(91, 98), *range(99, 106)}
        for index, slot in enumerate(tracks.SLOTS):
            with self.subTest(index=index):
                self.spec["animationTracks"] = {"dial": {"clip": "turn", "slot": slot}}
                if index in allowed:
                    self.assertEqual(self.build(True)["sample"]["reservations"], {slot: "turn"})
                else:
                    self.reject("Cannot reserve")
        clips = [f"clip_{i}" for i in range(19)]
        self.manifest["references"]["xanim"] = clips
        self.spec["animationTracks"] = dict(zip(clips, clips))
        result = self.build(True)["sample"]["reservations"]
        self.assertEqual(set(result), {tracks.SLOTS[i] for i in allowed})
        self.spec["animationTracks"]["extra"] = "extra"
        self.reject("1 to 19")

    def test_skip_both_original_and_patched_bindings(self):
        self.data["szXAnims"]["RECHAMBER_ALT"] = "native"
        self.spec["overrides"] = {"szXAnims": {"RECHAMBER_ALT": "", "RELOAD_END": "last"}}
        self.assertEqual(self.build()["sample"]["reservations"], {"HYBRID_SIGHT_ON": "turn"})

    def test_hand_and_attachment_conflicts_ignore_key_order(self):
        self.data["szXAnims"] = dict(reversed(self.data["szXAnims"].items()))
        for hand in ("szXAnimsLeftHanded", "szXAnimsRightHanded"):
            self.data[hand] = self.data["szXAnims"].copy()
            self.data[hand]["RECHAMBER"] = "native"
            for field in ("overrideAnim", "altmodeAnim"):
                row = {"animTreeType": 25, "overrideAnim": "", "altmodeAnim": "", field: "native"}
                self.data["animOverrides"] = [row]
                result = self.build(True)["sample"]["reservations"]
                self.assertEqual(result, {"HYBRID_SIGHT_ON": "turn"})
            del self.data[hand]

    def test_multi_reload_guards(self):
        self.spec["animationTracks"] = {"dial": {"clip": "turn", "slot": "RELOAD_MULTIPLE_FAST_8"}}
        for i in (24, 25, *range(90, 106)):
            self.data["animOverrides"] = [{"animTreeType": i, "overrideAnim": "", "altmodeAnim": "a"}]
            self.reject(tracks.SLOTS[i])
        for field in ("multipleReload", "segmentedReload", "useFastReloadAnims", "reloadOverrides"):
            self.data = definition()
            self.data[field] = [{}] if field == "reloadOverrides" else True
            self.reject(field)
        self.data = definition()
        self.spec["overrides"] = {"multipleReload": True}
        self.reject("multipleReload")

    def test_release_and_idle(self):
        self.spec["trackMode"] = "alternate"
        self.spec["animationTracks"] = {"dial": {"clip": "turn", "slot": "ADS_RECHAMBER"}}
        self.manifest["mod"]["sustainedFire"] = {"aimedRelease": ["sample:alt"]}
        self.reject("aimedRelease")
        self.spec["animationTracks"] = {"dial": "turn"}
        self.spec["emptyIdle"] = "rest"
        self.reject("emptyIdle")
        self.data["szXAnims"]["EMPTY_IDLE"] = "rest"
        self.assertEqual(set(self.build()), {"sample:alt"})

    def test_aliases_and_invalid_tracks(self):
        self.data["szXAnims"]["FIRE"] = "Turn"
        self.reject("already bound")
        self.data = definition()
        for value in (None, {}, [], {"a": "turn", "b": "turn"}, {"a": "unlisted"},
                      {"a": "turn", "A": "spin"}, {"a": ",turn"}, {"a": "turn\0"},
                      {"a": {"clip": "turn", "slot": None}},
                      {"a": {"clip": "turn", "slot": 7}}, {"a": {"clip": "spin", "bad": 1}},
                      {"a": {"clip": "spin", "slot": "HYBRID_SIGHT_ON"},
                       "b": {"clip": "turn", "slot": "HYBRID_SIGHT_ON"}}):
            self.spec["animationTracks"] = value
            self.reject("weapon 'sample'")

    def test_invalid_tables(self):
        for index in (-1, 188, True, "7"):
            self.data["animOverrides"] = [{"animTreeType": index}]
            self.reject("animTreeType")
        self.data = definition()
        del self.data["szXAnims"]["ROOT"]
        self.reject("complete S2")

    def test_declared_clip_references(self):
        self.manifest["references"]["xanim"] = ["turn", "Turn"]
        self.reject("collision")
        self.manifest["references"]["xanim"] = [",turn"]
        self.reject("Invalid asset reference")

    def test_override_changes(self):
        self.data["animOverrides"] = [{"animTreeType": 3, "overrideAnim": "native", "altmodeAnim": ""}]
        self.spec["overrides"] = {"animOverrides": {"0": {"animTreeType": 7}}}
        self.spec["animationTracks"] = {"dial": {"clip": "turn", "slot": "RECHAMBER_ALT"}}
        self.reject("RECHAMBER_ALT conflicts")
        self.spec["overrides"] = {"animOverrides": {"0": {"animTreeType": True}}}
        self.reject("requires int")
        self.spec["overrides"] = {"animOverrides": {"0": {"altmodeAnim": "Turn"}}}
        self.reject("already bound")
        self.spec["overrides"] = {"animOverrides": {"0": {"overrideAnim": ""}}}
        self.reject("Missing animation")

    def test_native_flags_and_exhaustion(self):
        self.data.update(boltAction=True, multipleReload=True)
        self.data["szXAnims"]["HYBRID_SIGHT_OFF"] = "native"
        self.reject("found 0")
        self.spec["overrides"] = {"boltAction": False, "multipleReload": False}
        self.reject("found 0")

    def test_track_modes(self):
        for mode in ("sp", "mp,", "zm,mp,sp", "zombies"):
            self.manifest["mod"]["mode"] = mode
            self.reject("mod mode")
        self.manifest["mod"]["mode"] = "MP, ZM"
        self.build()

    def test_oversized_metadata(self):
        self.manifest["mod"]["sustainedFire"] = {
            "aimedRelease": ["a" * 120 + str(i) + ":alt" for i in range(8192)]}
        self.reject("meta.json exceeds")

    def test_mod_settings(self):
        for settings in ({"aimedRelease": "sample"}, {"emptyReload": ["sample:bad"]},
                         {"surfaceEffects": {"test": {"wall": 1}}}):
            self.manifest["mod"]["sustainedFire"] = settings
            self.reject("Invalid|Expected")
        del self.manifest["mod"]
        self.reject("mod section")

    def test_fx_notetrack_marker(self):
        row = {"Key": "#stop_fx", "Value": "fx/test", "Tag": "joint"}
        self.data["notetrackFXMap"] = [row]
        for field, value in (("Value", "#effect"), ("Tag", "#joint"), ("Key", "##event"),
                             ("Key", "#"), ("Key", "#../event")):
            self.spec["overrides"] = {"notetrackFXMap": {"0": {field: value}}}
            self.reject("Invalid")
        del self.spec["overrides"]
        self.build()
        data = json.loads((self.output / "zonetool/mod/weapons/sample.json").read_text())
        self.assertEqual(data["notetrackFXMap"], [row])

    def test_packed_changes(self):
        tracks.verify(self.data, self.data)
        for field, value in (("szXAnims", {}), ("multipleReload", True), ("multipleReload", 0),
                             ("animOverrides", [{}])):
            with self.assertRaisesRegex(ValueError, field):
                tracks.verify(self.data, self.data | {field: value})
