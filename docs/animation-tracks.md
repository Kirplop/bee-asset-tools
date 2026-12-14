# Viewmodel animation controls

Use a position to show a value on a dial and a rate to spin a rotor. BAT assigns each clip a free slot in the first-person model's animation table. Your Lua code addresses the clip by name, so the slot can change between builds.

## Try the example

After [installing BAT](../README.md#install), run these commands in a fresh directory. If you ran the example in the README, use the files you already created.

```sh
bee-assets demo tracks-demo --tracks
bee-assets inspect tracks-demo/base.json
bee-assets build tracks-demo/project.json tracks-out
```

The sample contains a minimal slot table and two CAST clips. You can check the assignments and read the controller without S2x or ZoneTool. For [in-game playback](#test-in-game), supply a complete S2 definition and a matching model.

Open `tracks-demo/project.json`. Under `weapons.demo_zm.animationTracks`, the label `dial` points to `demo_dial`. The project's `animations` entry for `demo_dial` points to `dial.cast`.

| Project label | Clip name in Lua | Bone and motion | Slot in this example |
| --- | --- | --- | --- |
| `dial` | `demo_dial` | `j_dial` turns 120° | `RELOAD_START_ALT` |
| `rotor` | `demo_rotor` | `j_rotor` turns 360° in a loop | `HYBRID_SIGHT_ON` |

The sample sets `boltAction` to `true`, so `inspect` lists both rechamber slots as blocked. Compare `viewmodelAnimations.demo_zm.reservations` in `tracks-out/meta.json` with `szXAnims` in `tracks-out/zonetool/mod/weapons/demo_zm.json`. The slot and clip pairs should match.

## Change an assignment

Replace the value of `animationTracks` in `tracks-demo/project.json` with this object.

```json
{
  "dial": {"clip": "demo_dial", "slot": "HYBRID_SIGHT_OFF"},
  "rotor": "demo_rotor"
}
```

```sh
bee-assets build tracks-demo/project.json --check
```

The report now puts the dial in `HYBRID_SIGHT_OFF` and the rotor in `RELOAD_START_ALT`. Try `RECHAMBER_ALT` for the dial and run the check again. BAT reports a conflict with `boltAction`. Restore `"dial": "demo_dial"` to let BAT choose again. The check leaves `tracks-out/` unchanged.

BAT considers 19 of the 188 S2 slots. It assigns pinned clips first, then processes the remaining labels in alphabetical order. `inspect` checks the template alone. A project build checks both the original and edited definitions, including hand-specific bindings, animation overrides, reload settings and `sustainedFire.aimedRelease`. Clearing a native binding in an override does not free its slot.

## Drive the clips from Lua

Open `tracks-demo/ui_scripts/mp/demo_tracks/__init__.lua`. The Zombies controller updates every 100 ms. The dial rises and the rotor spins forward for two seconds. Both pause for one second, reverse for two seconds, then release and repeat. If either clip becomes unavailable, the controller releases the pair and restarts when both are ready.

| UI Lua call | Effect |
| --- | --- |
| `mods.setviewmodeltime(0, "demo_dial", 0.5)` | Hold the dial halfway through its clip, at 60°. A position from 0 to 1 sets the rate to zero. |
| `mods.setviewmodelrate(0, "demo_rotor", 1)` | Play one cycle per second. Rates range from −64 to 64. Zero pauses and negative rates reverse playback. |
| `mods.clearviewmodelanim(0, "demo_rotor")` | Release control of the rotor. Clear the dial separately. |

The first argument selects local player `0` or `1`. Use the exact, case-sensitive clip name. A call returns `true` when at least one hand accepts it. Native actions such as reloading can temporarily hide a track. After a weapon or mode change, reapply the current value when the clip becomes available.

To show a live charge reading, replace the timed sequence after the function checks with an update like this. Supply the current `charge` and a positive `capacity` on each client.

```lua
local position = math.max(0, math.min(1, charge / capacity))
mods.setviewmodeltime(0, "demo_dial", position)
```

Call `mods.clearviewmodelanim(0, "demo_dial")` when you want to release the dial. These calls affect local playback only.

## Use your own project

1. Start with a working [S2 project](projects.md). Declare each clip in `animations` or, for an existing zone asset, `references.xanim`. Choose a distinct, unused clip for each track. Match its bone names and local transforms to the [target rig](rigs.md).
2. Add `animationTracks` to the weapon entry. For alternate fire, set `trackMode` beside it to `"alternate"` or `"both"`. The default is `"primary"`. BAT appends `:alt` to the alternate entry in `meta.json`.
3. To restore idle motion after firing, you can set `idle` or `emptyIdle` beside `animationTracks`. Each must match the existing `IDLE` or `EMPTY_IDLE` clip across hands and overrides. Omit any idle your model lacks.
4. Set `mod.mode` to `"zm"` for the sample. BAT also accepts `"mp"` and `"mp,zm"`, but the sample controller runs only in Zombies. Copy it into `ui_scripts/mp/demo_tracks/__init__.lua` and list `"mp/demo_tracks/__init__.lua"` in `mod.ui_scripts`. Update both the playback and clear calls when you rename a clip.
5. Copy the sample's top-level `required_functions` list for the calls you use. Run `bee-assets build project.json --check` from your project directory and review `viewmodelAnimations` in the report.

## Test in game

Use an S2x build that includes [#206](https://github.com/Brentdevent/S2x/pull/206). BAT's [runtime check](../README.md#check-map-and-script-dependencies) compares your declarations with a supplied function list. Without that list, the sample reports `functions.status` as `unchecked`. A passing check alone cannot confirm playback.

[Compile and install](projects.md#compile-and-install) the complete project, including `ui_scripts/`. Equip the configured weapon through your mod. The controller only drives the animations.

- **Neither part moves.** Confirm that the controller loads and all three functions exist. Check the return value of each playback call with the weapon equipped and idle.
- **One call returns false.** Compare the clip name with the active mode's reservations in `meta.json`. Check whether an attachment or hand override changes that clip.
- **A call succeeds but the part stays still.** Check the clip's bone against the equipped model. Try the dial at positions `0` and `1` while idle, then repeat after a reload and a weapon switch.
