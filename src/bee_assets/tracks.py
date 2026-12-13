"""Reserve unused S2 viewmodel animation slots in weapon definitions."""
from .paths import asset_name, check_keys, reference_name


# animTreeType uses the S2 table index, independent of JSON member order.
SLOTS = """
ROOT IDLE EMPTY_IDLE FIRE HOLD_FIRE LASTSHOT RECHAMBER RECHAMBER_ALT RELOAD_START_ALT GRENADE_PRIME
GRENADE_PRIME_READY_TO_THROW MELEE_SWIPE MELEE_QUICK MELEE_HIT MELEE_FATAL MELEE_MISS
MELEE_VICTIM_CROUCHING_HIT MELEE_VICTIM_CROUCHING_FATAL MELEE_VICTIM_CROUCHING_MISS MELEE_ALT_HIT
MELEE_ALT_FATAL MELEE_ALT_MISS RELOAD RELOAD_EMPTY RELOAD_START RELOAD_END RELOAD_JAM UNKNOWN_27
FAST_RELOAD FAST_RELOAD_EMPTY FAST_RELOAD_START FAST_RELOAD_END DUALMAG_RELOAD DUALMAG_RELOAD_EMPTY
SPEED_RELOAD RELOAD_FROM_ALT RAISE FIRST_RAISE BREACH_RAISE DROP INSPECTION ALT_RAISE ALT_DROP
ALT_OVERRIDE QUICK_RAISE QUICK_DROP EMPTY_RAISE EMPTY_DROP HYBRID_SIGHT_ON HYBRID_SIGHT_OFF
SPRINT_IN SPRINT_IN_CANCEL SPRINT_LOOP SPRINT_OUT STUNNED_START STUNNED_LOOP STUNNED_END UNKNOWN_57
DETONATE NIGHTVISION_WEAR NIGHTVISION_REMOVE ADS_FIRE ADS_LASTSHOT ADS_RECHAMBER DIVE DIVE_END
CRAWL_IN CRAWL_LOOP RECOIL_SETTLE SWIM_LOOP MANTLE_UP_64 MANTLE_UP_56 MANTLE_UP_48 MANTLE_UP_40
MANTLE_UP_32 MANTLE_UP_24 MANTLE_UP_16 MANTLE_OVER_64 MANTLE_OVER_56 MANTLE_OVER_48 MANTLE_OVER_40
MANTLE_OVER_32 MANTLE_OVER_24 MANTLE_OVER_16 GOLIATH_ENTRY OFFHAND_SWITCH HEAT_COOLDOWN_IN
HEAT_COOLDOWN_OUT OVERHEAT_OUT SCRIPTED RELOAD_MULTIPLE_1 RELOAD_MULTIPLE_2 RELOAD_MULTIPLE_3
RELOAD_MULTIPLE_4 RELOAD_MULTIPLE_5 RELOAD_MULTIPLE_6 RELOAD_MULTIPLE_7 RELOAD_MULTIPLE_8
RELOAD_MULTIPLE_FAST_1 RELOAD_MULTIPLE_FAST_2 RELOAD_MULTIPLE_FAST_3 RELOAD_MULTIPLE_FAST_4
RELOAD_MULTIPLE_FAST_5 RELOAD_MULTIPLE_FAST_6 RELOAD_MULTIPLE_FAST_7 RELOAD_MULTIPLE_FAST_8 ADS_UP
ADS_DOWN RECOIL SLIDE_IN SLIDE_LOOP SLIDE_OUT BLAST_FRONT BLAST_RIGHT BLAST_BACK BLAST_LEFT
SPRINTANDFIRE_IN SPRINTANDFIRE_LOOP SPRINTANDFIRE_OUT SPRINT_BAYONET_IN SPRINT_BAYONET_LOOP
SPRINT_BAYONET_OUT UNKNOWN_122 SPRINT_CRAWL_IN SPRINT_CRAWL_LOOP ADDITIVE_ADS_ROOT ADDITIVE_ADS_UP
ADDITIVE_DRAG_LEFT_ROOT ADDITIVE_DRAG_LEFT ADDITIVE_DRAG_RIGHT_ROOT ADDITIVE_DRAG_RIGHT
ADDITIVE_DRAG_UP_ROOT ADDITIVE_DRAG_UP ADDITIVE_DRAG_DOWN_ROOT ADDITIVE_DRAG_DOWN UNKNOWN_135
UNKNOWN_136 UNKNOWN_137 UNKNOWN_138 UNKNOWN_139 UNKNOWN_140 ADDITIVE_JUMP_ROOT ADDITIVE_JUMP
ADDITIVE_JUMP_BOOST ADDITIVE_JUMP_LAND_ROOT ADDITIVE_JUMP_LAND ADDITIVE_JUMP_LAND_HEAVY
ADDITIVE_WALK_ROOT ADDITIVE_WALK ADDITIVE_LOWREADY_ROOT ADDITIVE_LOWREADY
ADDITIVE_HEAT_COOLDOWN_LOOP_ROOT ADDITIVE_HEAT_COOLDOWN_LOOP ADDITIVE_OVERHEAT_IN_ROOT
ADDITIVE_OVERHEAT_IN ADDITIVE_OVERHEAT_LOOP_ROOT ADDITIVE_OVERHEAT_LOOP ADDITIVE_CRAWL_IN_ROOT
ADDITIVE_CRAWL_IN ADDITIVE_CRAWL_LOOP_ROOT ADDITIVE_CRAWL_LOOP ADDITIVE_CRAWL_LOOP_LEFT_ROOT
ADDITIVE_CRAWL_LOOP_LEFT ADDITIVE_CRAWL_LOOP_RIGHT_ROOT ADDITIVE_CRAWL_LOOP_RIGHT
ADDITIVE_PRONE_DROP_ROOT ADDITIVE_PRONE_DROP ADDITIVE_STAND_TO_PRONE_ROOT ADDITIVE_STAND_TO_PRONE
ADDITIVE_PRONE_TO_STAND_ROOT ADDITIVE_PRONE_TO_STAND UNKNOWN_171 FLINCH_SMALL_2 FLINCH_SMALL_4
FLINCH_SMALL_6 FLINCH_MEDIUM_2 FLINCH_MEDIUM_4 FLINCH_MEDIUM_6 FLINCH_LARGE_2 FLINCH_LARGE_4
FLINCH_LARGE_6 FLINCH_ADS_2 FLINCH_ADS_4 FLINCH_ADS_6 ADDITIVE_EMPTY_ROOT ADDITIVE_EMPTY
ADDITIVE_SCRIPTED_ROOT ADDITIVE_SCRIPTED
""".split()
_TABLES = ("szXAnims", "szXAnimsLeftHanded", "szXAnimsRightHanded")
_HYBRID = ("HYBRID_SIGHT_ON", "HYBRID_SIGHT_OFF")
_RELOAD = ("RELOAD_START", "RELOAD_END")
_MULTIPLE = tuple(SLOTS[90:106])
_CANDIDATES = ("RECHAMBER_ALT", "RELOAD_START_ALT", *_HYBRID, "ADS_RECHAMBER",
               *_MULTIPLE[1:8], *_MULTIPLE[9:])
