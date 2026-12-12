# Bee’s Asset Tools

An independent toolkit for Call of Duty: WWII modding. Convert exported assets, build an S2 ZoneTool project and verify the compiled fastfile.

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

Look for `demo_peak` at frame 15. The build writes three assets to `out/zonetool/mod/` and lists them in `out/zone_source/mod.csv`.

## Use your own assets

Start with [a project file](docs/projects.md) or convert files individually. Exports from other games work when their formats and rigs match the importers. Extract the files from game archives first.

| Guide | Input | Output |
| --- | --- | --- |
| [Models](docs/models.md) | Embedded GLB with triangle meshes | CAST model |
| [Animations](docs/rigs.md) | Type 1 v19 clip, optional target pose | CAST animation |
| [Sounds](docs/sounds.md) | WAV files and an optional S2 alias template | 48 kHz PCM samples and aliases |
| [Effects](docs/effects.md) | Sprite definitions and material names | ZoneTool FX binary |
| [Projects](docs/projects.md) | Asset mappings, DDS textures, S2 templates and optional GSC scripts | Zone source, asset files and optional mod metadata |

Use assets you have permission to use. Keep local exports under `local/` or outside the repository. Choose new filenames and empty output directories.

## Compile a fastfile

Supply a trusted S2 ZoneTool executable. Replace the example path with its location on your machine.

```powershell
bee-assets build sample/project.json compiled --zonetool .\tools\zonetool.exe
```

The compiler runs `verifyzone` and checks the packed asset list before writing `compiled/zone/mod.ff`. Review any supplied templates and scripts before loading the mod.

## Tests

Run `python -m unittest discover -s tests` in the active environment. The tests generate their own inputs.

## License

[MIT](LICENSE)
