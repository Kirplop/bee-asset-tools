"""Optional S2 ZoneTool compilation in a disposable copy of the build inputs."""
import csv
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from .paths import asset_name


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


def compile_zone(root: Path, zone: str, executable: Path, *, direct=False):
    """Compile a generated tree using an explicitly selected local executable."""
    asset_name(zone)
    exe = Path(executable).resolve(strict=True)
    if (not exe.is_file() or exe.drive.startswith("\\\\")
            or (os.name == "nt" and exe.suffix.lower() != ".exe")):
        raise ValueError("Expected a ZoneTool executable")
    with TemporaryDirectory(dir=root.parent) as tmp:
        stage = Path(tmp).resolve()
        for name in ("zone_source", "zonetool"):
            shutil.copytree(root / name, stage / name)

        def run(*args):
            try:
                result = subprocess.run(
                    [str(exe), "-game", "s2", "-path", str(stage), *args],
                    cwd=stage, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    timeout=300, encoding="utf-8", errors="replace",
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except subprocess.TimeoutExpired as exc:
                raise ValueError(f"ZoneTool timed out on {args[0]}") from exc
            output = result.stdout
            if result.returncode or "[ ERROR ]" in output or "[ FATAL ]" in output:
                raise ValueError(f"ZoneTool {' '.join(args)} failed\n{output[-2000:]}")
            return output

        wanted = _rows(stage / "zone_source" / (zone + ".csv"))
        models = sorted(row[1] for row in wanted if len(row) == 2 and row[0] == "xmodel")
        for name in models:
            asset_name(name)
        zone_file = stage / "zone" / (zone + ".ff")
        run("-no_cache", "buildzone", zone)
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
            run("-no_cache", "buildzone", zone)
        check = run("verifyzone", zone)
        if f'zone "{zone}" passed' not in check.splitlines():
            raise ValueError(f"Zone verification was inconclusive\n{check[-1000:]}")
        run("listzone", zone)
        packed = _rows(stage / "asset_listing" / "s2" / (zone + ".zone"))
        if missing := wanted - packed:
            raise ValueError(f"Zone is missing {len(missing)} entries, including {min(missing)}")
        (root / "zone").mkdir()
        shutil.copyfile(zone_file, root / "zone" / zone_file.name)
