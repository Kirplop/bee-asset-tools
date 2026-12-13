"""Build a ZoneTool input tree from a JSON project."""
from __future__ import annotations

import csv
import json
import shutil
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from tempfile import TemporaryDirectory

from . import __version__, cast, compatibility, definitions, effects, model, motion, sound
from .paths import asset_name, check_keys, input_file, linked, mapping, reference_name

_SLOTS = {"color": 2695565377, "normal": 1507003663, "specular": 887934131, "occlusion": 1610742065}
_SECTIONS = {"images", "materials", "models", "animations", "effects", "weapons"}
_REFERENCE_TYPES = {"attachment", "fx", "image", "material", "phys_collmap", "physpreset",
                    "sound", "techset", "xanim", "xmodel", "distcurve", "sndcurve",
                    "sndcontext", "reverbsendcurve"}
_ANIM_KEYS = {"idle", "reference", "skeleton", "rig", "cues", "loop", "fps"}


def _resolve(base, value):
    return Path(value) if base is None else input_file(base, value)


def _object(base, value):
    return value if isinstance(value, dict) else mapping(_resolve(base, value))


def _external(kind, name):
    return kind, "", reference_name(name)


def animation(base: Path | None, name: str, source: Path, settings: dict) -> bytes:
    check_keys(settings, _ANIM_KEYS, "animation")
    options = {}
    for key in ("idle", "reference"):
        if key in settings:
            options[key] = _resolve(base, settings[key])
    if "rig" in settings:
        options["config"] = _object(base, settings["rig"])
    if "cues" in settings:
        cues = _object(base, settings["cues"])
        if not all(isinstance(v, str) and v for v in cues.values()):
            raise ValueError("Event mappings must have nonempty text values")
        options["cues"] = cues
    if "skeleton" in settings:
        path = _resolve(base, settings["skeleton"])
        if path.suffix.lower() == ".cast":
            models = cast.describe(cast.load(path))["models"]
            if len(models) != 1:
                raise ValueError("Expected one CAST skeleton model")
            options["skeleton"] = models[0]["bones"]
        else:
            options["skeleton"] = model.inspect(path)["bones"]
    return motion.convert(source, name=name, fps=settings.get("fps"), loop=settings.get("loop"),
                          **options)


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
    refs = {_external("techset", data.get("techniqueSet"))}
    found = set()
    for row in table:
        if not isinstance(row, dict) or type(row.get("nameHash")) is not int:
            raise ValueError("Expected an integer nameHash in the material template")
        key = row["nameHash"]
        if key in slots:
            row["image"] = slots[key]
            found.add(key)
        refs.add(_external("image", row.get("image")))
    if found != slots.keys():
        raise ValueError(f"Template lacks texture slots {sorted(slots.keys() - found)}")
    data["name"] = name
    return data, refs


