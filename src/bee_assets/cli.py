"""Command-line entry points for Bee’s Asset Tools."""

import argparse
import json
import sys
from contextlib import nullcontext
from pathlib import Path

from . import __version__, cast, compatibility, compiler, demo, effects, model, motion, paths, project, sound, tracks


def _parser():
    parser = argparse.ArgumentParser(prog="bee-assets", description="Bee’s Asset Tools prepares assets for S2 ZoneTool.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    probe = commands.add_parser("probe", help="Check a trusted S2 ZoneTool executable")
    probe.add_argument("--zonetool", type=Path, required=True, metavar="EXE")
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
    sample = commands.add_parser("demo", help="Generate a self-contained sample project")
    sample.add_argument("output", type=Path)
    sample.add_argument("--tracks", action="store_true", help="Generate a dial and rotor allocation example")
    build = commands.add_parser("build", help="Prepare or validate a ZoneTool input tree")
    build.add_argument("manifest", type=Path)
    build.add_argument("output", type=Path, nargs="?")
    build.add_argument("--zone", default="mod", help="Zone name (default: mod)")
    build.add_argument("--check", action="store_true", help="Validate in a temporary directory")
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
    for p in (sounds, build):
        p.add_argument("--input-root", type=Path, help="Allow inputs under this local directory")
    return parser


def inspect(path):
    if not path.is_file():
        raise ValueError(f"Expected a regular file: {path}")
    if path.suffix.lower() == ".json":
        return tracks.inspect(paths.mapping(path))
    with path.open("rb") as stream:
        magic = stream.read(4)
    if magic == b"glTF":
        return model.inspect(path)
    if magic == b"cast":
        return cast.describe(cast.load(path))
    if magic == b"RIFF":
        return sound.inspect(path)
    if magic[:2] == b"\x13\0":
        return motion.Clip(path).describe()
    if magic == b"\x08\x01\x01\x00":
        return effects.inspect(path)
    raise ValueError(f"Unknown format in {path}. Expected GLB, CAST, WAV, S2 FX, weapon JSON or v19 animation")


def _convert(args):
    path = args.output
    if path.suffix.lower() != ".cast":
        raise ValueError("Use a .cast output file")
    name = args.name or path.stem
    if args.command == "model":
        materials = paths.mapping(args.materials) if args.materials else None
        data = model.convert(args.source, name=name, materials=materials,
                             hide=args.hide, scale=args.scale)
    else:
        keys = ("idle", "reference", "skeleton", "rig", "fps", "cues", "loop")
        settings = {k: getattr(args, k) for k in keys if getattr(args, k) is not None}
        data = project.animation(None, name, args.source, settings)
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
        return project.output_tree(args.output, demo.create_tracks if args.tracks else demo.create)
    if args.command == "sounds":
        return project.output_tree(args.output, lambda folder: sound.build(args.manifest, folder))
    if args.command == "build":
        if args.check != (args.output is None):
            raise ValueError("Choose either an output directory or --check")
        result = project.build(args.manifest, args.output, args.zone,
                               zonetool=args.zonetool, direct=args.direct, runtime=args.runtime,
                               required_functions=args.require_function, inventories=args.inventory,
                               strict=args.strict)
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
