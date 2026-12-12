import tempfile
import unittest
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation

from bee_assets import cast, demo, model, motion, project
from test_model import Mesh


def node(kind, children=(), props=None, **text):
    item = cast.CastNode(kind, 0, props or {}, list(children))
    for key, value in text.items():
        item.set_text(key, value)
    return item


def curve(prop, values, frames=(0, 2), name="joint", mode="absolute"):
    return node(b"curv", nn=name, kp=prop, m=mode, props={
        "kb": cast.indices(frames), "kv": cast.field("4v" if prop == "rq" else "f", values),
    })


def animation(*children):
    return node(b"anim", children, {"fr": cast.field("f", 29.5), "lo": cast.field("b", 1)})


def data(*children):
    return cast.HEADER + node(b"root", children).encode()


def glb(times=(0, 0.1), mode="LINEAR", target=1):
    mesh = Mesh(skin=True)
    mesh.nodes[0]["translation"] = [3, 0, 0]
    mesh.nodes[1]["translation"] = [1, 0, 0]
    timeline = mesh.array(times, "SCALAR")
    pos = mesh.array([[1, 0, 0], [1, 2, 0]], "VEC3")
    rot = mesh.array([[0, 0, 0, 1], [0, 0, 1, 0]], "VEC4")
    mesh.doc["animations"] = [{
        "name": "turn",
        "channels": [{"sampler": 0, "target": {"node": target, "path": "translation"}},
                     {"sampler": 1, "target": {"node": 2, "path": "rotation"}}],
        "samplers": [{"input": timeline, "output": pos, "interpolation": mode},
                     {"input": timeline, "output": rot}],
    }]
    return mesh


class MotionFormatTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.source = self.folder / "source"

    def test_cast_sparse_axes_rest_pose_and_events(self):
        bone = node(b"bone", n="joint", props={"lp": cast.field("3v", [0, 0, 9])})
        self.source.write_bytes(data(animation(
            curve("tx", [1, 5]), curve("ty", [3, 9], [1, 3]),
            curve("rq", [[0, 0, 0, 1], [0, 0, 1, 0]]),
            node(b"skel", [bone, node(b"bone", n="identity")]),
            node(b"ntif", n="mark", props={"kb": cast.indices([0, 2])}),
            node(b"ntif", n="end", props={"kb": cast.indices([4])}),
        )))
        clip = motion.Clip(self.source)
        self.assertEqual(clip.describe()["format"], "CAST")
        pos, rot = motion.samples(clip, "joint")
        np.testing.assert_allclose(pos, [[1, 3, 9], [3, 3, 9], [5, 6, 9], [5, 9, 9], [5, 9, 9]])
        np.testing.assert_allclose(rot[1].apply([1, 0, 0]), [0, 1, 0], atol=1e-6)
        output = motion.convert(self.source, name="out", cues={"mark": "click", "end": "bad"})
        info = cast.describe(cast.loads(output))["animations"][0]
        self.assertEqual(info, {"name": "out", "last_frame": 4, "tracks": ["identity", "joint"],
                                "notes": [["click", 0], ["click", 2], ["end", 4]],
                                "fps": 29.5, "loop": True})
        self.source.write_bytes(output)
        self.assertEqual(motion.convert(self.source, name="out"), output)

    def test_cast_project_retarget(self):
        self.source.write_bytes(data(animation(curve("tx", [1, 3]))))
        (self.folder / "idle").write_bytes(data(animation(curve("tx", [1], [0]))))
        (self.folder / "pose").write_bytes(data(animation(curve("tx", [7], [0], name="handle"))))
        result = project.animation(self.folder, "out", self.source, {
            "idle": "idle", "reference": "pose", "fps": 60, "loop": False,
            "rig": {"mode": "local", "map": {"joint": "handle"}, "scale": 2},
        })
        self.source.write_bytes(result)
        clip = motion.Clip(self.source)
        self.assertEqual((clip.fps, clip.loop, clip.last), (60, False, 2))
        np.testing.assert_allclose(motion.samples(clip, "handle")[0][:, 0], [7, 9, 11])

    def test_v19_with_model_and_pose_references(self):
        self.source.write_bytes(demo._bob())
        bone = node(b"bone", n="target", props={
            "lp": cast.field("3v", [4, 5, 6]), "lr": cast.field("4v", [0, 1, 0, 0]),
        })
        skeleton = node(b"skel", [bone])
        for target, z in [(node(b"modl", [skeleton]), 6),
                          (animation(skeleton, curve("tz", [9, 3], name="target")), 9)]:
            reference = self.folder / "target"
            reference.write_bytes(data(target))
            out = self.folder / "converted"
            out.write_bytes(motion.convert(self.source, name="out", idle=self.source,
                                           reference=reference, config={
                                               "mode": "local", "map": {"tag_origin": "target"},
                                           }))
            pos, rot = motion.samples(motion.Clip(out), "target")
            np.testing.assert_allclose(pos[[0, 15, 30]], [[4, 5, z], [4, 5, z + 2], [4, 5, z]])
            np.testing.assert_allclose(rot[15].apply([1, 0, 0]), [-1, 0, 0], atol=1e-6)

    def test_y_up_reference(self):
        clip = animation(curve("tx", [1, 2]))
        self.source.write_bytes(data(clip))
        target = self.folder / "target"
        target.write_bytes(data(clip, node(b"meta", up="y")))
        with self.assertRaisesRegex(ValueError, "Z-up"):
            motion.convert(self.source, name="out", idle=self.source, reference=target,
                           config={"mode": "local"})

    def test_bad_cast(self):
        x = curve("tx", [1, 2])
        for i, blob in enumerate([
            data(), data(animation()), data(animation(x), animation(x)),
            data(animation(x), node(b"meta", up="y")),
            data(animation(x, x)), data(animation(x, curve("ty", [1, 2], name="JOINT"))),
            data(animation(curve("tx", [1, 2], mode="relative"))),
            data(animation(curve("sx", [1, 1]))), data(animation(curve("tx", [0]))),
            data(animation(curve("tx", [1, 2], [3, 2]))),
            data(animation(curve("tx", [1, 2], [1, 1]))),
            data(animation(curve("tx", [1, 2], [0, 65536]))),
            data(animation(curve("rq", [[0, 0, 0, 0]], [0]))),
            data(animation(x, node(b"ntif", n="bad"))),
            data(animation(x, node(b"ntif", n="bad", props={"kb": cast.field("f", 1.5)}))),
            data(animation(x, node(b"ntif", n="bad", props={"kb": cast.indices(range(4097))}))),
            data(node(b"anim", [x], {"fr": cast.field("f", 0)})),
            data(node(b"anim", [x], {"fr": cast.field("f", 30), "lo": cast.field("b", 2)})),
        ]):
            with self.subTest(i=i), self.assertRaises(ValueError):
                self.source.write_bytes(blob)
                motion.convert(self.source, name="out")

    def test_glb_sampling_and_coordinates(self):
        glb().write(self.source)
        self.assertEqual(model.inspect(self.source)["animations"], [{"name": "turn", "channels": 2}])
        clip = motion.Clip(self.source)
        self.assertEqual((clip.fps, clip.last, clip.loop), (30, 3, False))
        self.source.write_bytes(motion.convert(self.source, name="turn", fps=20, loop=True))
        clip = motion.Clip(self.source)
        self.assertEqual((clip.fps, clip.last, clip.loop), (20, 2, True))
        base, rotation = motion.samples(clip, "base")
        np.testing.assert_allclose(base, [[4, 0, 0], [4, 0, 1], [4, 0, 2]], atol=1e-6)
        np.testing.assert_allclose(rotation[0].apply([0, 1, 0]), [0, 0, 1], atol=1e-6)
        tip, rot = motion.samples(clip, "tip")
        np.testing.assert_allclose(tip, [[0, 1, 0]] * 3)
        np.testing.assert_allclose(rot[1].as_matrix(),
                                   Rotation.from_euler("z", 90, degrees=True).as_matrix(), atol=1e-6)

    def test_glb_step(self):
        glb(mode="STEP").write(self.source)
        base, _ = motion.samples(motion.Clip(self.source), "base")
        np.testing.assert_allclose(base[:, 2], [0, 0, 0, 2], atol=1e-6)

    def test_bad_glb(self):
        duplicate = glb()
        anim = duplicate.doc["animations"][0]
        anim["channels"].append(anim["channels"][0])
        multiple = glb()
        multiple.doc["animations"] *= 2
        for i, mesh in enumerate([duplicate, multiple, Mesh(), Mesh(skin=True), glb(mode="CUBICSPLINE"),
                                  glb(target=0), glb(times=[2, 1]), glb(times=[0, 3000]),
                                  glb(times=[-1, 0]), glb(times=[0]), glb(times=[0, np.nan])]):
            with self.subTest(i=i), self.assertRaises(ValueError):
                mesh.write(self.source)
                motion.convert(self.source, name="out")
