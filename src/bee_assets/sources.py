"""Identify exported files and apply the same conversion options in CLI and project builds."""
from __future__ import annotations

from pathlib import Path

from .paths import check_keys, identify, input_file, mapping

ANIMATION_KEYS = {"idle", "reference", "skeleton", "rig", "fps", "cues", "loop"}


def inspect(path: Path) -> dict:
    kind = identify(path)
    if kind == "json":
        from . import tracks

        return tracks.inspect(mapping(path))
    if kind == "fx":
        from . import effects

        return effects.inspect(path)
    if kind == "glb":
        from . import model

        return model.inspect(path)
    if kind == "CAST":
        from . import cast

        return cast.describe(cast.load(path))
    if kind == "wav":
        from . import sound

        return sound.inspect(path)
    if kind == "v19":
        from . import motion

        return motion.Clip(path).describe()
    raise ValueError(f"Cannot inspect {kind}")


def _resolve(base, value):
    return Path(value) if base is None else input_file(base, value)


def object_data(base, value):
    return value if isinstance(value, dict) else mapping(_resolve(base, value))


def model_asset(base, name, source, settings):
    from . import model

    check_keys(settings, {"materials", "hide", "scale"}, "model")
    return model.convert(source, name=name, materials=object_data(base, settings.get("materials", {})),
                         hide=settings.get("hide"), scale=settings.get("scale", 1.0))


def animation(base: Path | None, name: str, source: Path, settings: dict) -> bytes:
    from . import cast, model, motion

    check_keys(settings, ANIMATION_KEYS, "animation")
    options = {}
    for key in ("idle", "reference"):
        if key in settings:
            options[key] = _resolve(base, settings[key])
    if "rig" in settings:
        options["config"] = object_data(base, settings["rig"])
    if "cues" in settings:
        cues = object_data(base, settings["cues"])
        if not all(isinstance(v, str) and v for v in cues.values()):
            raise ValueError("Event mappings must have nonempty text values")
        options["cues"] = cues
    if "skeleton" in settings:
        path = _resolve(base, settings["skeleton"])
        kind = identify(path)
        if kind == "CAST":
            models = cast.describe(cast.load(path))["models"]
            if len(models) != 1:
                raise ValueError("Expected one CAST skeleton model")
            options["skeleton"] = models[0]["bones"]
        elif kind == "glb":
            options["skeleton"] = model.inspect(path)["bones"]
        else:
            raise ValueError("Expected a CAST or GLB skeleton")
    return motion.convert(source, name=name, fps=settings.get("fps"), loop=settings.get("loop"),
                          **options)
