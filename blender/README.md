# Synthetic drone-video generator (Blender)

This tool produces synthetic drone patrol videos with exact ground truth, for testing AEGIS video analysis offline. It is a standalone tool: it does not import the `aegis` package, touch any database, call any model or network service, or change the AEGIS application.

The first scenario is **SYN-001, NORMAL_WAREHOUSE_PATROL**: 30 s of normal daytime activity. It is a false-positive test, so a correct analysis reports **0 incidents**.

## How it works

```
scenario YAML ──► plan (pure Python, seeded) ──► Blender: build scene ──► .blend
                                                   │
                         ground_truth.json ◄── sample the evaluated scene
                         frames/*.png      ◄── render, resumable
                         source.mp4        ◄── ffmpeg, only after every frame validates
                         validation        ──► metadata.json + run_history.json + generation_manifest.json
```

1. **Plan.** `aegis_synth.planner` turns the scenario and seed into every camera and actor pose, per frame. The same inputs always give a byte-identical `scene_plan.json`; its hash, `plan_sha256`, is carried through every later output.
2. **Scene.** Blender builds the site from procedural geometry and keyframes every planned pose verbatim.
3. **Ground truth.** The values are read back from Blender's evaluated scene, not copied from the plan:
   - world matrices;
   - every mesh vertex projected through the scene camera;
   - visibility estimated by ray casts.

   The projection is cross-checked against Blender's `world_to_camera_view` on every frame; any disagreement aborts the export. A second sampling pass over a subset of frames must reproduce the first exactly.
4. **Render.** PNG frames are rendered one at a time to a temporary file, validated, then renamed into place. Valid frames are never re-rendered or overwritten. `frames/render_manifest.json` stops frames from a different plan being mixed in.
5. **Encode and validate.** The PNGs are encoded with H.264 (libx264, yuv420p, CFR, no audio), then the output is checked: ffprobe (codec, size, rate, decoded frame count, duration) plus a full decode, the JSON Schema, and semantic checks.

## Layout

| Path | What |
|---|---|
| `scenarios/syn_001_normal_patrol.yaml` | The scenario: site, zones, areas, actors, camera keys, profiles, seed |
| `scripts/aegis_synth/` | Pure-Python core (no `bpy`), unit-tested in `tests/unit/synthetic_video/` |
| `scripts/build_warehouse.py` | Site, lighting, render and colour settings |
| `scripts/create_assets.py` | Procedural materials, mesh builder, actor models |
| `scripts/animate_entities.py`, `animate_drone.py` | Keyframe actors and the drone camera from the plan |
| `scripts/export_ground_truth.py` | Sample the evaluated scene and build `ground_truth.json` |
| `scripts/render_video.py` | Resumable PNG rendering |
| `scripts/blender_entry.py` | Entry point inside Blender (`--stage scene`, `ground-truth` or `render`) |
| `scripts/generate_dataset.py` | Orchestrator, run with the venv Python |
| `scripts/validate_output.py` | Standalone, read-only validator |
| `schemas/syn_ground_truth.schema.json` | JSON Schema (draft 2020-12) for the ground truth |
| `assets/ASSET_MANIFEST.md`, `assets/asset_manifest.json` | Asset licence records (currently none: fully procedural) |
| `scenes/` | Generated `.blend` files (gitignored) |

Outputs go to `datasets/synthetic/<dataset_id>/` for the `full` profile and `datasets/synthetic/<dataset_id>/preview/` for `preview`:

- `source.mp4`
- `ground_truth.json`
- `metadata.json`
- `generation_manifest.json`: the final generation only, consisting of:
  - the scenario, the plan, the `.blend` and the script hashes;
  - the steps run under the final plan, including every render attempt and its report;
  - the hashes of every output, with one combined hash over all frames.
- `run_history.json`: every logged step for every plan, superseded runs included, plus the files that were moved aside.
- `frames/`

Frames and MP4s are gitignored. Intermediate files go to `build/synthetic/<dataset_id>/<profile>/`: the plan, the run log (`run_log.jsonl`), render reports, the validation report, and `superseded/` for anything moved aside.

Every Blender stage logs a `started` record before it runs and a completion record after. A run that is killed part-way still shows up, as `interrupted`. Entries logged before this rule existed take the plan hash of the plan step before them. An entry marked `"source": "reconstructed"` was added after the fact; it names the evidence it rests on.

## Conventions

- **Coordinates.** Local site metres: x east, y north, z up. The origin is the site datum at ground level. These are **not geographic and not GPS**: `coordinate_system.geographic` is `false`, and both the scenario loader and the schema enforce it.
- **Heading.** Degrees counter-clockwise from +x (east), in [0, 360).
- **Frames and time.** Frames are numbered from 1, and `t_s = (frame - 1) / fps`. The full profile has 900 frames at 30 fps (30.0 s); preview has 450 frames at 15 fps.
- **Bounding boxes.** Format is `[x_min, y_min, x_max, y_max]`, normalised to the full image.
  - (0, 0) is the **top-left** corner; x grows to the right, y grows downward.
  - The box is the axis-aligned extent of every projected mesh vertex in front of the near plane, clipped to [0, 1]. `bbox_truncated` is set when clipping changed it.
  - `bbox` is `null` when the object is out of frame.
  - Boxes do not shrink for occlusion; see `visible_fraction`.
