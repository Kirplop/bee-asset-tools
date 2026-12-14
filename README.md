# Bee’s Asset Tools

Bee’s Asset Tools (BAT) converts exported assets for Call of Duty: WWII, prepares an S2 ZoneTool project and checks its dependencies. You can do this without installing S2x. Compiling and verifying a fastfile requires S2 ZoneTool.

## User manual

[Read the manual (PDF)](docs/BAT-Manual.pdf) · [Download the companion files (ZIP)](docs/BAT-Manual.zip?raw=true)

The ZIP includes the manual, its LaTeX source and nine exercises. Extract it, open `BAT-Manual/Quickstart.txt` and set `$repo` to the BAT folder containing `pyproject.toml`. Only the final exercise requires S2 ZoneTool.

The optional **Paralyzer** example starts with a viewmodel GLB and an idle clip. Open `BAT-Manual/Paralyzer/Start.txt` to try it. The ZIP includes manifests and input lists for the rig, audio, effects and weapon definition. The manual explains which scripts and client features the playable mod uses.

## Install

Use Python 3.10 or newer. From the repository root, run these commands in PowerShell.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\Activate.ps1
bee-assets --help
```

Pip installs NumPy and SciPy. If PowerShell blocks activation, use `.\.venv\Scripts\bee-assets.exe` in place of `bee-assets`.

On Linux or macOS, run `python3 -m venv .venv`, `source .venv/bin/activate` and `python -m pip install .`.

## Try the demo

Generate a triangle, a one-second animation and a tone. The demo runs without game files or ZoneTool.

```sh
bee-assets demo sample
bee-assets build sample/project.json --check
bee-assets build sample/project.json out
bee-assets inspect out/zonetool/mod/xanim/demo_bob.cast
```

Look for `demo_peak` at frame 15. The build writes three assets to `out/zonetool/mod/`, lists them in `out/zone_source/mod.csv` and saves a report in `out/compatibility.json`. Use `--check` to print the report without keeping the build files.

## Control a dial and rotor from Lua

Run the [viewmodel animation example](docs/animation-tracks.md) to see how BAT finds free animation slots and connects two clips to a Lua controller.

```sh
bee-assets demo tracks-demo --tracks
bee-assets inspect tracks-demo/base.json
bee-assets build tracks-demo/project.json tracks-out
```

You can inspect the assignments in `tracks-out/meta.json` without game files. In-game playback requires a complete S2 weapon definition, a matching model and an S2x build that includes [#206](https://github.com/Brentdevent/S2x/pull/206).

## Use your own assets

Start with [a project file](docs/projects.md) or convert files individually. Exports from other games work when their formats and rigs match the importers. Extract the files from game archives first.

| Guide | Input | Output |
| --- | --- | --- |
| [Models](docs/models.md) | Embedded GLB with triangle meshes | CAST model |
| [Animation retargeting](docs/rigs.md) | Type 1 v19, CAST or skinned GLB clip and an optional target pose | CAST animation |
| [Sounds](docs/sounds.md) | WAV files and an optional S2 alias template | 48 kHz PCM samples and aliases |
| [Sprite settings](docs/effects.md) | Sprite definitions or supported S2 FX dumps | ZoneTool FX binary |
| [Projects](docs/projects.md) | Asset mappings, DDS textures, S2 templates and optional GSC or Lua scripts | Zone source, asset files and optional mod metadata |

Use assets you have permission to use. Keep local exports under `local/` or outside the repository. Choose new filenames and empty output directories.

### Animations

For first-person arms, follow [Retarget a held object to S2 hands](docs/retargeting.md). It covers choosing a reference pose, checking the grip and converting a set of clips.

Use `anim` or a project's `animations` entries to convert a clip. The same input formats work with `--idle`. Supply a Z-up CAST animation or model for `--reference` when retargeting.

```sh
bee-assets inspect turn.glb
bee-assets anim turn.glb turn.cast --fps 60 --loop
bee-assets anim turn.cast faster.cast --fps 72
```

- **GLB** requires one skin and one animation. Use `LINEAR` or `STEP` translation and rotation on skin joints. The default sample rate is 30 fps. In the example, the first conversion samples the motion at 60 fps.
- **CAST** accepts one Z-up animation with absolute local translation and quaternion rotation curves. As with v19, `--fps` changes playback speed. The second conversion plays the same frames at 72 fps.

### Effects

Each entry under `effects` can be a list of sprites or a path to an S2 ZoneTool FX dump. Run `bee-assets inspect glow.bin` to see the element types and dependencies before importing a dump.

The importer supports billboard, oriented and rotated sprites, tails, lines, clouds, spark clouds, models, omni lights, sounds and child effects. Supply the referenced assets in the project or the target zones.

For repeating sprites, set `interval` to the time between spawns in milliseconds. Set `atlas` to `[columns, rows]` to play a texture sheet once over each sprite's lifetime. Both dimensions must be powers of two, with at most 256 frames in total.

## Check map and script dependencies

Repeat `--inventory` for each map or shared zone the game loads. Use the listings from ZoneTool's `listzone` command. The checker matches asset type and name. A row such as `material,halo` supplies a material. A row such as `material,,halo` only references it.

Try a strict check with the demo's only external asset and an example script function in PowerShell.

```powershell
'material,$default' | Set-Content -Encoding ascii sample/map.zone
'{"functions":["getWeather"]}' | Set-Content -Encoding ascii sample/host.json
bee-assets build sample/project.json --check --strict `
  --inventory sample/map.zone --runtime sample/host.json `
  --require-function getWeather
```

For your own project, list required functions in the top-level `required_functions` array in `project.json` or repeat `--require-function`. The runtime profile lists available functions. The checker uses these declarations without running scripts or querying a client. If your scripts need no extra functions, set `"required_functions": []`.

The report gives separate results for `references` and `functions`. A dependency can be `missing` from the supplied data or `unchecked` when the necessary information is absent. With `--strict`, either result prints the report and exits with code 1 before writing the output directory.

## Compile a fastfile

Supply a trusted S2 ZoneTool executable. Replace the example path with its location on your machine.

```powershell
bee-assets probe --zonetool .\tools\zonetool.exe
bee-assets build sample/project.json compiled --zonetool .\tools\zonetool.exe
```

`probe` runs the tool and reports its version and advertised commands. The version is `null` if it cannot be detected. A build probes automatically and lists successful commands under `confirmed`.

The compiler runs `verifyzone` and checks the packed asset list before writing `compiled/zone/mod.ff`. The report includes external references discovered during compilation. A `verified` fastfile can still have missing map assets or script functions. Review supplied templates and scripts before loading the mod.

## Tests

Run `python -m unittest discover -s tests` in the active environment. The tests generate their own inputs.

## License

[MIT](LICENSE)