_MODES = {"primary": ("",), "alternate": (":alt",), "both": ("", ":alt")}
_IDLES = {"idle": "IDLE", "emptyIdle": "EMPTY_IDLE"}


def _bindings(data):
    bindings = {slot: set() for slot in SLOTS}
    for key in _TABLES:
        table = data.get(key)
        if table is None and key != "szXAnims":
            continue
        if not isinstance(table, dict) or table.keys() != bindings.keys():
            raise ValueError(f"Expected a complete S2 animation table in {key}")
        for slot, clip in table.items():
            if clip != "":
                bindings[slot].add(reference_name(clip))

    rows = data.get("animOverrides")
    if rows is not None:
        if not isinstance(rows, list):
            raise ValueError("Expected an array in animOverrides")
        for i, row in enumerate(rows):
            index = row.get("animTreeType") if isinstance(row, dict) else None
            if type(index) is not int or not 0 <= index < len(SLOTS):
                raise ValueError(f"Invalid animOverrides[{i}].animTreeType")
            if not row.get("overrideAnim") and not row.get("altmodeAnim"):
                raise ValueError(f"Missing animation in animOverrides[{i}]")
            for field in ("overrideAnim", "altmodeAnim"):
                if row.get(field) != "":
                    bindings[SLOTS[index]].add(reference_name(row.get(field)))
    return bindings


