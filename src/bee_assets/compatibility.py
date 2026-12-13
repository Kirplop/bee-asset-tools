"""Check declared script requirements and external assets against local inventories."""
import csv
import re
from pathlib import Path

from .paths import check_keys, linked, mapping


class IncompatibleTarget(ValueError):
    def __init__(self, report):
        super().__init__("Some requirements are missing or unchecked")
        self.report = report


def _local(path):
    path = Path(path)
    if path.drive.startswith("\\\\") or linked(path) or not path.is_file():
        raise ValueError("Choose a regular local inventory file")
    return path


def _functions(names):
    if not isinstance(names, list) or len(names) > 16384:
        raise ValueError("Expected an array of at most 16384 script function names")
    result = set()
    for name in names:
        if (not isinstance(name, str) or len(name) > 128
                or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*(?:\.[A-Za-z_][A-Za-z_0-9]*)*", name)):
            raise ValueError(f"Invalid script function name {name!r}")
        result.add(name if "." in name else name.lower())
    return result


def _check(required, missing):
    if not required:
        status = "not_required"
    elif missing is None:
        status = "unchecked"
    else:
        status = "missing" if missing else "passed"
    return {"status": status, "missing": None if missing is None else sorted(missing)}


def functions(project, extra, runtime):
    required = _functions(project.get("required_functions", [])) | _functions(list(extra))
    missing = None
    if runtime is not None:
        profile = mapping(_local(runtime))
        check_keys(profile, {"functions"}, "runtime")
        missing = required - _functions(profile.get("functions"))
    mod = project.get("mod", {})
    tracks = any(isinstance(item, dict) and "animationTracks" in item
                 for item in project.get("weapons", {}).values())
    if not required and "required_functions" not in project and (mod.get("scripts") or mod.get("ui_scripts") or tracks):
        return {"required": None, "status": "unchecked", "missing": None}
    return {"required": sorted(required), **_check(required, missing)}


def _definitions(path):
    with path.open("rb") as stream:
        for line, raw in enumerate(iter(lambda: stream.readline(16385), b""), 1):
            if len(raw) > 16384:
                raise ValueError(f"Inventory row {line} exceeds 16 KiB")
            text = raw.decode("utf-8-sig").strip()
            if not text or text.startswith(("#", "//")):
                continue
            try:
                row = next(csv.reader([text], strict=True))
            except csv.Error as exc:
                raise ValueError(f"Invalid CSV on inventory row {line}") from exc
            # ZoneTool lists dependencies as type,,name. Only definitions supply an asset.
            if len(row) == 3 and not row[1] and row[0] and row[2]:
                continue
            if len(row) != 2 or not all(row):
                raise ValueError(f"Expected type,name or type,,name on inventory row {line}")
            yield row[0].lower(), row[1]


def references(external, inventories):
    if len(inventories) > 64:
        raise ValueError("Choose at most 64 asset inventories")
    missing = set(map(tuple, external)) if inventories else None
    budget = 128 << 20
    for source in inventories:
        path = _local(source)
        budget -= path.stat().st_size
        if budget < 0:
            raise ValueError("Asset inventories exceed 128 MiB")
        missing.difference_update(_definitions(path))
    result = _check(external, missing)
    if missing is not None:
        result["missing"] = [list(pair) for pair in result["missing"]]
    return {"inventories": len(inventories), **result}
