"""Entry point run inside Blender: ``blender -b [scene.blend] -P blender_entry.py -- --stage ...``.

Stages:

``scene``         build the site, actors and drone camera from a plan; save the .blend.
``ground-truth``  open the saved .blend, sample it and write ground_truth.json (write-once).
``render``        open the saved .blend and render the PNG sequence (resumable).

Normally driven by ``generate_dataset.py``, which runs these in order with the venv's
Python orchestrating. Every stage verifies that the plan file is intact and, after the
first, that the .blend was built from that same plan.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parents[1]
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import bpy  # noqa: E402
from aegis_synth.assets import load_manifest  # noqa: E402
from aegis_synth.outputs import canonical_json, tree_sha256, write_json_once  # noqa: E402
from aegis_synth.planner import plan_sha256  # noqa: E402


def _args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    p = argparse.ArgumentParser(prog="blender_entry.py")
    p.add_argument("--stage", required=True, choices=["scene", "ground-truth", "render"])
    p.add_argument("--plan", required=True, type=Path)
    p.add_argument("--blend-out", type=Path)
    p.add_argument("--gt-out", type=Path)
    p.add_argument(
        "--asset-manifest", type=Path, default=REPO_ROOT / "blender" / "assets" / "asset_manifest.json"
    )
    p.add_argument("--frames-dir", type=Path)
    p.add_argument("--report", type=Path)
    p.add_argument("--limit", type=int, default=None, help="render at most N new frames, then stop")
    return p.parse_args(argv)


def _load_plan(path: Path) -> dict:
    plan = json.loads(path.read_text(encoding="utf-8"))
    if plan_sha256(plan) != plan.get("plan_sha256"):
        raise SystemExit(f"{path}: plan content does not match its plan_sha256; regenerate the plan")
    return plan


def _check_blend_matches(plan: dict) -> None:
    stored = bpy.context.scene.get("aegis_plan_sha256")
    if stored != plan["plan_sha256"]:
        raise SystemExit(
            f"the open .blend was built from plan {stored!r}, not {plan['plan_sha256']!r}; "
            "rebuild the scene into a new file"
        )


def _actors_and_camera() -> tuple[dict, bpy.types.Object]:
    actors = {o["aegis_object_id"]: o for o in bpy.context.scene.objects if "aegis_object_id" in o}
    cam = bpy.context.scene.camera
    if cam is None:
        raise SystemExit("the scene has no camera")
    return dict(sorted(actors.items())), cam


def stage_scene(args: argparse.Namespace, plan: dict) -> None:
    import animate_drone
    import animate_entities
    import build_warehouse
    from create_assets import Materials

    if args.blend_out is None:
        raise SystemExit("--blend-out is required for the scene stage")
    if args.blend_out.exists():
        raise SystemExit(f"{args.blend_out} already exists; it was not overwritten")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    render = build_warehouse.configure_scene(plan)
    build_warehouse.build_world_and_light()
    materials = Materials()
    build_warehouse.build_site(plan, materials)
    actors = animate_entities.create_and_animate_actors(plan, materials)
    animate_drone.create_drone_camera(plan)
    scene = bpy.context.scene
    scene["aegis_plan_sha256"] = plan["plan_sha256"]
    scene["aegis_dataset_id"] = plan["dataset_id"]
    scene["aegis_profile"] = plan["profile"]["name"]
    scene.frame_set(int(plan["frame_start"]))
    args.blend_out.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(args.blend_out), compress=True)
    print(f"[aegis] scene saved: {args.blend_out} ({len(actors)} actors, render {render})", flush=True)


def stage_ground_truth(args: argparse.Namespace, plan: dict) -> None:
    import build_warehouse
    import export_ground_truth

    if args.gt_out is None:
        raise SystemExit("--gt-out is required for the ground-truth stage")
    _check_blend_matches(plan)
    actors, cam = _actors_and_camera()
    expected = sorted(a["object_id"] for a in plan["actors"])
    if sorted(actors) != expected:
        raise SystemExit(f"scene actors {sorted(actors)} do not match the plan {expected}")
    records, manifest_sha = load_manifest(args.asset_manifest)
    provenance = {
        "blender_version": bpy.app.version_string,
        "blender_build_hash": bpy.app.build_hash.decode("ascii", "replace"),
        "scripts_sha256": tree_sha256(SCRIPTS_DIR, REPO_ROOT / "blender" / "schemas"),
        "asset_manifest": {
            "file": "blender/assets/asset_manifest.json",
            "sha256": manifest_sha,
            "asset_ids": [r.asset_id for r in records],
            "assets_used": [],
            "note": "The scene is fully procedural; no external asset is used in this build.",
        },
    }
    doc = export_ground_truth.export(plan, actors, cam, build_warehouse.read_render_settings(), provenance)
    status = write_json_once(args.gt_out, doc)
    print(f"[aegis] ground truth {status}: {args.gt_out}", flush=True)


def stage_render(args: argparse.Namespace, plan: dict) -> None:
    import build_warehouse
    import render_video

    if args.frames_dir is None:
        raise SystemExit("--frames-dir is required for the render stage")
    _check_blend_matches(plan)
    stats = render_video.render_frames(
        plan, args.frames_dir, build_warehouse.read_render_settings(), limit=args.limit
    )
    print(f"[aegis] render finished: {stats}", flush=True)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(
            canonical_json({"stage": "render", **stats, "blender_version": bpy.app.version_string}),
            encoding="utf-8",
        )


def main() -> None:
    args = _args()
    plan = _load_plan(args.plan)
    {"scene": stage_scene, "ground-truth": stage_ground_truth, "render": stage_render}[args.stage](args, plan)


if __name__ == "__main__":
    main()
