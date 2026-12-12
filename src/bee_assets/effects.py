"""Build S2 one-shot sprite effects for ZoneTool."""

import math
from struct import Struct, pack, pack_into

from .paths import asset_name, check_keys, reference_name

_HEADER_SIZE = 72
_ELEMENT_SIZE = 360
_VELOCITY = pack("<f144x", 1.0) * 2
_VISUAL = Struct("<15f60x")
_FIELDS = {"material", "color", "size", "opacity", "lifetime", "intensity",
           "position", "flat", "delay"}


def _number(value, label, low, high):
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError(f"{label} must be between {low} and {high}")
    return value


def _vector(value, label, count, low, high):
    if not isinstance(value, list) or len(value) != count:
        raise ValueError(f"{label} requires {count} values")
    return [_number(item, label, low, high) for item in value]


def _sprite(spec):
    check_keys(spec, _FIELDS, "sprite")
    material = reference_name(spec.get("material"))
    color = _vector(spec.get("color"), "color", 3, 0, 1)
    position = _vector(spec.get("position", [0, 0, 0]), "position", 3, -65536, 65536)
    intensity = _number(spec.get("intensity", 1), "intensity", 0, 1024)
    size = spec.get("size")
    if not isinstance(size, list) or not 2 <= len(size) <= 256:
        raise ValueError("size requires 2 to 256 radii")
    size = _vector(size, "size", len(size), 0, 65536)
    opacity = _vector(spec.get("opacity"), "opacity", len(size), 0, 1)
    lifetime = spec.get("lifetime")
    delay = spec.get("delay", 0)
    flat = spec.get("flat", False)
    if type(lifetime) is not int or not 1 <= lifetime <= 120000:
        raise ValueError("lifetime must be an integer from 1 to 120000 ms")
    if type(delay) is not int or not 0 <= delay <= 120000:
        raise ValueError("delay must be an integer from 0 to 120000 ms")
    if type(flat) is not bool:
        raise ValueError("flat must be a boolean")

    element = bytearray(_ELEMENT_SIZE)
    pack_into("<I", element, 0, 0x10000042)
    pack_into("<i", element, 8, 1)
    pack_into("<i", element, 44, delay)
    pack_into("<i", element, 52, lifetime)
    pack_into("<6f", element, 60, position[0], 0, position[1], 0, position[2], 0)
    pack_into("<f", element, 152, math.tau)
    pack_into("<f", element, 172, 0.5)
    pack_into("<II", element, 180, 0x01000004, 0x00010000)
    pack_into("<5B", element, 188, flat, 3, 1, 1, len(size) - 1)
    for offset in (200, 208, 216, 352):
        pack_into("<Q", element, offset, 1)
    pack_into("<f", element, 272, 1)
    pack_into("<3f", element, 308, 50, 1, 1)
    pack_into("<2f", element, 324, -1, 0.5)
    pack_into("<f", element, 344, 1)

    emissive = [channel * intensity for channel in color]
    visual = b"".join(_VISUAL.pack(*color, alpha, *emissive, 0, 0, radius, radius, 0, 0, 0, -1)
                      for alpha, radius in zip(opacity, size, strict=True))
    payload = (pack("<BBI", 8, 1, len(_VELOCITY)) + _VELOCITY
               + pack("<BBI", 8, 1, len(visual)) + visual
               + b"\x07\x01" + material.encode() + b"\0" + b"\x06\0" * 3
               + b"\x08\0\x06\x01\0")
    return element, payload, material


def encode(name: str, elements: list) -> tuple[bytes, set[str]]:
    """Return a ZoneTool FX binary and the materials its sprites reference."""
    asset_name(name, nested=True)
    if not isinstance(elements, list) or not 1 <= len(elements) <= 255:
        raise ValueError(f"{name} requires 1 to 255 sprites")

    records = bytearray()
    payloads = bytearray()
    materials = set()
    runtime_size = _HEADER_SIZE
    for index, spec in enumerate(elements):
        try:
            element, payload, material = _sprite(spec)
        except ValueError as exc:
            raise ValueError(f"{name} sprite {index}: {exc}") from exc
        records.extend(element)
        payloads.extend(payload)
        materials.add(material)
        # Runtime size excludes ZoneTool serialization tags and material names.
        runtime_size += _ELEMENT_SIZE + len(_VELOCITY) + _VISUAL.size * len(spec["size"]) + 1

    header = bytearray(_HEADER_SIZE)
    pack_into("<Q", header, 0, 1)
    pack_into("<I", header, 12, runtime_size)
    pack_into("<I", header, 24, len(elements))
    pack_into("<f", header, 52, 1)
    pack_into("<Q", header, 64, 1)
    data = (pack("<BBI", 8, 1, 1) + header + b"\x06\x01" + name.encode() + b"\0"
            + pack("<BBI", 8, 1, len(elements)) + records + payloads)
    return data, materials
