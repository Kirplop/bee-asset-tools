"""Record the inputs to a project build and reproduce their relative layout."""

import hashlib
import json
import os
import platform
import re
from contextlib import contextmanager
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path, PureWindowsPath

from . import __version__, paths
from .manifest import load as load_manifest

_LOCK = "project.lock.json"


def _tools():
    tools = {"bee-assets": __version__, "python": platform.python_version()}
    for name in ("numpy", "scipy"):
        try:
            tools[name] = version(name)
        except PackageNotFoundError:
            pass
    return tools


def _digest(path, target=None):
    size = path.stat().st_size
    if size > 256 << 20:
        raise ValueError(f"Source exceeds 256 MiB: {path.name}")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        remaining = size
        while block := stream.read(min(remaining, 1024 * 1024)):
            remaining -= len(block)
            digest.update(block)
            if target is not None:
                target.write(block)
        if remaining or stream.read(1):
            raise ValueError(f"Source changed during read: {path.name}")
    return {"bytes": size, "sha256": digest.hexdigest()}


def _relative(base, name):
    if PureWindowsPath(name).anchor or "\\" in name:
        raise ValueError("Use a relative input path with forward slashes")
    parts = []
    for part in (*base.parts, *name.split("/")):
        if part in ("", "."):
            continue
        if part == "..":
            if not parts:
                raise ValueError("Input leaves the project root")
            parts.pop()
        elif (part.startswith(".") or part.endswith((" ", ".")) or paths.device_name(part)
              or re.search(r'[<>:"|?*\x00-\x1f]', part) or part.casefold() in {_LOCK, "git~1"}):
            raise ValueError(f"Nonportable input name {part!r}")
        else:
            parts.append(part)
    return "/".join(parts)


class Inputs:
    def __init__(self, manifest: Path, *, local=(), locked=False):
        self.root = paths.project_root(manifest.parent)
        self.manifest = Path(os.path.abspath(manifest))
        self.manifest_name = self.manifest.relative_to(self.root).as_posix()
        self.local = set(local)
        self.files = {}
        self.spelling = {}
        files = self._read_lock(locked)
        self.expected = files if locked else None
        if self.manifest_name in self.local:
            raise ValueError("The project manifest must be included")

    def _read_lock(self, required):
        lock = self.manifest.with_name(_LOCK)
        if not required and not lock.exists() and not lock.is_symlink():
            return {}
        data = paths.mapping(paths.input_file(self.manifest.parent, _LOCK))
        files = data.get("files")
        if data.get("format") != 1 or not isinstance(files, dict):
            raise ValueError(f"Invalid {_LOCK}")
        if data.get("manifest") != self.manifest_name:
            raise ValueError(f"Use the manifest and --input-root layout recorded in {_LOCK}")
        for name, record in files.items():
            if not isinstance(record, dict) or type(record.get("local", False)) is not bool:
                raise ValueError(f"Invalid source record in {_LOCK}")
            if record.get("local"):
                self.local.add(name)
        return files

    def _record(self, base, raw, source):
        name = _relative(Path(os.path.abspath(base)).relative_to(self.root), raw)
        if name != source.relative_to(self.root).as_posix():
            raise ValueError(f"Nonportable source path {name!r}")
        if name in self.files:
            return
        relative = ""
        for part in name.split("/"):
            relative = f"{relative}/{part}" if relative else part
            other = self.spelling.setdefault(relative.casefold(), relative)
            if other != relative:
                raise ValueError(f"Conflicting source paths {other!r} and {relative!r}")
        record = _digest(source)
        if name in self.local:
            record["local"] = True
        if self.expected is not None and self.expected.get(name) != record:
            raise ValueError(f"Source differs from {_LOCK}: {name}")
        self.files[name] = record

    @contextmanager
    def capture(self):
        with paths.observe_inputs(self.root, self._record):
            paths.input_file(self.manifest.parent, self.manifest.name)
            cfg = load_manifest(self.manifest)
            for value in cfg.get("animation_defaults", {}).values():
                if isinstance(value, str):
                    _relative(self.manifest.parent.relative_to(self.root), value)
            yield cfg
        if self.expected is not None and self.files.keys() != self.expected.keys():
            raise ValueError(f"Source list differs from {_LOCK}")
        unused = self.local - self.files.keys()
        if unused:
            raise ValueError(f"Unknown local input {min(unused)!r}. Choose a path from the source list.")

    def describe(self, report):
        return {"format": 1, "manifest": self.manifest_name, "tools": _tools(),
                "files": dict(sorted(self.files.items())), "external": report["external"],
                "required_functions": report["functions"]["required"]}

    def write(self, root, lock):
        content = (json.dumps(lock, indent=2) + "\n").encode()
        if len(content) > 8 << 20:
            raise ValueError(f"{_LOCK} exceeds 8 MiB")
        for name, record in self.files.items():
            if name in self.local:
                continue
            source = paths.input_file(self.root, name)
            dest = root / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("xb") as target:
                if _digest(source, target) != record:
                    raise ValueError(f"Source changed during copy: {name}")
        (root / lock["manifest"]).with_name(_LOCK).write_bytes(content)
        (root / ".gitattributes").write_bytes(b"* -text\n")
        if self.local:
            patterns = ["/" + re.sub(r"([\[\]])", r"\\\1", name) for name in sorted(self.local)]
            (root / ".gitignore").write_bytes(("\n".join(patterns) + "\n").encode())
