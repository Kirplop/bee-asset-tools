# Sprite effects

An effect file maps each FX name to a list of 1 to 255 one-shot sprites.
Each sprite references a material by name. Supply the material separately.

```json
{
  "vfx/glow": [
    {
      "material": "xv/halo",
      "color": [0.5, 1, 0.25],
      "size": [4, 8, 10],
      "opacity": [0, 1, 0],
      "lifetime": 250
    }
  ]
}
```

`size` and `opacity` use the same number of evenly spaced samples. The
example reaches full opacity at 125 ms and fades out at 250 ms.

| Field | Values | Default |
| --- | --- | --- |
| `material` | Material name | Required |
| `color` | Red, green and blue from 0 to 1 | Required |
| `size` | 2 to 256 radii from 0 to 65536 | Required |
| `opacity` | One value from 0 to 1 per radius | Required |
| `lifetime` | 1 to 120000 ms, whole numbers | Required |
| `delay` | 0 to 120000 ms before spawning, whole numbers | `0` |
| `intensity` | Emissive color multiplier from 0 to 1024 | `1` |
| `position` | X, Y and Z offsets from -65536 to 65536 | `[0, 0, 0]` |
| `flat` | `true` for an oriented sprite, `false` for a camera-facing sprite | `false` |
