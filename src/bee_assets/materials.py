"""Stage DDS images and bind their names to slots in S2 material templates."""

import json
import shutil

from .paths import check_keys, input_file, mapping, reference_name

_SLOTS = {"color": 2695565377, "normal": 1507003663, "specular": 887934131, "occlusion": 1610742065}


def _material(base, name, spec):
    check_keys(spec, {"template", "textures"}, "material")
    data = mapping(input_file(base, spec.get("template")))
    table = data.get("textureTable")
    changes = spec.get("textures", {})
    if not isinstance(changes, dict) or not isinstance(table, list):
        raise ValueError("Expected a textureTable array and a textures object")
    slots = {}
    for key, value in changes.items():
        if key not in _SLOTS and not key.isdecimal():
            raise ValueError(f"Unknown texture slot {key!r}")
        slot = _SLOTS[key] if key in _SLOTS else int(key)
        if slot in slots:
            raise ValueError(f"Repeated texture slot {key!r}")
        slots[slot] = value
    refs = {("techset", reference_name(data.get("techniqueSet")))}
    found = set()
    for row in table:
        if not isinstance(row, dict) or type(row.get("nameHash")) is not int:
            raise ValueError("Expected an integer nameHash in the material template")
        key = row["nameHash"]
        if key in slots:
            row["image"] = slots[key]
            found.add(key)
        refs.add(("image", reference_name(row.get("image"))))
    if found != slots.keys():
        raise ValueError(f"Template lacks texture slots {sorted(slots.keys() - found)}")
    data["name"] = name
    return data, refs


def stage(base, cfg, zone):
    for name, file in cfg["images"].items():
        source = input_file(base, file)
        size = source.stat().st_size
        if size > 256 << 20:
            raise ValueError(f"DDS image exceeds 256 MiB: {source}")
        zone.reserve(size)
        with source.open("rb") as stream:
            header = stream.read(128)
            if len(header) < 128 or header[:8] != b"DDS |\0\0\0":
                raise ValueError(f"Invalid DDS header in {source}")
        dest = zone.assets / "images" / (name + ".dds")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
        zone.entries.append(("image", name))
    for name, spec in cfg["materials"].items():
        data, needed = _material(base, name, spec)
        zone.references.update(needed)
        encoded = (json.dumps(data, allow_nan=False) + "\n").encode()
        zone.write("material", name + ".json", encoded)
        zone.entries.append(("material", name))
