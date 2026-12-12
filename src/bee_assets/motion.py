"""Decode v19 viewmodel animations and write absolute CAST animation curves."""
from __future__ import annotations

import itertools
import struct
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation, Slerp

from .cast import HEADER, CastNode, field, indices
from .paths import read_bytes, reference_name


def _continuous(q):
    """Choose quaternion signs so adjacent keys use the shorter arc."""
    if len(q) > 1:
        flips = np.sum(q[1:] * q[:-1], axis=1) < 0
        q[1:] *= np.cumprod(np.where(flips, -1, 1))[:, None]
    return q


class _Reader:
    def __init__(self, data):
        self.data = data
        self.pos = 0

    def read(self, fmt):
        fmt = struct.Struct("<" + fmt)
        if self.pos + fmt.size > len(self.data):
            raise ValueError(f"Truncated animation at byte {self.pos}")
        values = fmt.unpack_from(self.data, self.pos)
        self.pos += fmt.size
        return values

    def string(self):
        end = self.data.find(b"\0", self.pos, self.pos + 1025)
        if end < 0:
            raise ValueError("Animation string is unterminated or exceeds 1024 bytes")
        value = self.data[self.pos:end].decode()
        self.pos = end + 1
        return value

    def keys(self, last):
        n, = self.read("H")
        if n > last + 1:
            raise ValueError("Too many keyframes")
        if n <= 1 or n == last + 1:
            return list(range(n))
        keys = list(self.read(str(n) + ("B" if last < 256 else "H")))
        if keys != sorted(set(keys)) or keys[-1] > last:
            raise ValueError("Invalid keyframe order or range")
        return keys


class Clip:
    def __init__(self, path: Path):
        reader = _Reader(read_bytes(path, 32 << 20))
        version, count, bones, flags, kind, self.fps = reader.read("3H2BH")
        if version != 19 or flags not in (0, 1) or kind != 1:
            raise ValueError("Expected a v19 type 1 animation")
        if not self.fps or not count or not bones:
            raise ValueError("Animation needs frames, bones and a positive rate")
        self.loop = bool(flags)
        self.last = count if self.loop else count - 1
        if bones > 4096 or bones * (self.last + 1) > 2_000_000:
            raise ValueError("Animation exceeds 4096 bones or 2000000 bone samples")
        mask = (bones + 7) // 8
        flip, half = [int.from_bytes(reader.read(f"{mask}s")[0], "little") for _ in range(2)]
        names = [reader.string() for _ in range(bones)]
        if "" in names or len({name.casefold() for name in names}) != bones:
            raise ValueError("Empty or duplicate bone name")
        self.tracks = {}
        for i, name in enumerate(names):
            qi = reader.keys(self.last)
            q = np.zeros((len(qi), 4))
            if qi:
                width = 1 if (half >> i) & 1 else 3
                values = reader.read(f"{width * len(qi)}h")
                q[:, 3 - width:3] = np.array(values).reshape(-1, width) / 32767
                q[:, 3] = np.sqrt(np.maximum(0, 1 - (q * q).sum(axis=1)))
                if (flip >> i) & 1:
                    q *= -1
                _continuous(q)
                q /= np.linalg.norm(q, axis=1)[:, None]
            ti = reader.keys(self.last)
            t = np.empty((0, 3))
            if len(ti) == 1:
                t = np.array([reader.read("3f")])
            elif ti:
                small, = reader.read("B")
                if small not in (0, 1):
                    raise ValueError("Unknown translation encoding")
                mins, size = np.array(reader.read("6f")).reshape(2, 3)
                values = reader.read(str(len(ti) * 3) + ("B" if small else "H"))
                t = mins + np.array(values).reshape(-1, 3) * size / (255 if small else 65535)
            if not np.isfinite(t).all():
                raise ValueError(f"Non-finite translation on {name}")
            self.tracks[name] = (qi, q, ti, t)
        self.notes = [(reader.string(), reader.read("H")[0]) for _ in range(reader.read("B")[0])]
        if any(frame > self.last for _, frame in self.notes):
            raise ValueError("Animation event past final frame")
        if reader.pos != len(reader.data):
            raise ValueError(f"Trailing animation data at byte {reader.pos}")

    def describe(self):
        return {"format": "v19", "fps": self.fps, "loop": self.loop,
                "last_frame": self.last, "bones": list(self.tracks), "notes": self.notes}


