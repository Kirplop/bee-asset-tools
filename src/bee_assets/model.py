"""Convert embedded glTF 2 meshes to S2 CAST model surfaces."""

import json
import struct
from itertools import count
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation

from .cast import HEADER, CastNode, field
from .paths import read_bytes, reference_name


_MAX_FILE = 256 << 20
_MAX_JSON = 8 << 20
_MAX_NODES = 16384
_MAX_PARTS = 2048
_MAX_VERTICES = _MAX_TRIANGLES = 1 << 20
_TYPES = {5121: "u1", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
_WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
_Z_UP = Rotation.from_euler("x", 90, degrees=True).as_matrix()


def _index(i, items):
    if not isinstance(items, list) or type(i) is not int or not 0 <= i < len(items):
        raise ValueError("Invalid glTF index or table")
    return items[i]


def _name(value):
    if (not isinstance(value, str) or not value.isprintable() or not value.strip()
            or len(value) > 256):
        raise ValueError("Expected a printable name of 1 to 256 characters")
    return value


def _read(path):
    data = read_bytes(Path(path), _MAX_FILE)
    if len(data) < 28 or struct.unpack_from("<4sII", data) != (b"glTF", 2, len(data)):
        raise ValueError("Expected a complete GLB 2 file")
    size, kind = struct.unpack_from("<I4s", data, 12)
    end = 20 + size
    if kind != b"JSON" or size > _MAX_JSON or end + 8 > len(data):
        raise ValueError("Invalid GLB JSON chunk")
    doc = json.loads(data[20:end].decode("utf-8"))
    size, kind = struct.unpack_from("<I4s", data, end)
    if kind != b"BIN\0" or end + 8 + size > len(data) or doc["asset"]["version"] != "2.0":
        raise ValueError("Expected a glTF 2.0 binary chunk")
    buffers = doc["buffers"]
    if len(buffers) != 1 or "uri" in buffers[0]:
        raise ValueError("Export a GLB with one embedded geometry buffer")
    length = buffers[0]["byteLength"]
    if type(length) is not int or length <= 0 or not 0 <= size - length <= 3:
        raise ValueError("Invalid GLB buffer length")
    return doc, memoryview(data)[end + 8:end + 8 + length]


def _vector(values, size):
    if (not isinstance(values, list) or len(values) != size
            or any(type(v) not in (int, float) for v in values)):
        raise ValueError("Invalid node transform components")
    result = np.asarray(values, dtype=float)
    if not np.isfinite(result).all():
        raise ValueError("Non-finite node transform")
    return result


def _transform(node):
    if "matrix" in node:
        matrix = _vector(node["matrix"], 16).reshape(4, 4).T
    else:
        matrix = np.eye(4)
        rot = Rotation.from_quat(_vector(node.get("rotation", [0, 0, 0, 1]), 4))
        matrix[:3, :3] = rot.as_matrix() * _vector(node.get("scale", [1, 1, 1]), 3)
        matrix[:3, 3] = _vector(node.get("translation", [0, 0, 0]), 3)
    if not np.isfinite(matrix).all() or not np.allclose(matrix[3], [0, 0, 0, 1]):
        raise ValueError("Invalid node transform")
    return matrix


def _unit(vectors):
    length = np.linalg.norm(vectors, axis=1, keepdims=True)
    if not np.isfinite(length).all() or (length == 0).any():
        raise ValueError("Invalid or zero-length normal, check for degenerate geometry")
    return vectors / length


def _directions(xyz, uv, faces, normal):
    a, b, c = xyz[faces].transpose(1, 0, 2)
    if normal is None:
        normal = np.zeros_like(xyz)
        face_normals = np.cross(b - a, c - a)
        for corners in faces.T:
            np.add.at(normal, corners, face_normals)
    normal = _unit(normal)
    u, v, w = uv[faces].transpose(1, 0, 2)
    p, q = v - u, w - u
    det = p[:, 0] * q[:, 1] - p[:, 1] * q[:, 0]
    tangent = ((b - a) * q[:, 1:2] - (c - a) * p[:, 1:2]) * np.sign(det[:, None])
    vec = np.zeros_like(xyz)
    for corners in faces.T:
        np.add.at(vec, corners, tangent)
    vec -= (vec * normal).sum(axis=1, keepdims=True) * normal
    bad = np.linalg.norm(vec, axis=1) < 1e-7
    vec[bad] = np.cross(normal[bad], np.eye(3)[np.abs(normal[bad]).argmin(axis=1)])
    return normal, _unit(vec)


class _Scene:
    def __init__(self, path):
        self.doc, self.data = _read(path)
        nodes = self.doc["nodes"]
        if not isinstance(nodes, list) or not 1 <= len(nodes) <= _MAX_NODES:
            raise ValueError(f"Expected 1 to {_MAX_NODES} nodes")
        children = set()
        for node in nodes:
            edges = node.get("children", [])
            if not isinstance(edges, list):
                raise ValueError("Expected a list of child nodes")
            for i in edges:
                _index(i, nodes)
                if i in children:
                    raise ValueError("Cycle or duplicate node in scene hierarchy")
                children.add(i)
        if self.doc.get("scenes"):
            scene = _index(self.doc.get("scene", 0), self.doc["scenes"])
            roots = scene["nodes"]
            if not isinstance(roots, list) or len(roots) > len(nodes):
                raise ValueError("Invalid scene roots")
        else:
            roots = [i for i in range(len(nodes)) if i not in children]
        self.world = {}
        self.parent = {}
        stack = [(i, None) for i in reversed(roots)]
        meshes = []
        while stack:
            i, parent = stack.pop()
            node = _index(i, nodes)
            if i in self.world:
                raise ValueError("Cycle or duplicate node in active scene")
            self.parent[i] = parent
            self.world[i] = self.world.get(parent, np.eye(4)) @ _transform(node)
            if "mesh" in node:
                meshes.append(i)
            stack.extend((j, i) for j in reversed(node.get("children", [])))
        if not self.doc.get("scenes") and len(self.world) != len(nodes):
            raise ValueError("Cycle in scene hierarchy")
        if not meshes:
            raise ValueError("No meshes in active scene")
        skins = {nodes[i]["skin"] for i in meshes if "skin" in nodes[i]}
        if len(skins) > 1:
            raise ValueError("Export each skin as a separate GLB")
        self.bind = None
        self.bones = []
        self.joints = {}
        if skins:
            self._skeleton(_index(skins.pop(), self.doc["skins"]))
        else:
            self.bones.append(("tag_origin", 0xFFFFFFFF, np.eye(4)))
        self.parts = []
        self.vertices = self.triangles = 0
        materials = self.doc.get("materials", [])
        for i in meshes:
            node = nodes[i]
            mesh = _index(node["mesh"], self.doc["meshes"])
            if not isinstance(mesh["primitives"], list) or len(self.parts) + len(mesh["primitives"]) > _MAX_PARTS:
                raise ValueError(f"Expected a list of at most {_MAX_PARTS} primitive instances")
            for part in mesh["primitives"]:
                if part.get("mode", 4) != 4 or part.get("targets"):
                    raise ValueError("Export triangle lists without morph targets")
                vertices = self._count(part["attributes"]["POSITION"])
                indices = self._count(part["indices"]) if "indices" in part else vertices
                if indices % 3:
                    raise ValueError("Expected a multiple of three triangle indices")
                self.vertices += vertices
                self.triangles += indices // 3
                if self.vertices > _MAX_VERTICES or self.triangles > _MAX_TRIANGLES:
                    raise ValueError("Scene exceeds the expanded vertex or triangle limit")
                material = "$default"
                if "material" in part:
                    idx = part["material"]
                    material = _index(idx, materials).get("name") or f"material_{idx}"
                self.parts.append((i, part, _name(material)))
        if not self.parts:
            raise ValueError("No primitives in active scene")

    def _count(self, idx):
        n = _index(idx, self.doc["accessors"])["count"]
        if type(n) is not int or n <= 0:
            raise ValueError("Expected a positive integer accessor count")
        return n

    def _array(self, idx, shape, types=(5126,), *, expected=None):
        a = _index(idx, self.doc["accessors"])
        if "sparse" in a or "bufferView" not in a:
            raise ValueError("Expand sparse or unbuffered accessors before exporting")
        if (a["type"] != shape or type(a["componentType"]) is not int
                or a["componentType"] not in types or type(a.get("normalized", False)) is not bool):
            raise ValueError(f"Unexpected format for accessor {idx}, expected {shape}")
        if expected is not None and self._count(idx) != expected:
            raise ValueError(f"Expected {expected} elements in accessor {idx}")
        view = _index(a["bufferView"], self.doc["bufferViews"])
        dtype = np.dtype(_TYPES[a["componentType"]])
        width = _WIDTH[shape]
        n, length = a["count"], view["byteLength"]
        base, offset = view.get("byteOffset", 0), a.get("byteOffset", 0)
        size = width * dtype.itemsize
        stride = view.get("byteStride", size)
        if (type(view["buffer"]) is not int or view["buffer"] != 0
                or any(type(x) is not int or x < 0 for x in (n, length, base, offset, stride))
                or not n or stride < size or base + length > len(self.data)
                or offset + (n - 1) * stride + size > length):
            raise ValueError(f"Accessor {idx} exceeds its buffer view or has an invalid stride")
        data = np.ndarray((n, width), dtype, self.data, base + offset, (stride, dtype.itemsize))
        if not np.isfinite(data).all():
            raise ValueError(f"Non-finite value in accessor {idx}")
        if a.get("normalized"):
            if a["componentType"] not in (5121, 5123):
                raise ValueError(f"Unexpected normalized accessor {idx}")
            return data / np.iinfo(dtype).max
        return data

    def _skeleton(self, skin):
        ids = skin["joints"]
        if (not isinstance(ids, list) or not 1 <= len(ids) <= 256
                or any(type(i) is not int for i in ids) or len(set(ids)) != len(ids)):
            raise ValueError("A skin needs 1 to 256 distinct joints")
        if any(i not in self.world for i in ids):
            raise ValueError("Joint outside active scene")
        joint_set = set(ids)
        parents = {}
        for i in ids:
            p = self.parent[i]
            while p is not None and p not in joint_set:
                p = self.parent[p]
            parents[i] = p
        if list(parents.values()).count(None) != 1:
            raise ValueError("Skin must have a single root joint")
        ordered = ids
        if any(p is not None and ids.index(p) > ids.index(i) for i, p in parents.items()):
            ordered = [i for i in self.world if i in joint_set]
        self.joints = {i: j for j, i in enumerate(ordered)}
        self.remap = np.array([self.joints[i] for i in ids])
        if "inverseBindMatrices" in skin:
            matrices = self._array(skin["inverseBindMatrices"], "MAT4", expected=len(ids))
            bind = np.stack([self.world[i] for i in ids]) @ matrices.reshape(-1, 4, 4).transpose(0, 2, 1)
            if not np.allclose(bind, bind[0], atol=1e-3):
                raise ValueError("Export the skeleton in its bind pose")
            self.bind = bind[0]
        for i in ordered:
            name = _name(self.doc["nodes"][i].get("name") or f"joint_{i}")
            p = parents[i]
            local = self.world[i].copy()
            if p is None:
                local[:3] = _Z_UP @ local[:3]
            else:
                local = np.linalg.solve(self.world[p], local)
            r = local[:3, :3]
            if np.linalg.det(r) <= 0 or not np.allclose(r.T @ r, np.eye(3), atol=1e-5):
                raise ValueError(f"Apply joint scale and shear before exporting {name}")
            self.bones.append((name, self.joints.get(p, 0xFFFFFFFF), local))
        if len(set(self.names)) != len(ids):
            raise ValueError("Joint names must be unique")

    @property
    def names(self):
        return [name for name, _, _ in self.bones]

    def geometry(self, index, part, hidden, scale):
        attrs = part["attributes"]
        pos = self._array(attrs["POSITION"], "VEC3")
        n = len(pos)

        def column(key, shape, types=(5126,)):
            return self._array(attrs[key], shape, types, expected=n)

        if "indices" in part:
            indices = self._array(part["indices"], "SCALAR", (5121, 5123, 5125))
            if indices.dtype.kind != "u" or indices.max() >= n:
                raise ValueError("Invalid triangle indices")
        else:
            indices = np.arange(n)
        if indices.size % 3:
            raise ValueError("Expected a multiple of three triangle indices")
        faces = indices.reshape(-1, 3)
        matrix = self.world[index]
        if "skin" in self.doc["nodes"][index]:
            if "JOINTS_1" in attrs or "WEIGHTS_1" in attrs:
                raise ValueError("Export at most four joint influences per vertex")
            joints = column("JOINTS_0", "VEC4", (5121, 5123))
            weights = column("WEIGHTS_0", "VEC4", (5121, 5123, 5126))
            if joints.dtype.kind != "u" or joints.max() >= len(self.remap):
                raise ValueError("Invalid joint index")
            if (weights < 0).any() or (weights.sum(axis=1) <= 0).any():
                raise ValueError("Expected positive total skin weight for each vertex")
            joints = self.remap[joints]
            weights = weights.astype(float)
            weights /= weights.sum(axis=1, keepdims=True)
            if self.bind is not None:
                matrix = self.bind
        else:
            owner = index
            while owner is not None and owner not in self.joints:
                owner = self.parent[owner]
            joints = np.full((n, 1), self.joints.get(owner, 0))
            weights = np.ones((n, 1))
        if hidden:
            dominant = joints[np.arange(n), weights.argmax(axis=1)]
            mask = np.isin(dominant, hidden)
            faces = faces[~mask[faces].any(axis=1)]
        if not len(faces):
            return
        rotation = _Z_UP @ matrix[:3, :3]
        if np.linalg.det(rotation) < 0:
            faces = faces[:, ::-1]
        xyz = (pos @ rotation.T + _Z_UP @ matrix[:3, 3]) * scale
        normals = None
        if "NORMAL" in attrs:
            normals = column("NORMAL", "VEC3") @ np.linalg.inv(rotation)
        uv = np.zeros((n, 2))
        if "TEXCOORD_0" in attrs:
            uv = column("TEXCOORD_0", "VEC2", (5121, 5123, 5126))
            if uv.dtype.kind != "f":
                raise ValueError("Integer UVs must be normalized")
        colors = np.full(n, 0xFFFFFFFF, np.uint32)
        if "COLOR_0" in attrs:
            form = _index(attrs["COLOR_0"], self.doc["accessors"])["type"]
            if form not in ("VEC3", "VEC4"):
                raise ValueError("Vertex colors must use RGB or RGBA")
            channels = column("COLOR_0", form, (5121, 5123, 5126))
            if channels.dtype.kind != "f" or channels.min() < 0 or channels.max() > 1:
                raise ValueError("Vertex colors must be normalized to [0, 1]")
            rgba = np.full((n, 4), 255, np.uint8)
            rgba[:, :channels.shape[1]] = np.rint(channels * 255)
            colors = rgba.view("<u4").ravel()
        # A chunk of 21,845 triangles fits 16-bit indices even with no shared vertices.
        step = 65535 if n <= 65535 else 21845
        for start in range(0, len(faces), step):
            ids, compact = np.unique(faces[start:start + step].ravel(), return_inverse=True)
            compact = compact.reshape(-1, 3)
            normal, tangent = _directions(xyz[ids], uv[ids], compact, None if normals is None else normals[ids])
            influences = int((weights[ids] > 0).sum(axis=1).max())
            order = np.argsort(-weights[ids], axis=1, kind="stable")[:, :influences]
            yield {
                "vp": field("3v", xyz[ids]), "vn": field("3v", normal), "vt": field("3v", tangent),
                "ul": field("b", [1]), "u0": field("2v", uv[ids]),
                "cl": field("b", [1]), "c0": field("i", colors[ids]),
                "f": field("h", compact.ravel()), "mi": field("b", [influences]),
                "wb": field("b", np.take_along_axis(joints[ids], order, axis=1).ravel()),
                "wv": field("f", np.take_along_axis(weights[ids], order, axis=1).ravel()),
            }


def _load(path):
    try:
        with np.errstate(over="raise", invalid="raise"):
            return _Scene(path)
    except (KeyError, IndexError, TypeError, AttributeError, RecursionError,
            ArithmeticError, np.linalg.LinAlgError) as exc:
        raise ValueError(f"Invalid GLB scene ({exc})") from exc


def inspect(path: Path) -> dict:
    """List the active scene's names and counts without writing a CAST file."""
    scene = _load(path)
    result = {
        "format": "glb", "bones": scene.names, "skinned": bool(scene.joints),
        "materials": list(dict.fromkeys(mat for _, _, mat in scene.parts)),
        "meshes": len(scene.parts), "vertices": scene.vertices, "triangles": scene.triangles,
    }
    if scene.doc.get("animations"):
        from .glb_motion import describe

        result["animations"] = describe(scene)
    return result


def convert(path: Path, *, name: str, materials=None, hide=None, scale=1.0) -> bytes:
    """Build a single LOD from the active scene and return a complete CAST file."""
    reference_name(_name(name))
    scene = _load(path)
    if type(scale) not in (int, float) or not 0 < scale <= float(np.finfo(np.float32).max):
        raise ValueError("Model scale must be a positive finite number")
    if materials is None:
        materials = {}
    if not isinstance(materials, dict):
        raise ValueError("Material redirects must map source names to target names")
    for source, target in materials.items():
        _name(source)
        reference_name(_name(target))
    if hide is None:
        hide = []
    if not isinstance(hide, (list, tuple, set)) or not all(isinstance(k, str) for k in hide):
        raise ValueError("Expected a list of joint names to hide")
    missing = set(hide) - set(scene.names)
    if missing:
        raise ValueError(f"Unknown hidden joints: {', '.join(sorted(missing))}")
    hidden = [scene.names.index(k) for k in hide]
    ids = count()

    def node(kind, parent=None, props=None, **strings):
        child = CastNode(kind.encode(), next(ids), props or {}, [])
        for key, value in strings.items():
            child.set_text(key, value)
        if parent is not None:
            parent.children.append(child)
        return child

    root = node("root")
    node("meta", root, a="zonetool", s=name, up="z")
    model = node("modl", root, n=f"{name}_lod0")
    skeleton = node("skel", model)
    for tag, parent, matrix in scene.bones:
        quat = Rotation.from_matrix(matrix[:3, :3]).as_quat()
        node("bone", skeleton, {
            "p": field("i", [parent]), "lp": field("3v", [matrix[:3, 3] * scale]),
            "lr": field("4v", [quat]),
        }, n=tag)
    links = {}
    for _, _, material in scene.parts:
        target = reference_name(materials.get(material, material))
        if target not in links:
            links[target] = node("matl", model, n=target, t="pbr").identifier
    surfaces = 0
    for i, part, material in scene.parts:
        try:
            for props in scene.geometry(i, part, hidden, scale):
                props["m"] = field("l", [links[materials.get(material, material)]])
                node("mesh", model, props, n=f"{name}_lod0_surf{surfaces}", sm="linear")
                surfaces += 1
        except (KeyError, IndexError, TypeError, AttributeError, OverflowError, np.linalg.LinAlgError) as exc:
            raise ValueError(f"Invalid mesh on node {i} ({exc})") from exc
    if not surfaces:
        raise ValueError("No triangles remain after hiding joints")
    return HEADER + root.encode()
