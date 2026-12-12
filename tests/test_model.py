import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from bee_assets import cast, model


class Mesh:
    """A small GLB built in memory, with optional skin and no external buffers."""

    def __init__(self, skin=False):
        self.data = bytearray()
        self.nodes = [{"mesh": 0}]
        self.views = []
        self.accessors = []
        self.doc = {
            "asset": {"version": "2.0"}, "accessors": self.accessors, "bufferViews": self.views,
            "nodes": self.nodes, "materials": [{"name": "paint"}], "scenes": [{"nodes": [0]}],
        }
        count = 2 if skin else 1
        self.attrs = {"POSITION": self.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]] * count, "VEC3")}
        self.primitive = {"attributes": self.attrs, "material": 0}
        self.doc["meshes"] = [{"primitives": [self.primitive]}]
        if skin:
            self.nodes[0].update(skin=0, children=[1])
            self.nodes.extend([{"name": "base", "children": [2]},
                               {"name": "tip", "translation": [0, 1, 0]}])
            # Put the child first to exercise remapping of vertex joint indices.
            self.doc["skins"] = [{"joints": [2, 1]}]
            self.attrs["JOINTS_0"] = self.array([[0, 1, 0, 0]] * 6, "VEC4", "u1")
            self.attrs["WEIGHTS_0"] = self.array([[200, 55, 0, 0]] * 3 + [[0, 255, 0, 0]] * 3,
                                                 "VEC4", "u1", normalized=True)
            self.primitive["indices"] = self.array(range(6), "SCALAR", "<u2")

    def array(self, values, shape, dtype="<f4", **extra):
        d = np.array(values, dtype=dtype)
        self.views.append({"byteOffset": len(self.data), "byteLength": d.nbytes, "buffer": 0})
        self.data.extend(d.tobytes())
        component = {"<f4": 5126, "<u2": 5123, "u1": 5121}[dtype]
        self.accessors.append({"bufferView": len(self.views) - 1, "type": shape, "count": len(d),
                               "componentType": component, **extra})
        return len(self.accessors) - 1

    def write(self, path):
        self.doc["buffers"] = [{"byteLength": len(self.data)}]
        text = json.dumps(self.doc).encode()
        text += b" " * (-len(text) % 4)
        binary = bytes(self.data) + b"\0" * (-len(self.data) % 4)
        header = struct.pack("<4sIII4s", b"glTF", 2, 28 + len(text) + len(binary), len(text), b"JSON")
        path.write_bytes(header + text + struct.pack("<I4s", len(binary), b"BIN\0") + binary)


class ModelTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "model.glb"

    def export(self, fixture, **kwargs):
        fixture.write(self.path)
        data = model.convert(self.path, name="sample", **kwargs)
        root = cast.loads(data)
        self.assertEqual(cast.HEADER + root.encode(), data)
        return root.children[1]

    def test_rigid_scene(self):
        fixture = Mesh()
        fixture.nodes[0].update(scale=[-1, 1, 1], translation=[2, 3, 4])
        fixture.nodes.append({"mesh": 0})
        fixture.doc["scenes"][0]["nodes"].append(1)
        m = self.export(fixture, materials={"paint": "mo/blue"}, scale=2)
        info = model.inspect(self.path)
        self.assertEqual(info["bones"], ["tag_origin"])
        self.assertFalse(info["skinned"])
        self.assertEqual(info["triangles"], 2)
        skeleton, material, a, b = m.children
        self.assertEqual(material.text("n"), "mo/blue")
        self.assertEqual(int(a.array("m")[0]), material.identifier)
        np.testing.assert_allclose(a.array("vp"), [[4, -8, 6], [2, -8, 6], [4, -8, 8]])
        np.testing.assert_allclose(a.array("vn")[0], [0, -1, 0], atol=1e-6)
        np.testing.assert_array_equal(a.array("f"), [2, 1, 0])
        np.testing.assert_array_equal(b.array("f"), [0, 1, 2])
        np.testing.assert_allclose(np.linalg.norm(a.array("vt"), axis=1), 1)

    def test_joint_order_weights_and_mask(self):
        fixture = Mesh(skin=True)
        m = self.export(fixture, scale=3)
        self.assertEqual(model.inspect(self.path)["bones"], ["base", "tip"])
        base, tip = m.children[0].children
        self.assertEqual(base.text("n"), "base")
        self.assertEqual(tip.array("p")[0], 0)
        np.testing.assert_allclose(tip.array("lp")[0], [0, 3, 0])
        mesh = m.children[-1]
        self.assertEqual(mesh.array("mi")[0], 2)
        np.testing.assert_array_equal(mesh.array("wb")[:2], [1, 0])
        np.testing.assert_allclose(mesh.array("wv")[:2], [200 / 255, 55 / 255])
        filtered = self.export(fixture, hide=["tip"]).children[-1]
        np.testing.assert_array_equal(filtered.array("f"), [0, 1, 2])
        np.testing.assert_array_equal(filtered.array("wb"), [0, 0, 0])
        with self.assertRaisesRegex(ValueError, "No triangles"):
            self.export(fixture, hide=["tip", "base"])

    def test_bind_matrix_and_uvs(self):
        fixture = Mesh(skin=True)
        inverse = np.stack([np.eye(4), np.eye(4)])
        inverse[0, 3, 1] = -1
        fixture.doc["skins"][0]["inverseBindMatrices"] = fixture.array(inverse, "MAT4")
        fixture.attrs["NORMAL"] = fixture.array([[0, 0, 1]] * 6, "VEC3")
        fixture.attrs["TEXCOORD_0"] = fixture.array(
            [[0, 0], [255, 0], [0, 255]] * 2, "VEC2", "u1", normalized=True)
        mesh = self.export(fixture).children[-1]
        np.testing.assert_array_equal(mesh.array("u0")[1], [1, 0])
        np.testing.assert_allclose(mesh.array("vt")[0], [1, 0, 0], atol=1e-6)
        fixture.nodes[2]["translation"][1] = 2
        with self.assertRaisesRegex(ValueError, "bind pose"):
            self.export(fixture)

    def test_vertex_colors(self):
        fixture = Mesh()
        fixture.attrs["COLOR_0"] = fixture.array([[1, .5, 0]] * 3, "VEC3")
        mesh = self.export(fixture).children[-1]
        np.testing.assert_array_equal(mesh.array("c0"), [0xFF0080FF] * 3)
        fixture.attrs["COLOR_0"] = fixture.array([[1, 2, 3, 4]] * 3, "VEC4", "u1", normalized=True)
        mesh = self.export(fixture).children[-1]
        np.testing.assert_array_equal(mesh.array("c0"), [0x04030201] * 3)

    def test_large_mesh_splits_before_index_overflow(self):
        fixture = Mesh()
        fixture.attrs["POSITION"] = fixture.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]] * 21846, "VEC3")
        m = self.export(fixture)
        meshes = [node for node in m.children if node.kind == b"mesh"]
        self.assertEqual([len(node.array("vp")) for node in meshes], [65535, 3])
        for node in meshes:
            self.assertLess(int(node.array("f").max()), len(node.array("vp")))

    def test_bounds_and_invalid_sources(self):
        fixture = Mesh()
        fixture.views[0]["byteLength"] = 12
        with self.assertRaisesRegex(ValueError, "buffer view"):
            self.export(fixture)
        fixture = Mesh()
        fixture.primitive["indices"] = fixture.array([0, 1, 3], "SCALAR", "<u2")
        with self.assertRaisesRegex(ValueError, "triangle indices"):
            self.export(fixture)
        fixture = Mesh()
        fixture.nodes[0]["children"] = [0]
        with self.assertRaisesRegex(ValueError, "Cycle"):
            self.export(fixture)
        with self.assertRaisesRegex(ValueError, "Unknown hidden"):
            self.export(Mesh(), hide=["absent"])
        with self.assertRaisesRegex(ValueError, "scale"):
            self.export(Mesh(), scale=0)
        self.path.write_bytes(b"glTF")
        with self.assertRaisesRegex(ValueError, "GLB"):
            model.inspect(self.path)

    def test_size_and_instance_limits(self):
        fixture = Mesh()
        fixture.write(self.path)
        with patch.object(model, "_MAX_FILE", 16), self.assertRaisesRegex(ValueError, "exceeds"):
            model.inspect(self.path)
        with patch.object(model, "_MAX_JSON", 16), self.assertRaisesRegex(ValueError, "JSON"):
            model.inspect(self.path)
        fixture.nodes.append({"mesh": 0})
        fixture.doc["scenes"][0]["nodes"].append(1)
        for key, limit in (("_MAX_NODES", 1), ("_MAX_PARTS", 1), ("_MAX_VERTICES", 5), ("_MAX_TRIANGLES", 1)):
            with self.subTest(key=key), patch.object(model, key, limit), self.assertRaises(ValueError):
                self.export(fixture)
        fixture = Mesh()
        fixture.accessors[0]["count"] = 3 * 2**46
        with self.assertRaisesRegex(ValueError, "expanded"):
            self.export(fixture)

    def test_malformed_nodes_and_counts(self):
        fixture = Mesh()
        fixture.nodes[0]["scale"] = 2
        with self.assertRaisesRegex(ValueError, "components"):
            self.export(fixture)
        fixture = Mesh()
        fixture.nodes.extend([{"children": [2]}, {"children": [1]}])
        del fixture.doc["scenes"]
        with self.assertRaisesRegex(ValueError, "Cycle"):
            self.export(fixture)
        for value in (True, 3.5, -1, "3", 0):
            fixture = Mesh()
            fixture.accessors[0]["count"] = value
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "count"):
                self.export(fixture)
        fixture = Mesh(skin=True)
        fixture.accessors[1]["count"] = 2**44
        with self.assertRaisesRegex(ValueError, "elements"):
            self.export(fixture)

    def test_output_names(self):
        bad_names = ("../other", "dir/../file", "dir\\file", "/root", "x:stream", "CON.txt", "a,b")
        fixture = Mesh()
        for name in bad_names:
            with self.subTest(name=name):
                fixture.doc["materials"][0]["name"] = name
                with self.assertRaises(ValueError):
                    self.export(fixture)
                with self.assertRaises(ValueError):
                    model.convert(self.path, name=name, materials={name: "mo/paint"})
                with self.assertRaises(ValueError):
                    self.export(Mesh(), materials={"paint": name})
        fixture.doc["materials"][0]["name"] = "Paint Layer"
        output = self.export(fixture, materials={"Paint Layer": "mo/~&-coat_1.2"})
        self.assertEqual(output.children[1].text("n"), "mo/~&-coat_1.2")
