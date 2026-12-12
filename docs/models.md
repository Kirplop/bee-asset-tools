# GLB models

Use `inspect` to find the source material and joint names in the default scene. Each conversion produces a single model named `<name>_lod0` in a CAST file.

```sh
bee-assets inspect prop.glb
bee-assets model prop.glb prop.cast --name prop --materials materials.json --scale 1.0
bee-assets inspect prop.cast
```

A material map is a JSON object. Its keys are case-sensitive source names and its values are material names for ZoneTool.

```json
{
  "Canvas": "mo/canvas_green",
  "Trim": "mo/brushed_metal"
}
```

Names omitted from the map pass through unchanged. Missing names use `material_<index>`. Primitives without a material use `$default`. Supply the corresponding materials, images and zone entries separately.

Use relative asset names with forward slashes. Map source labels containing spaces or other unsupported characters to valid material references. Absolute paths, parent directories and reserved device names are rejected.

## Geometry and joints

- Export an embedded glTF 2.0 binary with triangle lists. Indexed and unindexed primitives both work. Apply modifiers and triangulate before export. Sparse accessors, compressed geometry and morph targets need to be expanded or baked first.
- The converter rotates Y-up coordinates into Z-up and applies the same positive scale to vertices and joint positions. Choose `--scale` based on the units of your export. The default preserves distances.
- Rigid scenes receive a `tag_origin` joint. Rigid instances use their node transforms, including mirrored transforms. In a mixed scene, rigid parts attach to the nearest parent joint or the skin root.
- Use one skin in its bind pose with a single root, at most 256 uniquely named joints and up to four influences per vertex. Apply scale and shear to the rig before export. If inverse bind matrices are absent, geometry uses the mesh node's transform.
- Repeat `--hide joint_name` to omit geometry. A triangle is removed when any of its vertices has the named joint as its strongest influence. The joint remains in the skeleton for animation.
- The converter reads positions, normals, the first UV and vertex color sets, and skin weights. It regenerates tangents and computes missing normals. Missing UVs default to zero and missing colors to white. Large meshes are split to fit 16-bit surface indices.

Compare the bone list and material references after conversion. Hiding geometry or splitting large surfaces can change the output mesh count.

## Input limits

Each GLB can contain up to 256 MiB of data, including up to 8 MiB of JSON and 16,384 nodes. The active scene can use up to 2,048 primitive instances, 1,048,576 vertices and 1,048,576 triangles. Each instance counts separately, even when several instances share the same source buffers. Split larger scenes into separate exports.
