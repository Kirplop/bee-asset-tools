# Retarget a held object to S2 hands

Use this when a first-person model loads but the hands miss the grip or the fingers twist. Retargeting fits the motion to the lengths of the S2 arms and transfers finger movement relative to the source grip. Start with the idle and one motion that takes the hands through a wide arc.

## Choose four files

Put your exports in an empty folder. This example uses short filenames for a T6 idle and raise. Substitute your own filenames throughout.

| File | Where it comes from | What it supplies |
| --- | --- | --- |
| `raise.xanim` | Source first-person raise clip | Motion to transfer |
| `idle.xanim` | Idle from the same source rig and grip | Finger rest rotations and palm landmarks |
| `arms.cast` | An S2 first-person idle with a similar grip | Target arm lengths, joint axes and finger pose |
| `prop.glb` | The source first-person model held in the hands | Names of moving parts to carry over |

For example, a Buried export pairs `viewmodel_paralyzer_pullout` with `viewmodel_paralyzer_idle` and `t6_wpn_zmb_slowgun_view_lod0.glb`. The two clips can keep their extensionless names.

For the S2 pose, choose an idle with bent elbows and both hands in view. With an S2 ZoneTool build that supports CAST dumps, run this in a fresh working directory from PowerShell. Set `$zt` to the path of your executable and `$zone` to the path of WWII's `common_zm_mp.ff`.

```powershell
& $zt -game s2 -path $PWD.Path -no_cache -castdump dumpasset xanim va_teslagun_idle $zone
if ($LASTEXITCODE) { throw 'Idle export failed' }
Copy-Item -LiteralPath dump/assets/xanim/va_teslagun_idle.cast -Destination arms.cast
```

You can also use a Z-up CAST model containing the target arm skeleton. BAT reads local bone transforms from a model or the first key of each curve from a reference animation.

## Check the joints

```sh
bee-assets inspect idle.xanim
bee-assets inspect raise.xanim
bee-assets inspect arms.cast
bee-assets inspect prop.glb
```

Check one side first. The default left arm uses the following names. Replace `le` with `ri` for the right arm.

| Check | Source | Target |
| --- | --- | --- |
| Arm | `j_shoulder_le`, `j_elbow_le`, `j_wrist_le` in both clips | Same joints plus `j_clavicle_le` |
| Index finger | `j_index_le_0` through `_2` in the idle | `j_index_le_1` through `_3` |
| Attachment | `tag_weapon` in both clips | BAT computes `tag_weapon_left` relative to the solved wrist |

Check the other four fingers too. A missing finger track in the moving clip uses its idle rotation. If your names differ, use the [rig settings](rigs.md#s2-arms-and-hands). For example, `"source": {"j_shoulder_le": "upper_arm_L"}` tells BAT where to find the left shoulder in both source clips.

## Convert the idle first

Run the commands from the folder containing the four files. Use fresh output names on each run.

```sh
bee-assets anim idle.xanim held_idle.cast --idle idle.xanim --reference arms.cast --skeleton prop.glb
bee-assets inspect held_idle.cast
bee-assets anim raise.xanim held_raise.cast --idle idle.xanim --reference arms.cast --skeleton prop.glb
bee-assets inspect held_raise.cast
```

The first command uses the idle twice. The first argument supplies the motion. The second copy after `--idle` establishes the neutral grip for the entire set.

In `animations[0].tracks`, look for both wrists, `tag_weapon_left`, `tag_weapon_right` and a moving part shared by the clip and the model, such as `j_chain`. For the Buried raise, expect frame 65 as the last frame at 30 fps and a pullout cue on frame 21.

Preview the CAST clips with the target arms and held model in your animation editor. Check the idle grip, the widest part of the raise and the return to idle. A track list can confirm that a joint was exported. Only playback shows whether the fingers stay in contact.

## Build the set

Once the two clips fit, save this as `project.json` beside the inputs. Keep the same idle, reference and skeleton for clips that share the grip.

```json
{
  "animation_defaults": {
    "idle": "idle.xanim",
    "reference": "arms.cast",
    "skeleton": "prop.glb"
  },
  "animations": {
    "held_idle": "idle.xanim",
    "held_raise": {"source": "raise.xanim", "loop": false}
  }
}
```

```sh
bee-assets build project.json --check
bee-assets build project.json out
bee-assets inspect out/zonetool/mod/xanim/held_raise.cast
```

In the S2 definition's `szXAnims` table, set `IDLE` to `held_idle` and `RAISE` to `held_raise`. This example builds only the clips. See [Projects](projects.md) for including the model and definition.

For a non-looping v19 or CAST clip, divide the last frame by the desired duration in seconds to set `fps`. A raise ending at frame 65 needs 43.3333 fps to finish in 1.5 seconds. The cue on frame 21 then plays about 0.485 seconds into the raise. See [Connect an exported sound to a clip](sounds.md#connect-an-exported-sound-to-a-clip) to map that cue.

## Diagnose a bad fit

| Symptom | First check |
| --- | --- |
| Hands look unchanged | Supply both `--idle` and `--reference`. Running `anim` with just the input and output converts the file format. |
| Missing reference bone | Check the S2 torso and clavicle names in `arms.cast`. Use `"torso": []` only when the clavicle is the root. |
| Degenerate arm pose | Check both rigs for a straight elbow or a zero-length segment. Inspect the moving clip at full extension. |
| Palm alignment fails | Check for two finger bases pointing in different directions from the wrist. Check the source and target numbering above. |
| A moving part disappears | Look for its joint in the source clip and the first-person model. Pass the model to `--skeleton` or add a missing joint to `passthrough`. |
| The hand slips only when a handle pivots | Compare the source wrist with the handle at both ends of its travel. BAT follows the source wrist. If the handle moves independently, constrain the hand to the handle in your editor and bake the corrected motion. |
