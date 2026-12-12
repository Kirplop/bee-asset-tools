import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from scipy.spatial.transform import Rotation

from bee_assets.cast import HEADER, CastNode, field
from bee_assets.motion import encode
from bee_assets.rig import retarget


def clip(**positions):
    tracks = {}
    for name, point in positions.items():
        points = np.atleast_2d(point)
        tracks[name] = ([], np.empty((0, 4)), list(range(len(points))), points)
    return SimpleNamespace(tracks=tracks, last=1, loop=False, fps=30, notes=[])


class RigTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "pose.cast"

    def model(self, **positions):
        bones = []
        for i, (name, point) in enumerate(positions.items()):
            node = CastNode(b"bone", i + 3, {"lp": field("3v", point)}, [])
            node.set_text("n", name)
            bones.append(node)
        skel = CastNode(b"skel", 2, {}, bones)
        model = CastNode(b"modl", 1, {}, [skel])
        root = CastNode(b"root", 0, {}, [model])
        self.path.write_bytes(HEADER + root.encode())

    def test_local_rest_change(self):
        idle = clip(old=(2, 0, 0))
        moving = clip(old=[(2, 0, 0), (2, 0, 1)])
        moving.tracks["old"] = (
            [0, 1], Rotation.from_euler("z", [0, 30], degrees=True).as_quat(),
            *moving.tracks["old"][2:],
        )
        poses = {"new": (np.array([[1, 2, 3], [9, 8, 7]]),
                         Rotation.from_euler("x", [60, 0], degrees=True))}
        self.path.write_bytes(encode("reference", poses, idle))
        config = {"mode": "local", "map": {"old": "new"}, "scale": 2}
        p, q = retarget(moving, idle, self.path, config=config)["new"]
        np.testing.assert_allclose(p, [[1, 2, 3], [1, 2, 5]])
        expected = Rotation.from_euler("x", 60, degrees=True) * Rotation.from_euler("z", 30, degrees=True)
        np.testing.assert_allclose(q[1].as_matrix(), expected.as_matrix(), atol=1e-6)

    def test_local_intersection(self):
        self.model(spine=(2, 0, 0))
        sample = clip(spine=(1, 0, 0), other=(1, 1, 0))
        out = retarget(sample, sample, self.path, config={"mode": "local"})
        self.assertEqual(set(out), {"spine"})
        np.testing.assert_allclose(out["spine"][0], [[2, 0, 0], [2, 0, 0]])

    def test_one_arm_with_renames_and_optional_digits(self):
        self.model(j_clavicle_le=(1, 0, 0), j_shoulder_le=(0, 0, 0),
                   j_elbow_le=(2, 0, 0), palm=(0, 3, 0),
                   j_index_le_1=(1, 0, 0), j_thumb_le_1=(0, 1, 0))
        sample = clip(tag_weapon=(3, 2, 0), shoulder=[(0, 0, 0), (1, 0, 0)],
                      j_elbow_le=(1, 0, 0), j_wrist_le=(0, 1, 0),
                      j_index_le_0=(1, 0, 0), j_thumb_le_0=(0, 1, 0))
        config = {"sides": ["le"], "torso": [], "source": {"j_shoulder_le": "shoulder"},
                  "target": {"j_wrist_le": "palm"}, "attachments": {"le": "grip"},
                  "digits": ["index", "thumb"], "finger_joints": 1, "passthrough": []}
        poses = retarget(sample, sample, self.path, skeleton=["tag_weapon"], config=config)
        self.assertEqual(config["passthrough"], [])
        self.assertIn("palm", poses)
        self.assertNotIn("j_wrist_le", poses)
        self.assertNotIn("j_wrist_ri", poses)
        np.testing.assert_allclose(poses["grip"][0], [[2, 1, 0], [1, 1, 0]], atol=1e-6)
        np.testing.assert_allclose(poses["j_thumb_le_1"][1].magnitude(), 0, atol=1e-6)
        config["digits"] = []
        poses = retarget(sample, sample, self.path, config=config)
        self.assertNotIn("j_thumb_le_1", poses)

    def test_single_track_torso(self):
        self.model(upper=(0, 0, 0))
        sample = clip(tag_torso=(2, 1, 0))
        out = retarget(sample, sample, self.path)
        self.assertEqual(set(out), {"tag_torso"})

    def test_conflicting_bone_roles(self):
        self.model(j_clavicle_le=(0, 0, 0), j_shoulder_le=(0, 0, 0),
                   j_elbow_le=(2, 0, 0), j_wrist_le=(0, 2, 0),
                   j_clavicle_ri=(0, 0, 0), j_index_le_1=(1, 0, 0),
                   j_metaindex_le_1=(0, 1, 0))
        sample = clip(tag_weapon=(3, 2, 0), tag_camera=(0, 0, 0),
                      j_shoulder_le=(1, 0, 0), j_elbow_le=(1, 0, 0),
                      j_wrist_le=(0, 1, 0), j_index_le_0=(1, 0, 0),
                      j_metaindex_le_0=(0, 1, 0))
        defaults = {"sides": ["le"], "torso": [], "digits": [], "finger_joints": 1}
        for options in [
            {"attachments": {"le": "tag_weapon"}},
            {"attachments": {"le": "tag_camera"}},
            {"attachments": {"le": "J_WRIST_LE"}},
            {"attachments": {"le": "j_clavicle_ri"}, "sides": ["le", "ri"]},
            {"target": {"tag_weapon_left": "tag_weapon"}},
            {"source": {"j_elbow_le": "j_shoulder_le"}},
            {"passthrough": ["j_wrist_le"]},
            {"torso": ["j_clavicle_le"]},
            {"digits": ["index", "metaindex"]},
        ]:
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, "Overlapping|collides"):
                retarget(sample, sample, self.path, config=defaults | options)

    def test_invalid_rig(self):
        self.model(spine=(0, 0, 0))
        sample = clip(spine=(1, 0, 0))
        for config in [
            {"mode": "other"}, {"mode": "local", "map": {"spine": "unknown"}},
            {"mode": "local", "scale": -1}, {"mode": "local", "scale": float("inf")},
            {"mode": "local", "map": {"a": "spine", "b": "spine"}},
            {"sides": "left"}, {"finger_joints": True}, {"digits": ["a", "a"]},
            {"mode": "s2", "map": {}}, {},
        ]:
            with self.subTest(config=config), self.assertRaises(ValueError):
                retarget(sample, sample, self.path, config=config)

    def test_degenerate_pose(self):
        self.model(j_clavicle_le=(0, 0, 0), j_shoulder_le=(0, 0, 0),
                   j_elbow_le=(1, 0, 0), j_wrist_le=(1, 0, 0))
        sample = clip(tag_weapon=(1, 0, 0), j_shoulder_le=(1, 0, 0),
                      j_elbow_le=(1, 0, 0), j_wrist_le=(0, 1, 0))
        with self.assertRaisesRegex(ValueError, "Degenerate arm pose"):
            retarget(sample, sample, self.path,
                     config={"sides": ["le"], "torso": [], "digits": []})
