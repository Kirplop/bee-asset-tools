"""Resolve project inputs and validate names used in ZoneTool files."""
import json
import os
import re
import stat
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path, PureWindowsPath

_root = ContextVar("input_root", default=None)
_observer = ContextVar("input_observer", default=(None, None))
_DEVICE = re.compile(r"con|prn|aux|nul|(?:com|lpt)[0-9¹²³]", re.I)


def identify(path: Path) -> str:
    if not path.is_file():
        raise ValueError(f"Expected a regular file: {path}")
    with path.open("rb") as stream:
        magic = stream.read(4)
    if magic == b"glTF":
        return "glb"
    if magic == b"cast":
        return "CAST"
    if magic == b"RIFF":
        return "wav"
    if magic[:2] == b"\x13\0":
        return "v19"
    if magic == b"\x08\x01\x01\x00":
        return "fx"
    if path.suffix.lower() == ".json":
        return "json"
    raise ValueError(f"Unknown format in {path}. Expected GLB, CAST, WAV, S2 FX, weapon JSON or v19 animation")


def _check_file(path, limit):
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"Expected a regular file: {path}")
    if info.st_size > limit:
        raise ValueError(f"File exceeds {limit} bytes: {path}")
    return info.st_size


def read_bytes(path: Path, limit: int) -> bytes:
    path = Path(path)
    size = _check_file(path, limit)
    with path.open("rb") as stream:
        data = stream.read(size + 1)
    if len(data) != size:
        raise ValueError(f"File size changed during read: {path}")
    return data


@contextmanager
def input_root(directory):
    root = Path(directory).resolve(strict=True)
    if not root.is_dir() or root.drive.startswith("\\\\"):
        raise ValueError("Choose a local input directory")
    token = _root.set(root)
    try:
        yield
    finally:
        _root.reset(token)


def project_root(base):
    return _root.get() or base.resolve(strict=True)


@contextmanager
def observe_inputs(root, observer):
    token = _observer.set((root, observer))
    try:
        yield
    finally:
        _observer.reset(token)


def device_name(name):
    return _DEVICE.fullmatch(name.split(".")[0].rstrip())


def linked(path):
    info = path.lstat()
    return bool(stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def input_file(base: Path, name: str) -> Path:
    """Allow manifest inputs only inside the chosen tree, without following links."""
    if not isinstance(name, str) or not name or "\0" in name:
        raise ValueError("Expected an input file path")
    win = PureWindowsPath(name)
    if (name.startswith(("//", "\\\\")) or win.drive.startswith("\\\\") or (win.drive and not win.root)
            or any(":" in part or device_name(part) for part in win.parts if part != win.anchor)):
        raise ValueError(f"Invalid local file path {name!r}")
    root = project_root(base)
    if root.drive.startswith("\\\\"):
        raise ValueError("Choose a local project directory")
    target = Path(os.path.abspath(base / name))
    if not target.is_relative_to(root):
        raise ValueError(f"Input outside {root}: {name}")
    source_root, observer = _observer.get()
    current = root
    try:
        for part in target.relative_to(root).parts:
            current /= part
            if linked(current):
                raise ValueError(f"Linked input path: {current}")
    except FileNotFoundError as exc:
        relative = target.relative_to(source_root or root).as_posix()
        raise ValueError(f"Missing input: {relative}") from exc
    if not target.is_file():
        raise ValueError(f"Expected a regular file: {target}")
    if observer is not None:
        observer(base, name, target)
    return target


def check_keys(obj, allowed, label):
    if not isinstance(obj, dict):
        raise ValueError(f"Expected an object for {label}")
    extra = obj.keys() - allowed
    if extra:
        raise ValueError(f"Unknown {label} field {min(extra)!r}")


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key {key!r}")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError(f"Invalid numeric constant {value}")


def mapping(path: Path) -> dict:
    try:
        text = read_bytes(path, 8 << 20).decode("utf-8-sig")
        obj = json.loads(text, object_pairs_hook=_unique, parse_constant=_invalid_constant)
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    if not isinstance(obj, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return obj


def reference_name(name: str) -> str:
    if (not isinstance(name, str) or len(name) > 255
            or not re.fullmatch(r"[\w$./~&-]+", name)
            or any(not part or part.endswith(".") or device_name(part) for part in name.split("/"))):
        raise ValueError(f"Invalid asset reference {name!r}")
    return name


def asset_name(name: str, *, nested=False):
    reference_name(name)
    for piece in name.split("/") if nested else (name,):
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", piece):
            raise ValueError(f"Invalid asset name {name!r}")