def _assemble(manifest, root, zone, required_functions, runtime):
    asset_name(zone)
    cfg = mapping(manifest)
    check_keys(cfg, _SECTIONS | {"sounds", "animation_defaults", "references", "mod",
                                "required_functions"}, "project")
    base = manifest.parent
    defaults = cfg.get("animation_defaults", {})
    check_keys(defaults, _ANIM_KEYS, "animation_defaults")
    for section in sorted(_SECTIONS):
        items = cfg[section] = _object(base, cfg.get(section, {}))
        if len(items) > 4096:
            raise ValueError(f"Expected at most 4096 entries in {section}")
        if len({name.casefold() for name in items}) != len(items):
            raise ValueError(f"Case-insensitive name collision in {section}")
        for name in items:
            asset_name(name, nested=section in {"materials", "effects"})
    assets = root / "zonetool" / zone
    assets.mkdir(parents=True)
    refs, entries = set(), []
    references = _object(base, cfg.get("references", {}))
    check_keys(references, _REFERENCE_TYPES, "references")
    for kind, names in references.items():
        if not isinstance(names, list) or len(names) > 4096:
            raise ValueError(f"Expected at most 4096 {kind} references")
        refs.update(_external(kind, name) for name in names)
    meta = definitions.stage_mod(base, root, cfg["mod"]) if "mod" in cfg else {}
    required = compatibility.functions(cfg, required_functions, runtime)
    if "sounds" in cfg:
        sound.build(input_file(base, cfg["sounds"]), assets)
        fragment = assets / "zone.csv"
        with fragment.open(encoding="utf-8", newline="") as stream:
            for row in csv.reader(stream):
                if len(row) == 3:
                    refs.add(tuple(row))
                else:
                    entries.append(tuple(row))
        fragment.unlink()
    remaining = 2 << 30

    def reserve(size):
        nonlocal remaining
        remaining -= size
        if remaining < 0:
            raise ValueError("Asset data exceed 2 GiB. Split the project.")

    for name, file in cfg.get("images", {}).items():
        source = input_file(base, file)
        size = source.stat().st_size
        if size > 256 << 20:
            raise ValueError(f"DDS image exceeds 256 MiB: {source}")
        reserve(size)
        with source.open("rb") as stream:
            header = stream.read(128)
            if len(header) < 128 or header[:8] != b"DDS |\0\0\0":
                raise ValueError(f"Invalid DDS header in {source}")
        dest = assets / "images" / (name + ".dds")
        dest.parent.mkdir(exist_ok=True)
        shutil.copyfile(source, dest)
        entries.append(("image", name))
    for name, spec in cfg.get("materials", {}).items():
        data, needed = _material(base, name, spec)
        refs.update(needed)
        path = assets / "material" / (name + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        encoded = (json.dumps(data, allow_nan=False) + "\n").encode()
        reserve(len(encoded))
        path.write_bytes(encoded)
        entries.append(("material", name))
    for section, kind in (("models", "xmodel"), ("animations", "xanim")):
        for name, spec in cfg.get(section, {}).items():
            if isinstance(spec, str):
                spec = {"source": spec}
            try:
                if kind == "xmodel":
                    check_keys(spec, {"source", "materials", "hide", "scale"}, "model")
                    data = model.convert(input_file(base, spec.get("source")), name=name,
                                         materials=_object(base, spec.get("materials", {})),
                                         hide=spec.get("hide"), scale=spec.get("scale", 1.0))
                else:
                    check_keys(spec, {"source"} | _ANIM_KEYS, "animation")
                    params = defaults | spec
                    data = animation(base, name, input_file(base, params.pop("source", None)), params)
                summary = cast.describe(cast.loads(data))
                for mesh in summary["models"]:
                    refs.update(_external("material", m) for m in mesh["materials"])
            except (ValueError, OSError) as exc:
                raise ValueError(f"{kind} {name!r}: {exc}") from exc
            dest = assets / kind / (name + ".cast")
            dest.parent.mkdir(exist_ok=True)
            reserve(len(data))
            dest.write_bytes(data)
            entries.append((kind, name))
    dependencies = {}
    for name, elements in cfg["effects"].items():
        data, needed = effects.prepare(base, name, elements)
        refs.update(_external(kind, asset) for kind, asset in needed)
        dependencies[name] = sorted(asset for kind, asset in needed
                                    if kind == "fx" and asset in cfg["effects"])
        path = assets / "fx" / (name + ".bin")
        path.parent.mkdir(parents=True, exist_ok=True)
        reserve(len(data))
        path.write_bytes(data)
    try:
        entries.extend(("fx", name) for name in TopologicalSorter(dependencies).static_order())
    except CycleError as exc:
        raise ValueError(f"Circular effect reference: {' -> '.join(exc.args[1])}") from exc
    clips = set(cfg["animations"]).union(references.get("xanim", []))
    aimed_release = {key.removesuffix(":alt").casefold()
                     for key in meta.get("sustainedFire", {}).get("aimedRelease", [])}
    profiles = {}
    for name, spec in cfg["weapons"].items():
        try:
            data, bindings = definitions.weapon(base, name, spec, clips, aimed_release)
        except ValueError as exc:
            raise ValueError(f"weapon {name!r}: {exc}") from exc
        profiles.update(bindings)
        path = assets / "weapons" / (name + ".json")
        path.parent.mkdir(exist_ok=True)
        reserve(len(data))
        path.write_bytes(data)
        entries.append(("weapon", name))
    if profiles:
        if not meta:
            raise ValueError("Include a mod section to stage animationTracks")
        if any(mode.strip(" ").lower() not in {"mp", "zm"} for mode in meta["mode"].split(",")):
            raise ValueError("animationTracks require mod mode mp, zm or mp,zm")
        if len({clip.casefold() for clip in clips}) != len(clips):
            raise ValueError("Case-insensitive name collision in animation references")
        meta["viewmodelAnimations"] = profiles
    if meta:
        path = root / "meta.json"
        path.write_text(json.dumps(meta) + "\n", encoding="utf-8")
        if path.stat().st_size > 1 << 20:
            raise ValueError("Generated meta.json exceeds 1 MiB")
    if not entries:
        raise ValueError("Project contains no assets")
    defined = {(kind, name.casefold()): name for kind, name in entries}
    external = []
    for kind, _, name in sorted(refs):
        actual = defined.get((kind, name.casefold()))
        if actual is None:
            external.append((kind, "", name))
        elif actual != name:
            raise ValueError(f"Reference {name!r} differs in case from {actual!r}")
    csv_path = root / "zone_source" / (zone + ".csv")
    csv_path.parent.mkdir()
    with csv_path.open("w", encoding="utf-8", newline="") as stream:
        csv.writer(stream, lineterminator="\n").writerows(external + entries)
    report = {"zone": zone, "assets": len(entries),
              "external": [[kind, name] for kind, _, name in external], "functions": required}
    if profiles:
        report["viewmodelAnimations"] = profiles
    return report


def output_tree(output, writer):
    """Build in a temporary directory before moving the results into place."""
    if output is None:
        with TemporaryDirectory() as temp:
            return writer(Path(temp))
    output = Path(output)
    if output.is_symlink() or (output.exists() and
                               (linked(output) or not output.is_dir() or any(output.iterdir()))):
        raise ValueError(f"Choose a new or empty destination directory: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        tree = Path(temp) / "tree"
        tree.mkdir()
        result = writer(tree)
        if not output.exists():
            tree.rename(output)
        else:
            if linked(output) or any(output.iterdir()):
                raise ValueError(f"Destination changed during build: {output}")
            for item in list(tree.iterdir()):
                item.rename(output / item.name)
    return result


def build(manifest: Path, output: Path | None = None, zone="mod", *, zonetool=None, direct=False,
          runtime=None, required_functions=(), inventories=(), strict=False) -> dict:
    """Pass no output directory for a validation build."""
    if direct and zonetool is None:
        raise ValueError("--direct requires --zonetool")

    def assemble(root):
        report = _assemble(Path(manifest), root, zone, required_functions, runtime)
        report.update(toolkit=__version__, verified=False, zonetool=None)
        if zonetool is not None:
            from .compiler import compile_zone

            tool = compile_zone(root, zone, zonetool, direct=direct,
                                profiles=report.get("viewmodelAnimations", {}))
            external = report["external"] + tool.pop("external")
            report["external"] = [list(key) for key in sorted(set(map(tuple, external)))]
            report["zonetool"] = tool
            report["verified"] = True
        report["references"] = compatibility.references(report["external"], inventories)
        report["references"]["source"] = "packed" if report["verified"] else "project"
        if strict and any(report[key]["status"] in {"unchecked", "missing"}
                          for key in ("functions", "references")):
            raise compatibility.IncompatibleTarget(report)
        if output is not None:
            (root / "compatibility.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        return report

    return output_tree(output, assemble)
