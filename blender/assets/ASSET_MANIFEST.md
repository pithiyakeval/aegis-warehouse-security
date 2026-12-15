# Asset manifest: synthetic drone-video scenes

**Current status: no external assets are used.** Every mesh and material in SYN-001 is generated procedurally by `blender/scripts/build_warehouse.py` and `blender/scripts/create_assets.py`. The meshes are built from Blender primitives through `bmesh`. The materials are node-based (Principled BSDF, Noise, Wave and Bump). No texture, HDRI or model file is downloaded or loaded.

The machine-readable record is [`asset_manifest.json`](asset_manifest.json). Its SHA-256 is written into every ground-truth file under `provenance.asset_manifest`.

## Policy

An external asset may be added only if all of the following hold:

1. **Provider.** It comes from Poly Haven (polyhaven.com), ambientCG (ambientcg.com), Kenney (kenney.nl) or Quaternius (quaternius.com), downloaded manually from the provider's website. The pipeline never calls an asset API.
2. **Licence.** The licence is **CC0-1.0**. Paid, "editorial", non-commercial or attribution-required licences are refused by `aegis_synth.assets.check_record`.
3. **Record.** It is listed in `asset_manifest.json` with every field below. The SHA-256 of the file on disk must match, or the build stops instead of using the file.
4. **Optional.** The scene still builds without it. A missing optional file falls back to the procedural material.

| Field | Meaning |
|---|---|
| `asset_id` | Stable id used by the build scripts |
| `name` | Provider's asset name |
| `provider` | One of the four providers above |
| `source_url` | https page the file was downloaded from |
| `license`, `license_url` | `CC0-1.0`, and the licence text URL |
| `download_date` | `YYYY-MM-DD` |
| `attribution` | Credit line. Not required by CC0, but recorded anyway |
| `modifications` | What was changed (resized, recoloured, cropped, none) |
| `local_path` | Repository-relative path of the file |
| `sha256` | Hash of the file as used |
| `used_for` | Which scene element uses it |

## Assets

| asset_id | provider | source | licence | downloaded | attribution | modifications | used for |
|---|---|---|---|---|---|---|---|
| none | | | | | | | |
