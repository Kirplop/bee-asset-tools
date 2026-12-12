"""Sample a skinned GLB animation in the same joint space as the model exporter."""

import math

import numpy as np
from scipy.spatial.transform import Rotation

from .model import _index, _load, _vector
from .motion import check_size


def describe(scene):
    result = []
    for anim in scene.doc.get("animations", []):
        if not isinstance(anim, dict) or not isinstance(anim.get("channels"), list):
            raise ValueError("Expected a GLB animation with a channel list")
        result.append({"name": anim.get("name"), "channels": len(anim["channels"])})
    return result


def read(path, fps):
    if type(fps) not in (int, float) or not 0.001 <= fps <= 65535:
        raise ValueError("fps must be between 0.001 and 65535")
    scene = _load(path)
    try:
        return _tracks(scene, fps)
    except (KeyError, IndexError, TypeError, AttributeError, ArithmeticError) as exc:
        raise ValueError(f"Invalid GLB animation ({exc})") from exc


def _tracks(scene, fps):
    animations = scene.doc.get("animations", [])
    if not scene.joints or len(animations) != 1:
        raise ValueError("Export a skinned GLB with one animation")
    if len({name.casefold() for name in scene.names}) != len(scene.names):
        raise ValueError("Duplicate GLB joint name")
    anim = _index(0, animations)
    channels = anim["channels"]
    if not isinstance(channels, list) or not 1 <= len(channels) <= 2 * len(scene.joints):
        raise ValueError("Invalid GLB animation channels")
    curves, last, total = {}, 0, 0
    for channel in channels:
        target = channel["target"]
        joint, prop = target["node"], target["path"]
        if type(joint) is not int or joint not in scene.joints:
            raise ValueError("GLB animation must target skin joints")
        if prop not in ("rotation", "translation") or (joint, prop) in curves:
            raise ValueError(f"Unsupported or duplicate GLB animation channel {prop}")
        node = scene.doc["nodes"][joint]
        if "matrix" in node or node.get("scale", [1, 1, 1]) != [1, 1, 1]:
            raise ValueError("Apply scale and expand matrices on animated GLB joints")
        sampler = _index(channel["sampler"], anim["samplers"])
        mode = sampler.get("interpolation", "LINEAR")
        if mode not in ("LINEAR", "STEP"):
            raise ValueError("GLB animation requires LINEAR or STEP interpolation")
        count = scene._count(sampler["input"])
        total += count
        if count > 65536 or total > 4_000_000:
            raise ValueError("Too many GLB animation keys")
        times = scene._array(sampler["input"], "SCALAR").ravel()
        if times[0] < 0 or np.any(times[1:] <= times[:-1]):
            raise ValueError("GLB animation times must be nonnegative and strictly increasing")
        frames = times.astype(float) * fps
        # GLB stores seconds as float32, even for keys exactly on a frame.
        nearest = frames.round()
        snapped = np.where(np.isclose(frames, nearest, rtol=6e-8, atol=0), nearest, frames)
        if np.all(snapped[1:] > snapped[:-1]):
            frames = snapped
        last = max(last, math.ceil(frames[-1]))
        check_size(len(scene.joints), last)
        shape = "VEC4" if prop == "rotation" else "VEC3"
        values = scene._array(sampler["output"], shape, expected=count)
        if prop == "rotation" and not np.allclose(np.linalg.norm(values, axis=1), 1, atol=1e-3):
            raise ValueError("GLB rotation keys must be unit quaternions")
        curves[joint, prop] = frames, values, mode

    def keys(joint, prop):
        frames, values, mode = curves[joint, prop]
        if mode == "STEP":
            at = np.arange(last + 1)
            values = values[(np.searchsorted(frames, at, side="right") - 1).clip(min=0)]
            return at.tolist(), values
        return frames.tolist(), values

    tracks = {}
    for joint, idx in scene.joints.items():
        name, _, local = scene.bones[idx]
        qi, ti = [0], [0]
        q = Rotation.from_matrix(local[None, :3, :3])
        t = local[None, :3, 3]
        node = scene.doc["nodes"][joint]
        # The exported joint includes static ancestors and the root's Z-up transform.
        if (joint, "translation") in curves or (joint, "rotation") in curves:
            rest = Rotation.from_quat(_vector(node.get("rotation", [0, 0, 0, 1]), 4))
            parent = q[0] * rest.inv()
            if (joint, "translation") in curves:
                ti, positions = keys(joint, "translation")
                t = t + parent.apply(positions - _vector(node.get("translation", [0, 0, 0]), 3))
            if (joint, "rotation") in curves:
                qi, rotations = keys(joint, "rotation")
                q = parent * Rotation.from_quat(rotations)
        tracks[name] = qi, q.as_quat(), ti, t
    return last, tracks
