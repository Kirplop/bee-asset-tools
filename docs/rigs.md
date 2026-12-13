# Animations

For a worked example with first-person arms, see [Retarget a held object to S2 hands](retargeting.md).

Use a type 1 v19 clip, a Z-up CAST animation or a [skinned GLB animation](../README.md#animations). The importer reads the header, so a v19 filename can omit the extension.

```sh
bee-assets inspect open.xanim
bee-assets anim open.xanim open.cast
```

Without a target pose the converter keeps the source tracks. For v19 and CAST, `--fps` changes playback speed without resampling. For GLB it sets the sample rate. Use `--loop` or `--no-loop` to override looping.

Pass `--cues events.json` to keep and rename selected events. For example, `{"click": "door_click"}` keeps only `click` and names it `door_click`. To play a sound on that event, map `door_click` to a sound alias in your mod. Each output clip gets a final `end` marker.

## Retargeting

Choose a source idle clip that uses the same rig as the moving clip. Supply a target CAST file containing one absolute animation or one model with local bone positions and rotations. The first key of each animation curve defines the reference pose. For a model, the converter reads the skeleton’s local transforms.

## S2 arms and hands

```sh
bee-assets anim raise raise.cast --idle idle --reference pose.cast --skeleton prop.glb
```

The default solver matches each source wrist position while keeping the target upper arm and forearm lengths. It uses the source elbow bend to orient the arm, then adjusts shoulder position. The digit bases define palm orientation. Finger rotations transfer relative to the idle grip. A clip containing only `tag_torso` passes through for transitions.

Supply the held model as a GLB or CAST model with `--skeleton` to include its animated joints. Without it, the solver copies source tracks whose canonical names do not begin with `j_`. Add any other tracks to `passthrough`. Arms and fingers are solved separately.

Use `--rig rig.json` to change the defaults. This example adapts a single left arm with renamed shoulder and wrist joints.

```json
{
  "mode": "s2",
  "sides": ["le"],
  "source": {"j_shoulder_le": "upper_arm_L"},
  "target": {"j_wrist_le": "hand_L"},
  "attachments": {"le": "prop_anchor"},
  "passthrough": ["tag_camera", "j_slider"]
}
```

Both name maps use canonical names as keys and actual joint names as values. Unlisted names stay unchanged. Arrays and the attachment map replace their defaults.

| Option | Default | Meaning |
| --- | --- | --- |
| `sides` | `["le", "ri"]` | Suffixes in the arm and digit names |
| `torso` | `["j_mainroot", "j_spinelower", "j_spineupper"]` | Ordered target chain before the clavicle. Use `[]` if the clavicle is the root |
| `digits` | `["index", "mid", "pinky", "ring", "thumb"]` | Palm landmarks and fingers to transfer. Use `[]` for no fingers and matching wrist axes |
| `finger_joints` | `3` | Joints per finger, starting at 0 on the source and 1 on the target |
| `attachments` | `{"le": "tag_weapon_left", "ri": "tag_weapon_right"}` | Per-hand tags relative to the wrist. Use `{}` to omit them |
| `passthrough` | `["tag_camera"]` | Additional source tracks to copy when present |

The source needs `tag_weapon` and a shoulder, elbow and wrist chain for each side. The shoulder position must be in the same space as `tag_weapon`. For the left arm the canonical names are `j_shoulder_le`, `j_elbow_le` and `j_wrist_le`. The target also needs `j_clavicle_le`. If present, the solver keeps target twist joints and metacarpals in their reference poses.

Each enabled finger needs its full chain in the source idle and target reference. For example, the left index finger starts at `j_index_le_0` on the source and `j_index_le_1` on the target. Missing motion tracks use idle grip rotations. Choose at least two non-collinear finger bases for palm alignment. A completely straight elbow leaves the bend plane undefined. Use a bent reference pose or local mode for those rigs.

## Local motion for matching hierarchies

```sh
bee-assets anim open open.cast --idle closed --reference target.cast --rig local.json
```

```json
{
  "mode": "local",
  "map": {"hinge": "door_joint", "latch": "handle_joint"},
  "scale": 1.0
}
```

Each map entry names a source joint and a target joint. Omit `map` to use all names shared by the clip, idle and target. The positive `scale` multiplies translation changes from the idle pose. Each rotation uses `target_rest * inverse(source_idle) * source_motion`. Use compatible parent chains and local axes. This mode does not solve contact points or compensate for different parent hierarchies. The GLB skeleton filter only applies to S2 mode.
