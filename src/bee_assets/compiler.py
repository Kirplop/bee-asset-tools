"""Optional S2 ZoneTool compilation in a disposable copy of the build inputs."""
import csv
import os
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile

from . import tracks
from .paths import asset_name, mapping, reference_name

_VERSION = r"v?([0-9]+(?:\.[0-9]+){1,3})"
_BANNER = re.compile(r"^[ \t]*(?:x64-)?zonetool(?:[ \t]+version)?[ \t:=]+" + _VERSION + r"(?=\s|$)",
                     re.I | re.M)


def _executable(path):
    path = Path(path)
    if str(path).startswith(("\\\\", "//")):
        raise ValueError("Expected a local ZoneTool executable")
    exe = path.resolve(strict=True)
    if (not exe.is_file() or exe.drive.startswith("\\\\")
            or (os.name == "nt" and exe.suffix.lower() != ".exe")):
        raise ValueError("Expected a ZoneTool executable")
    return exe


def _file_version(exe):
    """Read the Windows VS_FIXEDFILEINFO resource without loading the tool."""
    if os.name != "nt":
        return None
    import ctypes

    api = ctypes.WinDLL("version", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
    size = api.GetFileVersionInfoSizeW(str(exe), None)
    if not 0 < size <= 1 << 20:
        return None
    data = ctypes.create_string_buffer(size)
    fields = ctypes.POINTER(ctypes.c_uint32)()
    length = ctypes.c_uint()
    if (api.GetFileVersionInfoW(str(exe), 0, size, data)
            and api.VerQueryValueW(data, "\\", ctypes.byref(fields), ctypes.byref(length))
            and length.value >= 16 and fields[0] == 0xFEEF04BD):
        high, low = fields[2:4]
        if high or low:
            return f"{high >> 16}.{high & 65535}.{low >> 16}.{low & 65535}"


def _invoke(exe, stage, *args, **options):
    return subprocess.run(
        [str(exe), "-game", "s2", "-path", str(stage), *args],
        cwd=stage, stdin=subprocess.DEVNULL, stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), **options,
    )


def _query(exe, stage, command):
    # Older builds may open a prompt or print usage instead of answering.
    with TemporaryFile() as output:
        try:
            result = _invoke(exe, stage, command, timeout=3, stdout=output)
        except subprocess.TimeoutExpired:
            return ""
        if result.returncode:
            return ""
        output.seek(0)
        return output.read(65536).decode("utf-8", "replace")


def probe_zonetool(executable: Path) -> dict:
    """Report only recognized commands and explicit version information."""
    return _probe(_executable(executable))


def _probe(exe):
    version = _file_version(exe)
    source = "file" if version else None
    with TemporaryDirectory() as tmp:
        stage = Path(tmp).resolve()
        help_text = _query(exe, stage, "help")
        commands = re.findall(r"^[ \t]*(buildzone|dumpasset|verifyzone|listzone)(?=\s|$)",
                              help_text, re.I | re.M)
        for command in ("help", "--version"):
            if version:
                break
            text = help_text if command == "help" else _query(exe, stage, command)
            banner = _BANNER.search(text)
            if command == "--version" and not banner:
                banner = re.fullmatch(_VERSION, text.strip(), re.I)
            if banner:
                version, source = banner[1], command
    return {"version": version, "version_source": source,
            "capabilities": sorted({name.lower() for name in commands}), "confirmed": []}


def _model_base(data: bytes, name: str) -> bytes:
    # An empty table has no valid default index. S2 uses 0xff for this case.
    header = b"\x08\x01\x01\x00\x00\x00"
    base = memoryview(data)[len(header):]
    marker = b"\x06\x01" + name.encode() + b"\0"
    if not data.startswith(header) or base[0x378:0x378 + len(marker)] != marker:
        raise ValueError(f"Unrecognized S2 model base layout for {name}")
    if base[0x302] or base[0x301] == 255:
        return data
    if base[0x301] != 0 or any(base[0x308:0x318]):
        raise ValueError(f"Unexpected empty table in {name}")
    offset = len(header) + 0x301
    return data[:offset] + b"\xff" + data[offset + 1:]


def _rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return set(map(tuple, csv.reader(stream)))


def compile_zone(root: Path, zone: str, executable: Path, *, direct=False, profiles=()):
    """Compile a generated tree using an explicitly selected local executable."""
    asset_name(zone)
    exe = _executable(executable)
    with TemporaryDirectory(dir=root.parent) as tmp:
        stage = Path(tmp).resolve()
        for name in ("zone_source", "zonetool"):
            shutil.copytree(root / name, stage / name)

        confirmed = set()

        def run(command, *args):
            flags = ["-no_cache"] if command == "buildzone" else []
            try:
                result = _invoke(exe, stage, *flags, command, *args, timeout=300,
                                 stdout=subprocess.PIPE, encoding="utf-8", errors="replace")
            except subprocess.TimeoutExpired as exc:
                raise ValueError(f"ZoneTool timed out on {command}") from exc
            output = result.stdout
            if result.returncode or "[ ERROR ]" in output or "[ FATAL ]" in output:
                raise ValueError(f"ZoneTool {command} {' '.join(args)} failed\n{output[-2000:]}")
            confirmed.add(command)
            return output

        wanted = _rows(stage / "zone_source" / (zone + ".csv"))
        models = sorted(row[1] for row in wanted if len(row) == 2 and row[0] == "xmodel")
        for name in models:
            asset_name(name)
        report = _probe(exe)
        zone_file = stage / "zone" / (zone + ".ff")
        run("buildzone", zone)
        if models and not direct:
            folder = stage / "zonetool" / zone
            for model in models:
                (folder / "xmodel" / (model + ".cast")).unlink()
                for kind, suffix in (("xmodelsurfs", "_lod0"), ("xmodelbase", "_base"), ("xmodel", "")):
                    name = model + suffix
                    run("dumpasset", kind, name, zone)
                    part = Path(kind) / (name + ".bin")
                    data = (stage / "dump" / "assets" / part).read_bytes()
                    if kind == "xmodelbase":
                        data = _model_base(data, name)
                    target = folder / part
                    target.parent.mkdir(exist_ok=True)
                    target.write_bytes(data)
            (stage / "dump").rename(stage / "first-pass")
            zone_file.unlink()
            run("buildzone", zone)
        check = run("verifyzone", zone)
        if f'zone "{zone}" passed' not in check.splitlines():
            raise ValueError(f"Zone verification was inconclusive\n{check[-1000:]}")
        run("listzone", zone)
        packed = _rows(stage / "asset_listing" / "s2" / (zone + ".zone"))
        if missing := wanted - packed:
            raise ValueError(f"Zone is missing {len(missing)} entries, including {min(missing)}")
        for name in sorted({key.removesuffix(":alt") for key in profiles}):
            asset_name(name)
            run("dumpasset", "weapon", name, zone)
            weapon = Path("weapons") / (name + ".json")
            tracks.verify(mapping(root / "zonetool" / zone / weapon),
                          mapping(stage / "dump" / "assets" / weapon))
        report["confirmed"] = sorted(confirmed)
        report["capabilities"] = sorted(confirmed.union(report["capabilities"]))
        report["external"] = sorted([reference_name(row[0]), reference_name(row[2])]
                                    for row in packed if len(row) == 3 and row[1] == "")
        (root / "zone").mkdir()
        shutil.copyfile(zone_file, root / "zone" / zone_file.name)
        return report
