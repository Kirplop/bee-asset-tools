"""Apply typed overrides to S2 weapon templates and stage mod files."""

import json
import math
import re
from copy import deepcopy

from . import tracks
from .paths import asset_name, check_keys, input_file, mapping, read_bytes, reference_name


def _patch(value, changes, field):
    if isinstance(value, dict):
        check_keys(changes, value.keys(), field)
        for key, item in changes.items():
            value[key] = _patch(value[key], item, f"{field}.{key}")
    elif isinstance(value, list):
        if isinstance(changes, list) and len(changes) == len(value):
            changes = {str(i): v for i, v in enumerate(changes)}
        if not isinstance(changes, dict):
            raise ValueError(f"{field} requires {len(value)} elements or an index map")
        for key, item in changes.items():
            if not re.fullmatch(r"0|[1-9][0-9]{0,8}", key) or int(key) >= len(value):
                raise ValueError(f"Invalid index {key!r} in {field}")
            value[int(key)] = _patch(value[int(key)], item, f"{field}[{key}]")
    elif type(value) is type(changes) or (type(value) is float and type(changes) is int):
        return changes
    else:
        raise ValueError(f"{field} requires {type(value).__name__}")
    return value


def _validate(value, field):
    if isinstance(value, (dict, list)):
        for key, item in (value.items() if isinstance(value, dict) else enumerate(value)):
            _validate(item, f"{field}.{key}")
    elif isinstance(value, str) and value:
        if field.endswith(".szDisplayName"):
            if len(value) > 255 or not value.isprintable():
                raise ValueError(f"Invalid display name in {field}")
        elif value.startswith("#") and re.search(r"\.notetrackFXMap\.[0-9]+\.Key\Z", field):
            asset_name(value[1:])
        else:
            reference_name(value)
    elif type(value) is int and not -(1 << 31) <= value < (1 << 32):
        raise ValueError(f"Integer out of range in {field}")
    elif type(value) is float and (not math.isfinite(value) or abs(value) > 3.4028234e38):
        raise ValueError(f"Float out of range in {field}")


def weapon(base, name, spec, clips, aimed_release):
    asset_name(name)
    fields = {"template", "overrides"}
    if isinstance(spec, dict) and "animationTracks" in spec:
        fields.update(("animationTracks", "trackMode", "idle", "emptyIdle"))
    check_keys(spec, fields, "weapon")
    data = mapping(input_file(base, spec.get("template")))
    if not isinstance(data.get("szInternalName"), str):
        raise ValueError(f"Missing szInternalName in template for {name}")
    data["szInternalName"] = name
    profiles = {}
    try:
        if "animationTracks" in spec:
            template = deepcopy(data)
        _patch(data, spec.get("overrides", {}), name)
        if data["szInternalName"] != name:
            raise ValueError(f"Conflicting szInternalName for {name}")
        if "animationTracks" in spec:
            profiles = tracks.allocate(template, data, spec, clips, aimed_release)
        _validate(data, name)
    except RecursionError as exc:
        raise ValueError(f"Excessive nesting in {name}") from exc
    return (json.dumps(data, allow_nan=False, indent=2) + "\n").encode(), profiles


def _sustained_fire(settings):
    check_keys(settings, {"aimedRelease", "emptyReload", "surfaceEffects"}, "sustainedFire")
    for key in ("aimedRelease", "emptyReload"):
        names = settings.get(key, [])
        if not isinstance(names, list) or len(names) > 8192:
            raise ValueError(f"Expected a list of weapon names for {key}")
        for name in names:
            if not isinstance(name, str):
                raise ValueError(f"Invalid weapon name for {key}")
            asset_name(name.removesuffix(":alt"))
    surfaces = settings.get("surfaceEffects", {})
    if not isinstance(surfaces, dict):
        raise ValueError("Expected an object for surfaceEffects")
    for beam, effects in surfaces.items():
        reference_name(beam)
        if effects is not False:
            check_keys(effects, {"floor", "wall", "ceiling"}, "surfaceEffects")
            for effect in effects.values():
                if effect is not False:
                    reference_name(effect)
    return settings


def stage_mod(base, root, spec):
    check_keys(spec, {"name", "mode", "version", "scripts", "ui_scripts", "sustainedFire"}, "mod")
    meta = {}
    for key in ("name", "mode", "version"):
        value = spec.get(key)
        if not isinstance(value, str) or not value.strip() or not value.isprintable() or len(value) > 128:
            raise ValueError(f"Invalid mod {key}")
        meta[key] = value
    if "sustainedFire" in spec:
        meta["sustainedFire"] = _sustained_fire(spec["sustainedFire"])
    scripts = spec.get("scripts", [])
    ui_scripts = spec.get("ui_scripts", [])
    if not isinstance(scripts, list) or not isinstance(ui_scripts, list):
        raise ValueError("Expected arrays for scripts and ui_scripts")
    if len(scripts) + len(ui_scripts) > 1024:
        raise ValueError("Expected at most 1024 scripts in total")
    budget = 32 << 20
    for folder, suffix, names in (("scripts", ".gsc", scripts), ("ui_scripts", ".lua", ui_scripts)):
        seen = set()
        for name in names:
            asset_name(name, nested=True)
            if not name.endswith(suffix) or name.casefold() in seen:
                raise ValueError(f"Invalid or duplicate {suffix[1:].upper()} script {name!r}")
            seen.add(name.casefold())
            path = f"{folder}/{name}"
            if folder == "ui_scripts" and len(path) > 180:
                raise ValueError(f"UI script path exceeds 180 bytes: {path!r}")
            data = read_bytes(input_file(base, path), 1 << 20)
            budget -= len(data)
            if budget < 0 or b"\0" in data or not data.decode("utf-8-sig").strip():
                raise ValueError(f"Invalid or oversized script collection at {name!r}")
            target = root / path
            target.parent.mkdir(exist_ok=True, parents=True)
            target.write_bytes(data)
    return meta
