"""Generate sample projects from synthetic inputs."""

import json
import math
import struct
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from scipy.spatial.transform import Rotation

from . import motion, tracks


def _triangle():
    points = struct.pack("<9f", -1, 0, 0, 1, 0, 0, 0, 2, 0)
    doc = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        "buffers": [{"byteLength": len(points)}],
        "bufferViews": [{"buffer": 0, "byteLength": len(points)}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3,
                       "type": "VEC3", "min": [-1, 0, 0], "max": [1, 2, 0]}],
    }
    body = json.dumps(doc).encode()
    body += b" " * (-len(body) % 4)
    return (struct.pack("<4s4I", b"glTF", 2, len(body) + len(points) + 28, len(body), 0x4E4F534A)
            + body + struct.pack("<I4s", len(points), b"BIN\0") + points)


def _bob():
    # Three translation keys over one second, with an event at the apex.
    return (struct.pack("<3H2BH", 19, 31, 1, 0, 1, 30) + b"\0\0tag_origin\0"
            + struct.pack("<HH4B6f", 0, 3, 0, 15, 30, 1, 0, 0, 0, 0, 0, 2)
            + bytes([0, 0, 0, 0, 0, 255, 0, 0, 0])
            + b"\x01apex\0" + struct.pack("<H", 15))


def create(root: Path) -> dict:
    (root / "triangle.glb").write_bytes(_triangle())
    (root / "bob.xanim").write_bytes(_bob())
    with wave.open(str(root / "tone.wav"), "wb") as wav:
        wav.setparams((1, 2, 24000, 0, "NONE", "NONE"))
        samples = [round(8000 * math.sin(math.tau * 440 * i / 24000)
                         * math.sin(math.pi * i / 4800) ** 2) for i in range(4800)]
        wav.writeframes(struct.pack("<4800h", *samples))
    sounds = {"samples": {"demo_tone": "tone.wav"}}
    project = {
        "models": {"demo_triangle": "triangle.glb"},
        "animations": {"demo_bob": {"source": "bob.xanim", "cues": {"apex": "demo_peak"}}},
        "sounds": "sounds.json",
    }
    for filename, data in (("sounds.json", sounds), ("project.json", project)):
        (root / filename).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return {"project": "project.json"}


def create_tracks(root: Path) -> dict:
    template = {
        "szInternalName": "sample",
        "szXAnims": dict.fromkeys(tracks.SLOTS, ""),
        "boltAction": True,
        "rechamberWhileAds": False,
        "segmentedReload": False,
        "multipleReload": False,
        "useFastReloadAnims": False,
    }
    controller = "mp/demo_tracks/__init__.lua"
    project = {
        "mod": {"name": "Dial and rotor", "version": "1", "mode": "zm", "ui_scripts": [controller]},
        "animations": {"demo_dial": "dial.cast", "demo_rotor": "rotor.cast"},
        "weapons": {"demo_zm": {
            "template": "base.json",
            "animationTracks": {"dial": "demo_dial", "rotor": "demo_rotor"},
        }},
        "required_functions": ["mods.setviewmodeltime", "mods.setviewmodelrate", "mods.clearviewmodelanim"],
    }
    for part, degrees in (("dial", 120), ("rotor", 360)):
        clip = SimpleNamespace(last=30, fps=30, loop=part == "rotor", notes=[])
        rotation = Rotation.from_euler("z", np.linspace(0, degrees, clip.last + 1), degrees=True)
        poses = {"j_" + part: (np.zeros((1, 3)), rotation)}
        (root / (part + ".cast")).write_bytes(motion.encode("demo_" + part, poses, clip))
    script = root / "ui_scripts" / controller
    script.parent.mkdir(parents=True)
    script.write_bytes(Path(__file__).with_name("demo_tracks.lua").read_bytes())
    for filename, data in (("base.json", template), ("project.json", project)):
        (root / filename).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return {"project": "project.json", "template": "Sample slot table. Supply a full S2 dump before compiling."}
