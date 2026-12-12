"""Transfer viewmodel motion to a CAST reference skeleton."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation

from .cast import load
from .motion import Clip, rest, samples

Pose = tuple[np.ndarray, Rotation]


def _read_reference(path):
    nodes = [n for n in load(path).children if n.kind in (b"anim", b"modl")]
    if len(nodes) != 1:
        raise ValueError("Expected one reference animation or model")
    channels = {}
    for node in nodes[0].children:
        if node.kind == b"skel":
            for bone in node.children:
                if bone.kind != b"bone":
                    continue
                values = channels.setdefault(bone.text("n"), {})
                for key, names in (("lp", ("tx", "ty", "tz")), ("lr", ("rq",))):
                    if key in bone.props:
                        vec = bone.array(key)
                        if vec.shape != (1, 3 if key == "lp" else 4):
                            raise ValueError(f"Invalid reference bone property {key}")
                        for name, value in zip(names, vec[0] if key == "lp" else vec):
                            values.setdefault(name, value)
        if node.kind == b"curv":
            key = node.text("kp")
            if key not in ("tx", "ty", "tz", "rq"):
                continue
            if "m" in node.props and node.text("m") != "absolute":
                raise ValueError("Reference curves must use absolute local transforms")
            data = node.array("kv")
            if not len(data) or data.shape[1:] != ((4,) if key == "rq" else ()):
                raise ValueError(f"Invalid reference curve {key}")
            channels.setdefault(node.text("nn"), {})[key] = data[0]

    result = {}
    for name, values in channels.items():
        xyz = np.array([values.get("t" + axis, 0) for axis in "xyz"], float)
        q = values.get("rq", [0, 0, 0, 1])
        if not np.isfinite(xyz).all() or not np.isfinite(q).all():
            raise ValueError(f"Nonfinite reference pose for {name}")
        result[name] = xyz, Rotation.from_quat(q)
    return result


def _names(key, items):
    if not isinstance(items, list) or any(
            not isinstance(n, str) or not n.strip() or len(n) > 256 for n in items):
        raise ValueError(f"{key} must be a list of bone names")
    if len({n.casefold() for n in items}) != len(items):
        raise ValueError(f"Duplicate name in {key}")
    return items


def _mapping(key, items):
    if not isinstance(items, dict):
        raise ValueError(f"{key} must be a name mapping")
    _names(key, list(items))
    _names(key, list(items.values()))
    return items


def _rename(data, mapping):
    result = {mapping.get(k, k): v for k, v in data.items()}
    if len({k.casefold() for k in result}) != len(data):
        raise ValueError("Bone rename collides with an existing bone")
    return result


def _local(clip, idle, base, config):
    scale = config.get("scale", 1)
    if type(scale) not in (int, float) or not 0 < scale < float("inf"):
        raise ValueError("scale must be positive and finite")
    shared = clip.tracks.keys() & idle.tracks.keys() & base.keys()
    mapping = _mapping("map", config.get("map", {k: k for k in sorted(shared)}))
    if not mapping:
        raise ValueError("No common bones. Supply a non-empty map")
    out = {}
    for src, dst in mapping.items():
        if src not in clip.tracks or src not in idle.tracks:
            raise ValueError(f"Missing clip or idle track {src}")
        p, r = samples(clip, src)
        p0, r0 = rest(samples(idle, src))
        origin, neutral = base[dst]
        out[dst] = origin + (p - p0) * scale, neutral * r0.inv() * r
    return out


def _frame(x, y):
    def unit(v):
        length = np.linalg.norm(v, axis=-1, keepdims=True)
        if np.any(length < 1e-6):
            raise ValueError("Degenerate arm pose. Check bone lengths and elbow bend")
        return v / length

    x = unit(x)
    z = unit(np.cross(x, y))
    return Rotation.from_matrix(np.stack([x, np.cross(z, x), z], axis=-1))


def _compose(parent, child):
    p, r = parent
    v, q = child
    return p + r.apply(v), r * q


def _relative(parent, child):
    p, r = parent
    v, q = child
    return r.inv().apply(v - p), r.inv() * q


def _identity():
    return np.zeros(3), Rotation.identity()


def _assign(out, name, pose):
    if name in out:
        raise ValueError(f"Overlapping rig tracks for {name}")
    out[name] = pose


def _arm(side, spine, digits, joints, attachment, base, track, out):
    clav, shoulder, elbow, wrist = [f"j_{part}_{side}" for part in
                                    ("clavicle", "shoulder", "elbow", "wrist")]
    _assign(out, clav, base[clav])
    anchor = _compose(spine, base[clav])

    src = track(shoulder)
    mid = _compose(src, track(elbow))
    hand = _compose(mid, track(wrist))
    target = _compose(anchor, base[shoulder])
    bent = _compose(target, base[elbow])
    grip = _compose(bent, base[wrist])

    # Transfer the bend plane, then solve backwards from the desired hand position.
    upper = _frame(mid[0] - src[0], hand[0] - mid[0])
    lower = _frame(hand[0] - mid[0], src[0] - mid[0])
    qa = upper * _frame(bent[0] - target[0], grip[0] - bent[0]).inv() * target[1]
    qb = lower * _frame(grip[0] - bent[0], target[0] - bent[0]).inv() * bent[1]
    pb = hand[0] - qb.apply(base[wrist][0])
    pa = pb - qa.apply(base[elbow][0])
    _assign(out, shoulder, _relative(anchor, (pa, qa)))
    _assign(out, elbow, (base[elbow][0], qa.inv() * qb))

    source_points, target_points = [], []
    for digit in digits:
        source_points.append(track(f"j_{digit}_{side}_0", neutral=True)[0])
        meta = base.get(f"j_meta{digit}_{side}_1", _identity())
        target_points.append(_compose(meta, base[f"j_{digit}_{side}_1"])[0])
    axis = Rotation.identity()
    if digits:
        if min(np.linalg.matrix_rank(points) for points in (source_points, target_points)) < 2:
            raise ValueError("Palm alignment needs at least two non-collinear digit offsets")
        axis = Rotation.align_vectors(source_points, target_points)[0]
    palm = hand[0], hand[1] * axis
    _assign(out, wrist, _relative((pb, qb), palm))
    check = anchor
    for name in (shoulder, elbow, wrist):
        check = _compose(check, out[name])
    if not np.allclose(check[0], hand[0], rtol=0, atol=1e-4):
        raise ValueError(f"Hand placement failed for {wrist}")
    if attachment:
        _assign(out, attachment, _relative(palm, out["tag_weapon"]))
    for name in (f"j_shouldertwist_{side}", f"j_wristfronttwist1_{side}"):
        if name in base:
            _assign(out, name, base[name])

    for digit in digits:
        meta = f"j_meta{digit}_{side}_1"
        if meta in base:
            _assign(out, meta, base[meta])
        current = neutral = Rotation.identity()
        dest = previous = base.get(meta, _identity())[1]
        for i in range(joints):
            src_name = f"j_{digit}_{side}_{i}"
            dst_name = f"j_{digit}_{side}_{i + 1}"
            start = track(src_name, neutral=True)
            current = current * track(src_name, default=start)[1]
            neutral = neutral * start[1]
            dest = dest * base[dst_name][1]
            orientation = axis.inv() * current * neutral.inv() * axis * dest
            _assign(out, dst_name, (base[dst_name][0], previous.inv() * orientation))
            previous = orientation


def _s2(clip, idle, base, skeleton, config):
    source = _mapping("source", config.get("source", {}))
    target = _mapping("target", config.get("target", {}))
    inverse = {v: k for k, v in target.items()}
    base = _rename(base, inverse)
    sides = _names("sides", config.get("sides", ["le", "ri"]))
    torso = _names("torso", config.get("torso", ["j_mainroot", "j_spinelower", "j_spineupper"]))
    digits = _names("digits", config.get("digits", ["index", "mid", "pinky", "ring", "thumb"]))
    joints = config.get("finger_joints", 3)
    if type(joints) is not int or not 1 <= joints <= 32:
        raise ValueError("finger_joints must be between 1 and 32")
    tags = _mapping("attachments", config.get("attachments", {
        "le": "tag_weapon_left", "ri": "tag_weapon_right",
    }))
    keep = set(_names("passthrough", config.get("passthrough", ["tag_camera"])))
    sources = {}

    def track(key, *, neutral=False, default=None):
        name = source.get(key, key)
        if sources.setdefault(name.casefold(), key) != key:
            raise ValueError(f"Overlapping source tracks for {name}")
        value = samples(idle if neutral else clip, name, default)
        if value is None:
            raise ValueError(f"Missing {'idle' if neutral else 'clip'} track {name}")
        return rest(value) if neutral else value

    if len(clip.tracks) == 1 and source.get("tag_torso", "tag_torso") in clip.tracks:
        return {target.get("tag_torso", "tag_torso"): track("tag_torso")}
    out = {"tag_weapon": track("tag_weapon")}
    if skeleton is None:
        names = {v: k for k, v in source.items()}
        keep.update(names.get(n, n) for n in clip.tracks if not names.get(n, n).startswith("j_"))
    else:
        keep.update(inverse.get(name, name) for name in skeleton)
    for name in sorted(keep - {"tag_weapon"}):
        if source.get(name, name) in clip.tracks:
            _assign(out, name, track(name))
    spine = _identity()
    if sides:
        for name in torso:
            _assign(out, name, base[name])
            spine = _compose(spine, base[name])
    for side in sides:
        _arm(side, spine, digits, joints, tags.get(side), base, track, out)
    return _rename(out, target)


def retarget(clip: Clip, idle: Clip, reference: Path, *, skeleton: list[str] | None = None,
             config: dict | None = None) -> dict[str, Pose]:
    """Return absolute local pose tracks using an S2 arm rig or local rest deltas."""
    if config is None:
        config = {}
    if not isinstance(config, dict):
        raise ValueError("Rig configuration must be a JSON object")
    mode = config.get("mode", "s2")
    keys = {"s2": {"source", "target", "torso", "sides", "digits", "finger_joints",
                   "attachments", "passthrough"}, "local": {"map", "scale"}}
    if not isinstance(mode, str) or mode not in keys:
        raise ValueError("Rig mode must be 's2' or 'local'")
    unknown = config.keys() - keys[mode] - {"mode"}
    if unknown:
        raise ValueError(f"Unknown {mode} rig options: {sorted(unknown)}")
    try:
        base = _read_reference(reference)
    except KeyError as exc:
        raise ValueError(f"Missing CAST reference property {exc}") from exc
    try:
        if mode == "local":
            return _local(clip, idle, base, config)
        return _s2(clip, idle, base, skeleton, config)
    except KeyError as exc:
        raise ValueError(f"Missing reference bone {exc}") from exc
