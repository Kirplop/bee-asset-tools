"""Assemble a WWII mod project and check its dependencies."""
from __future__ import annotations

import json
from contextlib import nullcontext
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from tempfile import TemporaryDirectory

from . import __version__, compatibility, definitions, effects, materials, portable
from .manifest import load as load_manifest
from .paths import asset_name, input_file, linked, reference_name
from .sources import animation, model_asset
from .zone import Zone


def _stage_cast(base, cfg, zone):
    if not cfg["models"] and not cfg["animations"]:
        return
    from . import cast

    for section, kind, convert in (("models", "xmodel", model_asset), ("animations", "xanim", animation)):
        defaults = cfg.get("animation_defaults", {}) if section == "animations" else {}
        for name, spec in cfg[section].items():
            if isinstance(spec, str):
                spec = {"source": spec}
            try:
                if not isinstance(spec, dict):
                    raise ValueError("Expected a source path or an object")
                settings = defaults | spec
                source = input_file(base, settings.pop("source", None))
                data = convert(base, name, source, settings)
                summary = cast.describe(cast.loads(data))
                for mesh in summary["models"]:
                    zone.references.update(("material", reference_name(m)) for m in mesh["materials"])
            except (ValueError, OSError) as exc:
                raise ValueError(f"{kind} {name!r}: {exc}") from exc
            zone.write(kind, name + ".cast", data)
            zone.entries.append((kind, name))


def _stage_effects(base, cfg, zone):
    dependencies = {}
    for name, elements in cfg["effects"].items():
        data, needed = effects.prepare(base, name, elements)
        zone.references.update((kind, reference_name(asset)) for kind, asset in needed)
        dependencies[name] = sorted(asset for kind, asset in needed
                                    if kind == "fx" and asset in cfg["effects"])
        zone.write("fx", name + ".bin", data)
    try:
        zone.entries.extend(("fx", name) for name in TopologicalSorter(dependencies).static_order())
    except CycleError as exc:
        raise ValueError(f"Circular effect reference: {' -> '.join(exc.args[1])}") from exc


def _stage_weapons(base, cfg, zone, meta):
    clips = set(cfg["animations"]).union(cfg["references"].get("xanim", []))
    aimed_release = {key.removesuffix(":alt").casefold()
                     for key in meta.get("sustainedFire", {}).get("aimedRelease", [])}
    profiles = {}
    for name, spec in cfg["weapons"].items():
        try:
            data, bindings = definitions.weapon(base, name, spec, clips, aimed_release)
        except ValueError as exc:
            raise ValueError(f"weapon {name!r}: {exc}") from exc
        profiles.update(bindings)
        zone.write("weapons", name + ".json", data)
        zone.entries.append(("weapon", name))
    if profiles:
        if not meta:
            raise ValueError("Include a mod section to stage animationTracks")
        if any(mode.strip(" ").lower() not in {"mp", "zm"} for mode in meta["mode"].split(",")):
            raise ValueError("animationTracks require mod mode mp, zm or mp,zm")
        if len({clip.casefold() for clip in clips}) != len(clips):
            raise ValueError("Case-insensitive name collision in animation references")
        meta["viewmodelAnimations"] = profiles
    return profiles


def _stage(base, cfg, root, name, required_functions, runtime):
    zone = Zone(root, name)
    zone.references.update((kind, ref) for kind, names in cfg["references"].items() for ref in names)
    meta = definitions.stage_mod(base, root, cfg["mod"]) if "mod" in cfg else {}
    required = compatibility.functions(cfg, required_functions, runtime)
    if "sounds" in cfg:
        from . import sound

        entries, refs = sound.stage(input_file(base, cfg["sounds"]), zone.assets)
        zone.entries.extend(entries)
        zone.references.update(refs)
    materials.stage(base, cfg, zone)
    _stage_cast(base, cfg, zone)
    _stage_effects(base, cfg, zone)
    profiles = _stage_weapons(base, cfg, zone, meta)
    mod = cfg.get("mod", {})
    if not zone.entries and not (mod.get("scripts") or mod.get("ui_scripts")):
        raise ValueError("Project contains no assets or scripts")
    if meta:
        path = root / "meta.json"
        path.write_text(json.dumps(meta) + "\n", encoding="utf-8")
        if path.stat().st_size > 1 << 20:
            raise ValueError("Generated meta.json exceeds 1 MiB")
    report = {"zone": name, "assets": len(zone.entries),
              "external": zone.finish(), "functions": required}
    if profiles:
        report["viewmodelAnimations"] = profiles
    return report


def _assemble(manifest, root, zone="mod", required_functions=(), runtime=None, *, inputs=None):
    context = inputs.capture() if inputs is not None else nullcontext(load_manifest(manifest))
    with context as cfg:
        return _stage(manifest.parent, cfg, root, zone, required_functions, runtime)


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


def sources(manifest: Path, output: Path | None = None, *, local=()) -> dict:
    """Trace a check build and optionally copy its editable inputs."""
    inputs = portable.Inputs(Path(manifest), local=local)
    report = output_tree(None, lambda root: _assemble(inputs.manifest, root, inputs=inputs))
    lock = inputs.describe(report)
    if output is not None:
        output_tree(output, lambda root: inputs.write(root, lock))
    return lock


def build(manifest: Path, output: Path | None = None, zone="mod", *, zonetool=None, direct=False,
          runtime=None, required_functions=(), inventories=(), strict=False, locked=False) -> dict:
    """Pass no output directory for a validation build."""
    if direct and zonetool is None:
        raise ValueError("--direct requires --zonetool")
    asset_name(zone)
    manifest = Path(manifest)

    def assemble(root):
        inputs = portable.Inputs(manifest, locked=True) if locked else None
        report = _assemble(manifest, root, zone, required_functions, runtime, inputs=inputs)
        report.update(toolkit=__version__, verified=False, zonetool=None)
        if zonetool is not None and report["assets"]:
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
