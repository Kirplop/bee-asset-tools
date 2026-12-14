# Project files

Save `project.json` next to your exports. Each key under `models` or `animations` names an output asset. Omit sections you don't need.

```json
{
  "models": {
    "door": {
      "source": "door.glb",
      "materials": {"panel": "mo/door_panel"}
    }
  },
  "animations": {
    "door_open": {
      "source": "open.xanim",
      "cues": {"click": "door_click"}
    },
    "door_close": "close.xanim"
  },
  "sounds": "audio.json"
}
```

```sh
bee-assets build project.json --check
bee-assets build project.json out
```

`--check` builds in a temporary directory. The second command keeps the prepared assets and zone CSV. Check the report for external references the target map needs to load.

## Files and paths

- `models`, `animations`, `images`, `materials`, `effects`, `weapons` and `references` accept an object or the path to a JSON object. Paths in these sections stay relative to `project.json`, even in separate files.
- `sounds` points to a [sound manifest](sounds.md). Paths in it start at the sound manifest's directory.
- Each manifest can read files in its own directory and subdirectories. Linked input paths are rejected. To share inputs, use `--input-root` with the smallest local folder containing the project and its inputs.

## Models and animations

For each [model](models.md), use `scale` to change the size and `hide` to omit geometry by joint name. The material map can be inline or in a separate JSON file.

Set `animation_defaults` to share `idle`, `reference`, `skeleton`, `rig`, `fps`, `loop` or `cues` across clips. Settings on a clip override the defaults. Both `rig` and `cues` accept an object or a JSON file. See [Animations](rigs.md) for retargeting and event mappings.

## Materials and textures

The door example references `mo/door_panel`. To supply the material, add these sections to the project.

```json
{
  "images": {"panel_color": "panel.dds"},
  "materials": {
    "mo/door_panel": {
      "template": "panel.json",
      "textures": {"color": "panel_color"}
    }
  }
}
```

Use an S2 material dump with the required texture slots. Select slots by `color`, `normal`, `specular`, `occlusion` or decimal `nameHash`. Other slots keep their template values. DDS images are copied without conversion.

## Effects, definitions and scripts

```json
{
  "effects": "effects.json",
  "weapons": {
    "demo_zm": {
      "template": "templates/base_zm.json",
      "overrides": {
        "szDisplayName": "Demo",
        "gunModel": {"0": "demo_view"}
      }
    }
  },
  "references": {"xmodel": ["demo_view"]},
  "mod": {
    "name": "Demo",
    "mode": "zm",
    "version": "1",
    "scripts": ["mp/zombies/demo.gsc"]
  }
}
```

Use the [sprite format](effects.md) for `effects.json`. Start each weapon definition with a complete S2 dump. The asset name sets `szInternalName`. Override existing fields with matching types. Replace array entries by index or supply a full array of the same length.

List stock assets by type under `references`. The example expects the map to supply `demo_view`. To include a custom model, define it under `models`.

List GSC files in `mod.scripts` relative to `scripts/` and UI Lua files in `mod.ui_scripts` relative to `ui_scripts/`. The example copies `scripts/mp/zombies/demo.gsc` and writes `meta.json`.

For a Lua controller that positions a dial and spins a rotor, see [Viewmodel animation controls](animation-tracks.md).

## Compile and install

```powershell
bee-assets build project.json compiled --zone mod --zonetool .\tools\zonetool.exe
```

Only `--zonetool` selects an executable. Use a trusted local build and review the inputs. Passing `--check` instead of an output directory also runs the compiler if you supply `--zonetool`.

For models, the compiler checks the S2 model base layout and sets an empty table's default index to `0xff` before rebuilding. An unknown layout stops the build. Use `--direct` only if your ZoneTool already handles the empty table correctly.

For a project with `mod` settings, copy `meta.json` and `zone/mod.ff` into a fresh test mod on each peer. Include `scripts/` and `ui_scripts/` when present. Preserve the directory layout. Keep `zonetool/` and `zone_source/` with your build files.