def _conflicts(data, bindings):
    blocked = {}

    def protect(slots, peers, *flags):
        reason = next((key for key in flags if data.get(key) is not False), None)
        reason = reason or next((key for key in peers if bindings[key]), None)
        if reason:
            blocked.update(dict.fromkeys(slots, reason))

    protect(("RECHAMBER_ALT",), ("RECHAMBER_ALT", "RECHAMBER"), "boltAction")
    protect(("ADS_RECHAMBER",), ("ADS_RECHAMBER", "RECHAMBER"), "boltAction", "rechamberWhileAds")
    protect(_HYBRID, _HYBRID)
    protect(("RELOAD_START_ALT",), ("RELOAD_START_ALT", *_RELOAD), "segmentedReload", "multipleReload")
    protect(_MULTIPLE, _MULTIPLE + _RELOAD, "multipleReload", "segmentedReload", "useFastReloadAnims")
    overrides = data.get("reloadOverrides")
    if overrides is not None and not isinstance(overrides, list):
        raise ValueError("Expected an array in reloadOverrides")
    if overrides:
        blocked.update(dict.fromkeys(_MULTIPLE, "reloadOverrides"))
    return blocked


def inspect(data):
    """Show slot availability before project overrides and mod settings."""
    if not isinstance(data.get("szInternalName"), str):
        raise ValueError("Expected an S2 weapon definition with szInternalName")
    blocked = _conflicts(data, _bindings(data))
    return {"weapon": data["szInternalName"],
            "available": [slot for slot in _CANDIDATES if slot not in blocked],
            "blocked": {slot: blocked[slot] for slot in _CANDIDATES if slot in blocked}}


def allocate(template, data, spec, clips, aimed_release):
    tracks = spec.get("animationTracks")
    if not isinstance(tracks, dict) or not 1 <= len(tracks) <= len(_CANDIDATES):
        raise ValueError(f"Expected 1 to {len(_CANDIDATES)} animationTracks")
    if len({label.casefold() for label in tracks}) != len(tracks):
        raise ValueError("Case-insensitive name collision in animationTracks")
    mode = spec.get("trackMode", "primary")
    if not isinstance(mode, str) or mode not in _MODES:
        raise ValueError("Expected primary, alternate or both for trackMode")
    name = data["szInternalName"]
    blocked, used = {}, set()
    for definition in (template, data):
        bindings = _bindings(definition)
        blocked.update(_conflicts(definition, bindings))
        used.update(clip.casefold() for values in bindings.values() for clip in values)
    if name.casefold() in aimed_release:
        blocked["ADS_RECHAMBER"] = "aimedRelease"

    profile = {}
    for key, slot in _IDLES.items():
        if key in spec:
            clip = reference_name(spec[key])
            if data["szXAnims"][slot] != clip or bindings[slot] != {clip}:
                raise ValueError(f"{key} must match {slot} across hands and overrides")
            profile[key] = clip

    assigned, automatic = {}, []
    for label, track in sorted(tracks.items()):
        asset_name(label)
        if isinstance(track, str):
            track = {"clip": track}
        check_keys(track, {"clip", "slot"}, f"animationTracks.{label}")
        clip = reference_name(track.get("clip"))
        if clip not in clips:
            raise ValueError(f"Declare {clip} in animations or references.xanim")
        if clip.casefold() in used:
            raise ValueError(f"Animation {clip} is already bound")
        used.add(clip.casefold())
        if "slot" not in track:
            automatic.append(clip)
            continue
        slot = track["slot"]
        if slot not in _CANDIDATES:
            raise ValueError(f"Cannot reserve slot {slot!r}")
        if slot in assigned or slot in blocked:
            raise ValueError(f"{slot} conflicts with {blocked.get(slot, 'another track')}")
        assigned[slot] = clip

    available = [s for s in _CANDIDATES if s not in assigned and s not in blocked]
    if len(automatic) > len(available):
        reasons = ", ".join(sorted({blocked[s] for s in _CANDIDATES if s in blocked}))
        raise ValueError(f"Need {len(automatic)} free slots, found {len(available)}. Blocked by {reasons}")
    assigned.update(zip(available, automatic))
    data["szXAnims"].update(assigned)
    profile["reservations"] = assigned
    return {name + suffix: profile for suffix in _MODES[mode]}


def verify(source, packed):
    for key in (*_TABLES, "szInternalName", "animOverrides", "reloadOverrides", "boltAction",
                "rechamberWhileAds", "multipleReload", "segmentedReload", "useFastReloadAnims"):
        if type(packed.get(key)) is not type(source.get(key)) or packed.get(key) != source.get(key):
            raise ValueError(f"Compiled {source['szInternalName']} differs in {key}")
