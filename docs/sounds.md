# Loaded sounds

An S2 sound alias connects a sample to playback settings such as routing, pitch and distance. Use a WAV you supply and a ZoneTool S2 alias dump with the playback behavior you want.

## Convert WAVs

Save this as `audio.json` next to `bell.wav`.

```json
{
  "samples": {
    "door_bell": "bell.wav"
  }
}
```

```sh
bee-assets inspect bell.wav
bee-assets sounds audio.json out
```

The command writes `out/loaded_sound/door_bell.wav` and `out/zone.csv`. Use a new output directory for each build. Relative input paths start at the manifest's directory. Sample and alias IDs use 1–128 ASCII letters, digits, hyphens or underscores. Names within each group must be unique even if case is ignored.

Use a mono or stereo RIFF/WAVE file with 8-, 16-, 24- or 32-bit PCM or 32- or 64-bit floating-point audio. The converter resamples to 48 kHz, writes signed 16-bit PCM and reads each output back to verify it. It preserves the original channel count for a single file. A 48 kHz signed 16-bit input passes through sample-for-sample.

## Build limits

The converter checks the WAV header, duration and frame layout before decoding. Each input may contain up to 64 MiB, 120 seconds and 12 million sample values across both channels. Common rates such as 44.1, 48, 96 and 192 kHz work directly. For unusual rates, convert to 48 kHz first if either term of the reduced resampling ratio exceeds 1024.

Each mix may span 120 seconds with up to 128 layers. A manifest can define up to 1,024 samples and 1,024 aliases. Split large batches if they exceed 4,096 WAV reads, 128 million sample values including processing and mixing, 8,192 variations or 64 MiB of template reads. The first row of a template must fit in 32 KiB of compact JSON.

## Mix cues and generate aliases

This example schedules two sounds against a 30 fps animation and plays a separate room tone alongside the mix. Supply your own `templates/spatial.json` from a non-looping 3D S2 alias dump.

```json
{
  "samples": {
    "latch": {
      "fps": 30,
      "channels": 1,
      "layers": [
        {"file": "click.wav", "frame": 6},
        {"file": "clack.wav", "frame": 22, "gain_db": -4}
      ]
    },
    "echo_a": "echo_a.wav",
    "echo_b": "echo_b.wav"
  },
  "aliases": {
    "door_close": {
      "template": "templates/spatial.json",
      "mode": "3d",
      "loop": false,
      "samples": ["latch"],
      "volume_db": -3,
      "pitch_cents": [-25, 25],
      "distance": [80, 600],
      "secondary": "door_echo"
    },
    "door_echo": {
      "template": "templates/spatial.json",
      "samples": ["echo_a", "echo_b"]
    }
  }
}
```

Mixes default to mono and 30 fps. Use the animation's **output fps** if you changed its playback speed. Each layer starts at the nearest audio sample to `frame / fps` seconds. The first frame is 0. Layers default to frame 0 and 0 dB gain. Mono mixes average the stereo channels. Stereo mixes send a mono layer equally to both channels. If peaks would clip, the whole mix is attenuated to fit.

Each alias copies the first row of its template. Choose a complete alias dump with suitable flags, speaker map, falloff curves and bus settings. The generator replaces its sample, length, variation, context and alias references and clears donor subtitles. It doesn't copy the donor audio. The tool checks the template's flags and referenced names but leaves validation of the full engine schema to ZoneTool.

| Alias field | Behavior |
| --- | --- |
| `template` | Required path to an S2 sound alias JSON dump. |
| `samples` | Required list of 1–255 sample IDs. Multiple entries are playback variations. |
| `mode`, `loop` | Optional checks against template flags. Choose `"2d"` for listener-relative audio or `"3d"` for spatial audio. Use a Boolean for looping. |
| `volume_db` | Gain in dB relative to unity, as one number or `[min, max]`. Defaults to template volume. |
| `pitch_cents` | Pitch offset in cents, as one number or `[min, max]`. Defaults to template pitch. |
| `distance` | Near and far distances in game units for a 3D alias. Defaults to the template distances. |
| `falloff` | Volume curve name for a 3D alias. The target zone must provide this curve. |
| `polyphony` | Maximum simultaneous voices for the alias, from 1 to 255. Defaults to the template value. |
| `secondary` | Another alias in this manifest. Cycles and missing aliases fail the build. |

For conditional variations, use a default sample first, then group variations by context. For example, `["echo_a", {"sample": "echo_b", "context": "room"}]` references a context called `room`. That context must exist in your target zone.

## Connect an exported sound to a clip

The [retargeting example](retargeting.md) has a cue named `sndnt#fly_paralyzer_pullout` on frame 21. The cue marks when to play a sound. The S2 alias chooses the sample and how it plays.

If you used OpenAssetTools to export a T6 sound bank, use the WAVs and `.aliases.csv` as inputs to this process. BAT reads a JSON manifest. The CSV lookup is manual.

1. Find the row with `Name` equal to `fly_paralyzer_pullout`. Follow `FileSource` to the exported WAV and copy it next to `project.json` as `raise.wav`.
2. Match `PanType` and `Looping` to a loaded S2 alias template. For this cue, save a non-looping 2D template with zero start delay as `handling.json`. BAT checks the mode and loop flags and inherits `startDelay` from the template.
3. Save the following as `audio.json` in the same folder. This mix uses 100 as the source level for unity gain, so a source volume of 91 becomes −9 dB. Choose the reference level for your own mix before converting `VolMin` and `VolMax`.

```json
{
  "samples": {"raise_sample": "raise.wav"},
  "aliases": {
    "raise_sound": {
      "template": "handling.json",
      "samples": ["raise_sample"],
      "mode": "2d",
      "loop": false,
      "volume_db": -9,
      "pitch_cents": 0,
      "polyphony": 8
    }
  }
}
```

Add `"sounds": "audio.json"` at the top level of `project.json`. Replace the value of `held_raise` under `animations` with this object.

```json
{
  "source": "raise.xanim",
  "loop": false,
  "cues": {"sndnt#fly_paralyzer_pullout": "raise_click"}
}
```

```sh
bee-assets build project.json out-audio
bee-assets inspect out-audio/zonetool/mod/xanim/held_raise.cast
```

Look for `raise_click` at frame 21 in `notes`. Each `cues` object keeps only the listed events plus the final `end` marker. Include any other cues you need.

In the S2 definition, set one available entry of `notetrackSoundMap` to `{"Key": "raise_click", "Value": "raise_sound"}`. The key matches the exported event. The value matches the alias in `audio.json`.

For larger exports, group rows by `Name`. List matching variations in source order under `samples` and reuse a sample ID for repeated files. Check that the rows share playback settings before grouping them. A `Secondary` names another alias that plays alongside the first. Check rows with a blank `FileSource` for such links before skipping them.

## Pack the results

Copy `loaded_sound/` and, if generated, `sounds/` into your ZoneTool mod asset directory. Merge `zone.csv` into the zone source before any assets that reference these aliases. It lists external curve and context references first, then samples and dependency-ordered aliases. Supply any additional assets required by your template. Use the alias ID in your mod's sound fields or animation cue mapping. Verify the packed zone and test both local and remote playback in-game.
