"""Command-line entry points for Bee’s Asset Tools."""

import argparse
import json
import sys
from contextlib import nullcontext
from pathlib import Path

from . import __version__, compatibility, compiler, paths, sources
from .sources import inspect


def _parser():
    parser = argparse.ArgumentParser(prog="bee-assets", description="Convert assets and build WWII mods.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", title="commands", metavar="COMMAND", required=True)

    sample = commands.add_parser("demo", help="Generate a self-contained sample project")
    sample.add_argument("output", type=Path)
    sample.add_argument("--tracks", action="store_true", help="Generate a dial and rotor allocation example")
    inspect = commands.add_parser("inspect", help="Show asset metadata or available S2 weapon animation slots")
    inspect.add_argument("source", type=Path)

    for command, description in (("model", "Convert GLB to CAST"),
                                 ("anim", "Convert or retarget a v19, CAST or GLB animation to CAST")):
        p = commands.add_parser(command, help=description)
        p.add_argument("source", type=Path)
        p.add_argument("output", type=Path, help="New .cast file")
        p.add_argument("--name", help="Asset name (defaults to the output stem)")
        if command == "model":
            p.add_argument("--materials", type=Path, help="Source to target material names in JSON")
            p.add_argument("--hide", action="append", metavar="BONE", help="Hide a joint (repeatable)")
            p.add_argument("--scale", type=float, default=1.0)
        else:
            p.add_argument("--idle", help="Source rest clip")
            p.add_argument("--reference", help="Target CAST reference pose or model")
            p.add_argument("--skeleton", help="GLB or CAST model with extra bones to transfer")
            p.add_argument("--rig", help="JSON rig settings")
            p.add_argument("--cues", help="JSON event allowlist and name mapping")
            p.add_argument("--fps", type=float, help="Set playback rate or GLB sample rate")
            p.add_argument("--loop", action=argparse.BooleanOptionalAction, help="Override loop flag")

    sounds = commands.add_parser("sounds", help="Prepare WAVs and optional sound aliases")
    sounds.add_argument("manifest", type=Path)
    sounds.add_argument("output", type=Path)

    source = commands.add_parser("sources", help="List project inputs or copy an editable project")
    source.add_argument("manifest", type=Path)
    source.add_argument("output", type=Path, nargs="?", help="New or empty folder. Omit to preview.")
    source.add_argument("--local", action="append", default=[], metavar="PATH",
                        help="Record an input without copying it. Use its path from the preview (repeatable).")

    build = commands.add_parser("build", help="Check or build a mod project")
    build.add_argument("manifest", type=Path)
    build.add_argument("output", type=Path, nargs="?")
    build.add_argument("--zone", default="mod", help="Zone name (default: mod)")
    build.add_argument("--check", action="store_true", help="Validate in a temporary directory")
    build.add_argument("--locked", action="store_true",
                       help="Check the inputs against project.lock.json before compiling")
    build.add_argument("--zonetool", type=Path, help="Also compile and verify with this executable")
    build.add_argument("--direct", action="store_true", help="Skip the S2 model compatibility pass")
    build.add_argument("--runtime", type=Path, metavar="JSON",
                       help='Available script functions, e.g. {"functions": ["example", "mods.setviewmodeltime"]}')
    build.add_argument("--require-function", action="append", default=[], metavar="NAME",
                       help="Add to the project's required_functions list (repeatable)")
    build.add_argument("--inventory", type=Path, action="append", default=[], metavar="FILE",
                       help="Check references against map and shared ZoneTool listings (repeatable)")
    build.add_argument("--strict", action="store_true",
                       help="Fail before writing output if dependencies are missing or unchecked")
    for p in (sounds, source, build):
        p.add_argument("--input-root", type=Path, help="Allow inputs under this local directory")

    probe = commands.add_parser("probe", help="Check a trusted S2 ZoneTool executable")
    probe.add_argument("--zonetool", type=Path, required=True, metavar="EXE")
    return parser


def _convert(args):
    from . import cast

    path = args.output
    if path.suffix.lower() != ".cast":
        raise ValueError("Use a .cast output file")
    name = args.name or path.stem
    if args.command == "model":
        settings = {"hide": args.hide, "scale": args.scale}
        if args.materials is not None:
            settings["materials"] = args.materials
        data = sources.model_asset(None, name, args.source, settings)
    else:
        settings = {key: getattr(args, key) for key in sources.ANIMATION_KEYS if getattr(args, key) is not None}
        data = sources.animation(None, name, args.source, settings)
    cast.loads(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)
    return {"asset": name, "output": str(path), "bytes": len(data)}


def run(args):
    if args.command == "probe":
        return compiler.probe_zonetool(args.zonetool)
    if args.command == "inspect":
        return inspect(args.source)
    if args.command == "demo":
        from . import demo, project

        return project.output_tree(args.output, demo.create_tracks if args.tracks else demo.create)
    if args.command == "sounds":
        from . import project, sound

        return project.output_tree(args.output, lambda folder: sound.build(args.manifest, folder))
    if args.command == "sources":
        from . import project

        return project.sources(args.manifest, args.output, local=args.local)
    if args.command == "build":
        if args.check != (args.output is None):
            raise ValueError("Choose either an output directory or --check")
        from . import project

        result = project.build(args.manifest, args.output, args.zone,
                               zonetool=args.zonetool, direct=args.direct, runtime=args.runtime,
                               required_functions=args.require_function, inventories=args.inventory,
                               strict=args.strict, locked=args.locked)
        result["output"] = str(args.output) if args.output else None
        return result
    return _convert(args)


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        root = getattr(args, "input_root", None)
        with paths.input_root(root) if root else nullcontext():
            print(json.dumps(run(args), indent=2, allow_nan=False))
    except compatibility.IncompatibleTarget as exc:
        print(json.dumps(exc.report, indent=2, allow_nan=False))
        print(f"bee-assets: {exc}", file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, IndexError, TypeError, ArithmeticError, RecursionError) as exc:
        print(f"bee-assets: {exc}", file=sys.stderr)
        return 1
    return 0