- **visible_fraction.** An occlusion estimate: of the vertices that fall inside the image, the share whose line of sight is not blocked by *another* object. It uses up to 24 vertices, taken at a fixed stride. Ground surfaces and the chain-link fence panels are ignored as occluders. See [Visibility estimate: limits](#visibility-estimate-limits) before using it as a training or evaluation label.
- **Events.** Derived only from the tracks:
  - zone presence;
  - walking or stationary, moving or stationary;
  - site entry and exit;
  - parked in a space;
  - stationary at a loading bay.

  Each event has frame and time bounds and `basis: derived_from_tracks`.
- **Security checks.** Recomputed independently by the validator. For SYN-001, nobody enters ZONE-D, so `measured_security_violations` must equal `expected_outcome.security_violations`, which is 0.
- **No invented outputs.** There are no detections, confidence scores or model outputs anywhere in the ground truth.

## Visibility estimate: limits

`visible_fraction` answers one question: is this object hidden behind something else? It does **not** measure:

- **Self-occlusion.** A vertex hidden only by the object's own body counts as visible. The value is not the share of the object's surface that the camera sees; for SYN-001 that share is typically 0.3–0.4.
- **Truncation.** Vertices outside the image are not sampled at all, so an object half out of frame can still read 1.0. Use `bbox_truncated` for that.
- **Pixel coverage.** A distant worker can read 1.0 while covering only a few pixels. Use the `bbox` size for that.

### Measured accuracy

Audit of the SYN-001 preview (2026-12-15) in Blender 4.5.17:

- **Scope.** 1,484 in-frame object-frames.
- **References.** Each shipped value was compared with two references computed in the same scene:
  - every in-image vertex, using the same rule;
  - 400 points spread evenly over each object's surface, using the same rule.
- **Reproducibility.** The shipped values were recomputed exactly.

| Error source | Mean absolute error | 95th percentile | Worst |
|---|---|---|---|
| Using 24 vertices rather than all | 0.003 | 0.013 | 0.11 |
| Vertex-weighted rather than area-weighted | 0.004 | 0.003 | 0.22 |

- **Where the errors are.** Almost all frames are unoccluded and exact. The error sits in the frames that matter most, the partly hidden ones. Worker W-01, frames 58–69: the shipped value is 0.75–0.83, against an area-weighted 0.59–0.70. Vertex density on the model's detailed parts overstates visibility.
- **Few vertices in view.** With n vertices in the image, the value moves in steps of 1/n. Van V-01 at frame 328 has only 2 vertices in view (a sliver at the image edge), so it reads 0.5. That figure carries almost no information. Fewer than 24 vertices were in view in 8 of the 1,484 object-frames.
- **How rare occlusion is here.** In SYN-001, only 67 object-frames are below 1.0, and the lowest well-sampled value is 0.75. The dataset says little about heavy occlusion.

**Practical guidance:**
- Treat `visible_fraction` as a coarse occlusion flag: 1.0 means not occluded by another object; below about 0.9 means partly occluded.
- Treat it as unreliable when the box is tiny or truncated.
- Do not use it as a regression target.

## Reproduce (PowerShell, from the repository root)

```powershell
# 0. Blender 4.2 LTS or newer (developed against the 4.5 LTS API) and ffmpeg with libx264.
#    Point the pipeline at Blender:
$env:AEGIS_BLENDER = "C:\path\to\blender-4.5.x-windows-x64\blender.exe"

# 1. Unit tests for the pure-Python core (no Blender needed)
venv\Scripts\python.exe -m pytest tests\unit\synthetic_video -q

# 2. Preview first (960x540, 15 fps, 450 frames)
venv\Scripts\python.exe blender\scripts\generate_dataset.py `
    --scenario blender\scenarios\syn_001_normal_patrol.yaml --profile preview

# 3. Full render (1920x1080, 30 fps, 900 frames). Resumable: re-run the same command after
#    an interruption. --limit N renders at most N new frames per run.
venv\Scripts\python.exe blender\scripts\generate_dataset.py `
    --scenario blender\scenarios\syn_001_normal_patrol.yaml --profile full

# 4. Re-validate at any time (read-only)
venv\Scripts\python.exe blender\scripts\validate_output.py datasets\synthetic\SYN-001 `
    --expect-frames 900 --expect-fps 30 --expect-size 1920x1080
```

Single stages: `--stage plan | scene | ground-truth | render | encode | validate | finalize`.

**Re-runs never overwrite anything.** Identical outputs are reported as `unchanged`. If an output would differ, the run stops (exit code 2) and leaves the existing file untouched. To regenerate, move the old output aside first.

`--stage finalize --rebuild-manifest` handles this for the manifest. It moves the existing `generation_manifest.json` and `run_history.json` into `build/.../superseded/` with a timestamp, then writes fresh ones. It touches nothing else.

## Adding a scenario

Copy the YAML file and give it a new `dataset_id` and `mission_id`. Do not reuse `AEGIS-SYN-001..012`: those IDs belong to the text-only synthetic fleet already seeded in production. Then adjust the actors, camera keys and zones. The unit tests in `tests/unit/synthetic_video/test_scenario_plan.py` show how to assert a scenario's intent: who is in frame in each shot, who stays in which zone, and where vehicles end up.
