"""Read project sections relative to the project file and validate their names."""

from pathlib import Path

from .paths import asset_name, check_keys, mapping, reference_name
from .sources import ANIMATION_KEYS, object_data

_SECTIONS = {"images", "materials", "models", "animations", "effects", "weapons"}
_REFERENCE_TYPES = {"attachment", "fx", "image", "material", "phys_collmap", "physpreset",
                    "sound", "techset", "xanim", "xmodel", "distcurve", "sndcurve",
                    "sndcontext", "reverbsendcurve"}


def load(manifest: Path) -> dict:
    cfg = mapping(manifest)
    check_keys(cfg, _SECTIONS | {"sounds", "animation_defaults", "references", "mod",
                                "required_functions"}, "project")
    base = manifest.parent
    defaults = cfg.get("animation_defaults", {})
    check_keys(defaults, ANIMATION_KEYS, "animation_defaults")
    for section in sorted(_SECTIONS):
        items = cfg[section] = object_data(base, cfg.get(section, {}))
        if len(items) > 4096:
            raise ValueError(f"Expected at most 4096 entries in {section}")
        if len({name.casefold() for name in items}) != len(items):
            raise ValueError(f"Case-insensitive name collision in {section}")
        for name in items:
            asset_name(name, nested=section in {"materials", "effects"})
    refs = cfg["references"] = object_data(base, cfg.get("references", {}))
    check_keys(refs, _REFERENCE_TYPES, "references")
    for kind, names in refs.items():
        if not isinstance(names, list) or len(names) > 4096:
            raise ValueError(f"Expected at most 4096 {kind} references")
        for name in names:
            reference_name(name)
    return cfg
