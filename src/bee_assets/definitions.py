"""Apply typed overrides to S2 weapon templates and stage mod files."""

import json
import math
import re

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
        else:
            reference_name(value)
    elif type(value) is int and not -(1 << 31) <= value < (1 << 32):
        raise ValueError(f"Integer out of range in {field}")
    elif type(value) is float and (not math.isfinite(value) or abs(value) > 3.4028234e38):
        raise ValueError(f"Float out of range in {field}")


def weapon(base, name, spec):
    asset_name(name)
    check_keys(spec, {"template", "overrides"}, "weapon")
    data = mapping(input_file(base, spec.get("template")))
    if not isinstance(data.get("szInternalName"), str):
        raise ValueError(f"Missing szInternalName in template for {name}")
    data["szInternalName"] = name
    try:
        _patch(data, spec.get("overrides", {}), name)
        if data["szInternalName"] != name:
            raise ValueError(f"Conflicting szInternalName for {name}")
        _validate(data, name)
    except RecursionError as exc:
        raise ValueError(f"Excessive nesting in {name}") from exc
    return (json.dumps(data, allow_nan=False, indent=2) + "\n").encode()


def stage_mod(base, root, spec):
    check_keys(spec, {"name", "mode", "version", "scripts"}, "mod")
    meta = {}
    for key in ("name", "mode", "version"):
        value = spec.get(key)
        if not isinstance(value, str) or not value.strip() or not value.isprintable() or len(value) > 128:
            raise ValueError(f"Invalid mod {key}")
        meta[key] = value
    scripts = spec.get("scripts", [])
    if not isinstance(scripts, list) or len(scripts) > 1024:
        raise ValueError("Expected an array of at most 1024 scripts")
    seen = set()
    budget = 32 << 20
    for name in scripts:
        asset_name(name, nested=True)
        if not name.endswith(".gsc") or name.casefold() in seen:
            raise ValueError(f"Invalid or duplicate GSC script {name!r}")
        seen.add(name.casefold())
        data = read_bytes(input_file(base, "scripts/" + name), 1 << 20)
        budget -= len(data)
        if budget < 0 or b"\0" in data or not data.decode("utf-8-sig").strip():
            raise ValueError(f"Invalid or oversized script collection at {name!r}")
        target = root / "scripts" / name
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_bytes(data)
    (root / "meta.json").write_text(json.dumps(meta) + "\n", encoding="utf-8")
