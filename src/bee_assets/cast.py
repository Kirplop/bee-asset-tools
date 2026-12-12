"""Little-endian CAST node I/O shared by the model and animation exporters."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from struct import Struct

import numpy as np

from .paths import read_bytes

_FILE = Struct("<4sIII")
_NODE = Struct("<4sIQII")
_PROP = Struct("<2sHI")
HEADER = _FILE.pack(b"cast", 1, 1, 0)
_DTYPES = {"b": "u1", "h": "<u2", "i": "<u4", "l": "<u8", "f": "<f4", "d": "<f8",
           "2v": "<f4", "3v": "<f4", "4v": "<f4"}
Property = tuple[bytes, int, bytes]


def _width(form: str) -> int:
    return int(form[0]) if form.endswith("v") else 1


def field(form: str, values) -> Property:
    """Pack scalar or vector elements without silently wrapping integer indices."""
    if form not in _DTYPES:
        raise ValueError(f"Unsupported CAST field {form!r}")
    values = np.asarray(values)
    width = _width(form)
    dtype = np.dtype(_DTYPES[form])
    if values.size % width or values.dtype.kind not in "iuf":
        raise ValueError(f"Invalid {form} values")
    if dtype.kind == "u" and values.size:
        if (values.dtype.kind == "f" or int(values.min()) < 0
                or int(values.max()) > np.iinfo(dtype).max):
            raise ValueError(f"Invalid unsigned {form} value")
    with np.errstate(over="ignore"):
        data = values.astype(dtype, copy=False)
    if dtype.kind == "f" and not np.isfinite(data).all():
        raise ValueError("CAST values must be finite")
    return form.encode().ljust(2, b"\0"), data.size // width, data.tobytes()


def indices(values) -> Property:
    data = np.asarray(values)
    end = int(data.max()) if data.size else 0
    return field("b" if end <= 255 else "h" if end <= 65535 else "i", data)


@dataclass
class CastNode:
    kind: bytes
    identifier: int
    props: dict[str, Property]
    children: list[CastNode]

    @classmethod
    def read(cls, data: bytes, offset: int, limit=None, depth=0, budget=None) -> tuple[CastNode, int]:
        if limit is None:
            limit = len(data)
        if budget is None:
            budget = [250_000]
        if depth > 128 or offset < 0 or offset + _NODE.size > limit or limit > len(data):
            raise ValueError("Invalid CAST nesting or truncated node")
        kind, size, identifier, prop_count, child_count = _NODE.unpack_from(data, offset)
        budget[0] -= prop_count + 1
        if child_count > budget[0]:
            raise ValueError("CAST exceeds 250000 nodes and properties")
        end = offset + size
        offset += _NODE.size
        if end > limit or end < offset + prop_count * _PROP.size + child_count * _NODE.size:
            raise ValueError("Invalid CAST node length")
        props = {}
        for _ in range(prop_count):
            if offset + _PROP.size > end:
                raise ValueError("Truncated CAST property")
            form, length, count = _PROP.unpack_from(data, offset)
            offset += _PROP.size
            if offset + length > end:
                raise ValueError("Truncated CAST property name")
            key = data[offset:offset + length].decode()
            offset += length
            if key in props:
                raise ValueError(f"Duplicate CAST property {key!r}")
            code = form.rstrip(b"\0").decode("ascii")
            if code == "s" and count == 1:
                stop = data.find(b"\0", offset, end) + 1
                if not stop:
                    raise ValueError("Unterminated CAST string")
            elif code in _DTYPES:
                stop = offset + count * _width(code) * np.dtype(_DTYPES[code]).itemsize
            else:
                raise ValueError(f"Unsupported CAST property type {code!r}")
            if stop > end:
                raise ValueError("Truncated CAST property value")
            props[key] = form, count, data[offset:stop]
            offset = stop
        children = []
        for _ in range(child_count):
            child, offset = cls.read(data, offset, end, depth + 1, budget)
            children.append(child)
        if offset != end:
            raise ValueError("Unexpected bytes in CAST node")
        return cls(kind, identifier, props, children), end

    def encode(self) -> bytes:
        body = bytearray()
        for key, (form, count, value) in self.props.items():
            name = key.encode()
            body.extend(_PROP.pack(form, len(name), count))
            body.extend(name)
            body.extend(value)
        for child in self.children:
            body.extend(child.encode())
        return _NODE.pack(self.kind, _NODE.size + len(body), self.identifier,
                          len(self.props), len(self.children)) + body

    def text(self, key: str) -> str:
        form, _, raw = self.props[key]
        if form != b"s\0":
            raise ValueError(f"Expected a text property for {key!r}")
        return raw[:-1].decode()

    def set_text(self, key: str, text: str):
        if not isinstance(text, str) or "\0" in text:
            raise ValueError(f"Invalid text for {key!r}")
        self.props[key] = b"s\0", 1, text.encode() + b"\0"

    def array(self, key: str) -> np.ndarray:
        form, count, raw = self.props[key]
        code = form.rstrip(b"\0").decode()
        if code not in _DTYPES:
            raise ValueError(f"Expected a numeric property for {key!r}")
        data = np.frombuffer(raw, _DTYPES[code])
        return data.reshape(count, _width(code)) if _width(code) > 1 else data


def loads(data: bytes) -> CastNode:
    if len(data) < _FILE.size or data[:_FILE.size] != HEADER:
        raise ValueError("Expected CAST v1 with one root")
    root, end = CastNode.read(data, _FILE.size)
    if root.kind != b"root" or end != len(data):
        raise ValueError("Invalid CAST root or trailing data")
    return root


def load(path: Path) -> CastNode:
    return loads(read_bytes(path, 256 << 20))


def require_z_up(root: CastNode):
    if any(n.kind == b"meta" and "up" in n.props and n.text("up").lower() != "z"
           for n in root.children):
        raise ValueError("Export a Z-up CAST animation or model")


def animation_info(anim: CastNode) -> dict:
    rate = anim.array("fr")
    if rate.shape != (1,) or not 0.001 <= rate[0] <= 65535:
        raise ValueError("Invalid CAST frame rate")
    loop = anim.array("lo") if "lo" in anim.props else np.array([0])
    if loop.shape != (1,) or loop[0] not in (0, 1):
        raise ValueError("Invalid CAST loop flag")
    tracks, notes, last = set(), [], 0
    for node in anim.children:
        if node.kind == b"skel":
            tracks.update(b.text("n") for b in node.children if b.kind == b"bone")
        if node.kind not in (b"curv", b"ntif"):
            continue
        frames = node.array("kb")
        if frames.ndim != 1 or frames.dtype.kind != "u" or not len(frames):
            raise ValueError("Expected unsigned CAST frame indices")
        last = max(last, int(frames.max()))
        if node.kind == b"curv":
            if np.any(frames[1:] <= frames[:-1]):
                raise ValueError("CAST curve frames must increase")
            tracks.add(node.text("nn"))
        else:
            name = node.text("n")
            if (not name.strip() or len(name.encode()) > 1024
                    or len(notes) + len(frames) > 4097):
                raise ValueError("Invalid event name or too many CAST events")
            notes.extend([name, int(f)] for f in frames)
    return {"fps": float(rate[0]), "loop": bool(loop[0]), "last_frame": last,
            "tracks": sorted(tracks), "notes": notes}


def describe(root: CastNode) -> dict:
    result = {"format": "CAST", "models": [], "animations": []}
    for node in root.children:
        name = node.text("n") if "n" in node.props else None
        if node.kind == b"modl":
            result["models"].append({
                "name": name,
                "bones": [b.text("n") for s in node.children if s.kind == b"skel"
                          for b in s.children if b.kind == b"bone"],
                "meshes": sum(c.kind == b"mesh" for c in node.children),
                "materials": [c.text("n") for c in node.children if c.kind == b"matl"],
            })
        elif node.kind == b"anim":
            result["animations"].append({"name": name, **animation_info(node)})
    return result