def samples(clip: Clip, name: str, default=None):
    if name not in clip.tracks:
        return default
    qi, q, ti, t = clip.tracks[name]
    at = np.arange(clip.last + 1)
    if len(qi) >= 2:
        rot = Slerp(qi, Rotation.from_quat(q))(at.clip(qi[0], qi[-1]))
    else:
        rot = Rotation.from_quat(np.tile(q[0] if qi else [0, 0, 0, 1], (len(at), 1)))
    pos = np.column_stack([np.interp(at, ti, line) for line in t.T]) if ti else np.zeros((len(at), 3))
    return pos, rot


def rest(track):
    return track[0][0], track[1][0]


def encode(name, poses, clip, fps=None, loop=None, cues=None):
    """Encode a CAST animation with an optional cue map and a final end marker."""
    fps = clip.fps if fps is None else fps
    loop = clip.loop if loop is None else loop
    reference_name(name)
    if type(fps) not in (int, float) or not 0.001 <= fps <= 65535:
        raise ValueError("fps must be between 0.001 and 65535")
    if not isinstance(loop, bool):
        raise ValueError("loop must be a boolean")
    if not poses:
        raise ValueError("No animation tracks selected")
    ids = itertools.count()

    def node(kind, parent=None, fields=None, **strings):
        item = CastNode(kind.encode(), next(ids), fields or {}, [])
        for key, text in strings.items():
            item.set_text(key, text)
        if parent:
            parent.children.append(item)
        return item

    root = node("root")
    node("meta", root, a="zonetool", s=name, up="z")
    anim = node("anim", root, {"fr": field("f", fps), "lo": field("b", int(loop))}, n=name)
    skel = node("skel", anim)

    def curve(bone, prop, arr):
        if len(arr) not in (1, clip.last + 1) or not np.isfinite(arr).all():
            raise ValueError(f"Invalid {prop} curve on {bone}")
        if np.max(np.abs(arr - arr[0])) < 0.00003:
            arr = arr[:1]
        fmt = "4v" if prop == "rq" else "f"
        node("curv", anim, {"kb": indices(np.arange(len(arr))), "kv": field(fmt, arr)},
             nn=bone, kp=prop, m="absolute")

    for bone in sorted(poses):
        if len(bone.encode()) > 1024:
            raise ValueError("Bone name exceeds 1024 bytes")
        pos, rot = poses[bone]
        q = np.atleast_2d(rot.as_quat())
        if not np.isfinite(pos).all() or not np.isfinite(q).all():
            raise ValueError(f"Non-finite pose on {bone}")
        if q[0, 3] < 0:
            q = -q
        _continuous(q)
        has_q = np.max(abs(q[:, :3])) > 0.00001
        has_t = np.max(abs(pos)) > 0.00005
        if not (has_q or has_t):
            node("bone", skel, {"p": field("i", 0xffffffff)}, n=bone)
        if has_q:
            curve(bone, "rq", q)
        if has_t:
            for axis, val in zip("xyz", np.atleast_2d(pos).T):
                curve(bone, "t" + axis, val)
    for key, frame in clip.notes:
        event = key if cues is None else cues.get(key)
        if event and event != "end":
            if len(event.encode()) > 1024:
                raise ValueError("Animation event exceeds 1024 bytes")
            node("ntif", anim, {"kb": indices([frame])}, n=event)
    node("ntif", anim, {"kb": indices([clip.last])}, n="end")
    return HEADER + root.encode()


def convert(path: Path, *, name: str, idle=None, reference=None, skeleton=None,
            config=None, fps=None, loop=None, cues=None) -> bytes:
    clip = Clip(path)
    if (idle is None) != (reference is None):
        raise ValueError("Retargeting requires both idle and reference")
    if idle is None:
        if config is not None or skeleton is not None:
            raise ValueError("Rig settings require idle and reference")
        poses = {bone: samples(clip, bone) for bone in clip.tracks}
    else:
        from .rig import retarget

        poses = retarget(clip, Clip(idle), reference, skeleton=skeleton, config=config)
    return encode(name, poses, clip, fps, loop, cues)
