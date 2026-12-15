"""Generate a synthetic drone-video dataset end to end (run with the project venv's Python).

    python blender/scripts/generate_dataset.py --scenario blender/scenarios/syn_001_normal_patrol.yaml \
        --profile preview --blender "C:/path/to/blender.exe"

Stages (``--stage all`` runs them in order, each one resumable / idempotent):

    plan          scenario + seed -> build/synthetic/<id>/<profile>/scene_plan.json (pure Python)
    scene         Blender builds the scene from the plan and saves blender/scenes/<name>_<profile>.blend
    ground-truth  Blender samples the saved scene -> <dataset>/ground_truth.json
    render        Blender renders <dataset>/frames/frame_NNNNNN.png (skips valid frames)
    encode        every frame validated, then ffmpeg -> <dataset>/source.mp4
    validate      schema + semantic checks on the ground truth, frames, MP4 probe and full decode
    finalize      metadata.json, run_history.json and generation_manifest.json (only after
                  validation passes). The manifest describes the final plan's run only; every
                  logged step, superseded plans and moved-aside files go to run_history.json.
                  ``--rebuild-manifest`` moves an existing manifest/history into
                  build/.../superseded/ and writes fresh ones (never overwrites in place).

Nothing is overwritten: JSON outputs are write-once (identical re-runs are no-ops), the
.blend and the MP4 are created only if absent, and valid frames are never re-rendered.
Nothing here touches a database, a network service or the AEGIS application.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parents[1]
sys.path.insert(0, str(SCRIPTS_DIR))

from aegis_synth import video as videotools  # noqa: E402
from aegis_synth.assets import load_manifest  # noqa: E402
from aegis_synth.outputs import OutputExistsError, canonical_json, write_json_once  # noqa: E402
from aegis_synth.pipeline import (  # noqa: E402
    Layout,
    build_generation_manifest,
    build_metadata,
    build_run_history,
    default_layout,
    disk_check,
    estimate_frames_bytes,
    normalise_steps,
    supersede,
)
from aegis_synth.planner import build_plan  # noqa: E402
from aegis_synth.scenario import Scenario, load_scenario  # noqa: E402
from aegis_synth.validation import (  # noqa: E402
    Report,
    check_probe,
    load_schema,
    validate_frames,
    validate_ground_truth,
)

STAGES = ["plan", "scene", "ground-truth", "render", "encode", "validate", "finalize"]
ASSET_MANIFEST = REPO_ROOT / "blender" / "assets" / "asset_manifest.json"


class StageError(RuntimeError):
    pass


def find_blender(explicit: str | None) -> str:
    candidate = explicit or os.environ.get("AEGIS_BLENDER")
    if candidate and Path(candidate).is_file():
        return candidate
    from shutil import which

    found = which(candidate or "blender")
    if found:
        return found
    raise StageError(
        "Blender was not found (pass --blender or set AEGIS_BLENDER). Without Blender the scene, "
        "ground truth, frames and MP4 cannot be generated; only the plan stage can run."
    )


def log_step(layout: Layout, entry: dict[str, Any]) -> None:
    layout.work_dir.mkdir(parents=True, exist_ok=True)
    with open(layout.work_dir / "run_log.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")


def read_steps(layout: Layout) -> list[dict[str, Any]]:
    path = layout.work_dir / "run_log.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def now_utc() -> str:
    return dt.datetime.now(dt.UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def run_blender(
    blender: str,
    layout: Layout,
    stage: str,
    extra: list[str],
    open_blend: bool,
    plan_sha: str,
    report: Path | None = None,
) -> None:
    cmd = [blender, "-b", "--factory-startup"]
    if open_blend:
        cmd.append(str(layout.blend_path))
    cmd += [
        "--python-exit-code",
        "1",
        "-P",
        str(SCRIPTS_DIR / "blender_entry.py"),
        "--",
        "--stage",
        stage,
        "--plan",
        str(layout.plan),
        *extra,
    ]
    shown = [
        "blender",
        "-b",
        "--factory-startup",
        *([layout.rel(layout.blend_path)] if open_blend else []),
        "--python-exit-code",
        "1",
        "-P",
        "blender/scripts/blender_entry.py",
        "--",
        "--stage",
        stage,
    ]
    started = now_utc()
    attempt = f"{stage}-{started.replace('-', '').replace(':', '')}"
    base = {"stage": stage, "attempt_id": attempt, "plan_sha256": plan_sha, "command": " ".join(shown)}
    if report is not None:
        base["report"] = layout.rel(report)
    # A start record first, so a run that is killed part-way still leaves a trace.
    log_step(layout, {**base, "status": "started", "started_utc": started})
    t0 = time.monotonic()
    print(f"[aegis] running Blender stage {stage!r}", flush=True)
    result = subprocess.run(cmd)
    entry = {
        **base,
        "status": "completed" if result.returncode == 0 else "failed",
        "started_utc": started,
        "seconds": round(time.monotonic() - t0, 1),
        "exit_code": result.returncode,
    }
    log_step(layout, entry)
    if result.returncode != 0:
        raise StageError(f"Blender stage {stage!r} failed with exit code {result.returncode}")


def stage_plan(sc: Scenario, profile: str, layout: Layout) -> dict[str, Any]:
    load_manifest(ASSET_MANIFEST)  # enforce the asset licence policy before anything is built
    plan = build_plan(sc, profile)
    status = write_json_once(layout.plan, plan)
    print(f"[aegis] plan {status}: {layout.rel(layout.plan)} (sha256 {plan['plan_sha256'][:16]}...)")
    log_step(
        layout,
        {"stage": "plan", "status": status, "plan_sha256": plan["plan_sha256"], "started_utc": now_utc()},
    )
    return plan


def stage_scene(blender: str, layout: Layout, plan: dict[str, Any]) -> None:
    if layout.blend_path.exists():
        print(
            f"[aegis] scene exists, reusing {layout.rel(layout.blend_path)} (its plan hash is checked next)"
        )
        return
    run_blender(
        blender,
        layout,
        "scene",
        ["--blend-out", str(layout.blend_path)],
        open_blend=False,
        plan_sha=plan["plan_sha256"],
    )


def stage_ground_truth(blender: str, layout: Layout, plan: dict[str, Any]) -> None:
    run_blender(
        blender,
        layout,
        "ground-truth",
        ["--gt-out", str(layout.ground_truth), "--asset-manifest", str(ASSET_MANIFEST)],
        open_blend=True,
        plan_sha=plan["plan_sha256"],
    )


def stage_render(
    blender: str, layout: Layout, plan: dict[str, Any], limit: int | None, ignore_disk: bool
) -> None:
    prof = plan["profile"]
    needed = estimate_frames_bytes(prof["width"], prof["height"], plan["frame_count"])
    ok, free = disk_check(layout.frames_dir, needed)
    print(f"[aegis] disk: {free / 1e9:.1f} GB free, frames need about {needed / 1e9:.1f} GB (+1 GB margin)")
    if not ok and not ignore_disk:
        raise StageError(
            "not enough free disk space for the frame sequence; free space or pass --ignore-disk-check"
        )
    report = layout.work_dir / f"render_report_{dt.datetime.now(dt.UTC).strftime('%Y%m%dT%H%M%SZ')}.json"
    extra = ["--frames-dir", str(layout.frames_dir), "--report", str(report)]
    if limit is not None:
        extra += ["--limit", str(limit)]
    run_blender(
        blender, layout, "render", extra, open_blend=True, plan_sha=plan["plan_sha256"], report=report
    )


def frames_report(layout: Layout, plan: dict[str, Any]) -> Report:
    return validate_frames(
        layout.frames_dir,
        first=plan["frame_start"],
        last=plan["frame_end"],
        width=plan["profile"]["width"],
        height=plan["profile"]["height"],
    )


def stage_encode(layout: Layout, plan: dict[str, Any]) -> None:
    if layout.video.exists():
        print(f"[aegis] {layout.rel(layout.video)} exists; not re-encoding (validate checks it)")
        return
    rep = frames_report(layout, plan)
    if not rep.ok:
        raise StageError(f"frames are incomplete or invalid; not encoding: {rep.failures}")
    ffmpeg = videotools.find_tool("ffmpeg")
    prof = plan["profile"]
    started, t0 = now_utc(), time.monotonic()
    cmd = videotools.encode(
        ffmpeg,
        layout.frames_dir,
        layout.video,
        fps=prof["fps"],
        first_frame=plan["frame_start"],
        frame_count=plan["frame_count"],
        crf=prof["x264_crf"],
        preset=prof["x264_preset"],
    )
    shown = " ".join(["ffmpeg", *cmd[1:]]).replace(str(layout.dataset_dir), layout.rel(layout.dataset_dir))
    log_step(
        layout,
        {
            "stage": "encode",
            "status": "completed",
            "plan_sha256": plan["plan_sha256"],
            "command": shown,
            "started_utc": started,
            "seconds": round(time.monotonic() - t0, 1),
            "exit_code": 0,
        },
    )
    print(f"[aegis] encoded {layout.rel(layout.video)}")


def validate_all(
    layout: Layout, plan: dict[str, Any]
) -> tuple[Report, dict[str, Any] | None, dict[str, Any] | None]:
    rep = Report()
    gt = None
    if rep.add("ground_truth_exists", layout.ground_truth.exists(), layout.rel(layout.ground_truth)):
        gt = json.loads(layout.ground_truth.read_text(encoding="utf-8"))
        prof = plan["profile"]
        rep.extend(
            validate_ground_truth(
                gt,
                schema=load_schema(),
                expected={
                    "frame_count": plan["frame_count"],
                    "fps": prof["fps"],
                    "width_px": prof["width"],
                    "height_px": prof["height"],
                    "duration_s": float(plan["duration_s"]),
                },
            )
        )
        rep.add("ground_truth_plan_hash", gt["provenance"]["plan_sha256"] == plan["plan_sha256"])
    rep.extend(frames_report(layout, plan))
    probe = None
    if rep.add("video_exists", layout.video.exists(), layout.rel(layout.video)):
        ffmpeg, ffprobe = videotools.find_tool("ffmpeg"), videotools.find_tool("ffprobe")
        probe = videotools.probe(ffprobe, layout.video)
        prof = plan["profile"]
        rep.extend(
            check_probe(
                probe,
                width=prof["width"],
                height=prof["height"],
                fps=prof["fps"],
                frame_count=plan["frame_count"],
            )
        )
        errors = videotools.full_decode_errors(ffmpeg, layout.video)
        rep.add("video_decodes_cleanly", not errors, errors[:300])
    return rep, gt, probe


def stage_validate(layout: Layout, plan: dict[str, Any]) -> Report:
    started = now_utc()
    rep, _, _ = validate_all(layout, plan)
    out = layout.work_dir / "validation_report.json"
    out.write_text(canonical_json(rep.as_dict()), encoding="utf-8")
    summary = rep.as_dict()
    log_step(
        layout,
        {
            "stage": "validate",
            "status": "passed" if rep.ok else "failed",
            "plan_sha256": plan["plan_sha256"],
            "started_utc": started,
            "checks_passed": summary["passed"],
            "checks_failed": summary["failed"],
        },
    )
    for c in rep.checks:
        if not c["ok"]:
            print(f"  FAIL {c['check']}: {c['detail']}")
    print(
        f"[aegis] validation: {'PASS' if rep.ok else 'FAIL'} ({rep.as_dict()['passed']} passed, "
        f"{len(rep.failures)} failed); report {layout.rel(out)}"
    )
    return rep


def stage_finalize(layout: Layout, plan: dict[str, Any], rebuild_manifest: bool = False) -> None:
    rep, gt, probe = validate_all(layout, plan)
    if not rep.ok or gt is None or probe is None:
        raise StageError("validation has not passed; metadata and generation manifest were not written")
    stream = next(s for s in probe["streams"] if s.get("codec_type") == "video")
    metadata = build_metadata(
        layout=layout,
        gt=gt,
        probe_stream=stream,
        probe_format=probe.get("format", {}),
        validation=rep.as_dict(),
    )
    print(f"[aegis] metadata {write_json_once(layout.metadata, metadata)}: {layout.rel(layout.metadata)}")
    if layout.generation_manifest.exists() and not rebuild_manifest:
        print(
            f"[aegis] {layout.rel(layout.generation_manifest)} exists; left untouched "
            "(--rebuild-manifest moves it aside and writes a fresh one)"
        )
        return
    generated_at = now_utc()
    if rebuild_manifest:
        stamp = generated_at.replace("-", "").replace(":", "")
        for old in (layout.generation_manifest, layout.run_history):
            if old.exists():
                moved = supersede(old, layout.superseded_dir, stamp)
                print(f"[aegis] moved {layout.rel(old)} -> {layout.rel(moved)}")
    steps = normalise_steps(read_steps(layout))
    history = build_run_history(layout=layout, gt=gt, steps=steps, generated_at=generated_at)
    status = write_json_once(layout.run_history, history)
    print(f"[aegis] run history {status}: {layout.rel(layout.run_history)}")
    manifest = build_generation_manifest(
        layout=layout,
        gt=gt,
        steps=steps,
        ffmpeg_version=videotools.tool_version(videotools.find_tool("ffmpeg")),
        generated_at=generated_at,
        history=history,
    )
    print(f"[aegis] generation manifest {write_json_once(layout.generation_manifest, manifest)}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--scenario", type=Path, required=True)
    p.add_argument("--profile", default="preview", help="render profile from the scenario (full | preview)")
    p.add_argument("--stage", default="all", choices=["all", *STAGES])
    p.add_argument("--blender", help="path to blender(.exe); or set AEGIS_BLENDER")
    p.add_argument("--limit", type=int, help="render at most N new frames in this run (testing / batching)")
    p.add_argument("--ignore-disk-check", action="store_true")
    p.add_argument(
        "--rebuild-manifest",
        action="store_true",
        help="finalize: move an existing generation_manifest.json / run_history.json aside and rewrite",
    )
    args = p.parse_args(argv)
    if args.rebuild_manifest and args.stage not in {"finalize", "all"}:
        p.error("--rebuild-manifest applies to the finalize stage")

    sc = load_scenario(args.scenario)
    layout = default_layout(REPO_ROOT, sc.dataset_id, args.scenario.stem, args.profile)
    stages = STAGES if args.stage == "all" else [args.stage]
    try:
        plan = stage_plan(sc, args.profile, layout)
        needs_blender = {"scene", "ground-truth", "render"} & set(stages)
        blender = find_blender(args.blender) if needs_blender else ""
        if "scene" in stages:
            stage_scene(blender, layout, plan)
        if "ground-truth" in stages:
            stage_ground_truth(blender, layout, plan)
        if "render" in stages:
            stage_render(blender, layout, plan, args.limit, args.ignore_disk_check)
            if args.limit is not None and args.stage == "all" and not frames_report(layout, plan).ok:
                print("[aegis] partial render (--limit); stopping before encode. Re-run to continue.")
                return 0
        if "encode" in stages:
            stage_encode(layout, plan)
        if "validate" in stages and not stage_validate(layout, plan).ok:
            return 1
        if "finalize" in stages:
            stage_finalize(layout, plan, args.rebuild_manifest)
    except (StageError, OutputExistsError, FileExistsError) as exc:
        print(f"[aegis] STOPPED: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
