"""Generation manifest (final run only), run history and moving superseded files aside."""

from __future__ import annotations

import json

import pytest
from aegis_synth.pipeline import (
    MANIFEST_FORMAT,
    Layout,
    build_generation_manifest,
    build_run_history,
    normalise_steps,
    supersede,
    superseded_files,
)

OLD, NEW = "a" * 64, "b" * 64


def _layout(tmp_path):
    layout = Layout(
        repo_root=tmp_path,
        dataset_dir=tmp_path / "datasets" / "synthetic" / "SYN-T" / "preview",
        work_dir=tmp_path / "build" / "synthetic" / "SYN-T" / "preview",
        blend_path=tmp_path / "blender" / "scenes" / "syn_t_preview.blend",
    )
    for d in (layout.dataset_dir, layout.work_dir, layout.blend_path.parent, layout.frames_dir):
        d.mkdir(parents=True, exist_ok=True)
    return layout


def _legacy_log():
    """The shape of a format-1 run log: Blender steps carry no plan hash and no start record."""
    return [
        {"stage": "plan", "status": "written", "plan_sha256": OLD, "started_utc": "2026-01-01T10:00:00Z"},
        {"stage": "scene", "exit_code": 0, "started_utc": "2026-01-01T10:00:01Z", "seconds": 4.0},
        {"stage": "plan", "status": "written", "plan_sha256": NEW, "started_utc": "2026-01-01T10:05:00Z"},
        {"stage": "scene", "exit_code": 0, "started_utc": "2026-01-01T10:05:01Z", "seconds": 1.0},
        {"stage": "render", "exit_code": 0, "started_utc": "2026-01-01T10:20:00Z", "seconds": 90.0},
    ]


def test_legacy_steps_take_the_plan_of_the_preceding_plan_step():
    steps = normalise_steps(_legacy_log())
    assert [s["plan_sha256"] for s in steps] == [OLD, OLD, NEW, NEW, NEW]
    assert steps[1]["plan_sha256_basis"] == "preceding_plan_step"
    assert steps[0]["plan_sha256_basis"] == "logged"
    assert all(s["status"] in {"written", "completed"} for s in steps)


def test_start_records_collapse_and_a_missing_completion_is_interrupted():
    log = [
        {"stage": "plan", "status": "written", "plan_sha256": NEW, "started_utc": "2026-01-01T10:00:00Z"},
        {"stage": "render", "status": "started", "attempt_id": "r1", "plan_sha256": NEW,
         "started_utc": "2026-01-01T10:01:00Z"},
        {"stage": "render", "status": "started", "attempt_id": "r2", "plan_sha256": NEW,
         "started_utc": "2026-01-01T10:09:00Z"},
        {"stage": "render", "status": "completed", "attempt_id": "r2", "plan_sha256": NEW,
         "started_utc": "2026-01-01T10:09:00Z", "exit_code": 0},
    ]  # fmt: skip
    steps = normalise_steps(log)
    renders = [s for s in steps if s["stage"] == "render"]
    assert [(s["attempt_id"], s["status"]) for s in renders] == [("r1", "interrupted"), ("r2", "completed")]


def test_steps_are_returned_in_time_order():
    log = _legacy_log()
    late = {"stage": "render", "status": "interrupted", "plan_sha256": NEW, "source": "reconstructed",
            "started_utc": "2026-01-01T10:10:00Z"}  # fmt: skip
    steps = normalise_steps([*log, late])
    assert [s["started_utc"] for s in steps] == sorted(s["started_utc"] for s in steps)
    assert steps[-2]["source"] == "reconstructed"


def _write_outputs(layout, png_factory):
    for path, text in (
        (layout.video, "mp4"),
        (layout.ground_truth, "{}"),
        (layout.metadata, "{}"),
        (layout.plan, "{}"),
        (layout.blend_path, "blend"),
    ):
        path.write_text(text, encoding="utf-8")
    for n in (1, 2):
        (layout.frames_dir / f"frame_{n:06d}.png").write_bytes(png_factory(4, 4))
    (layout.frames_dir / "render_manifest.json").write_text("{}", encoding="utf-8")
    report = {"rendered": 2, "skipped_valid": 0, "quarantined": [], "seconds": 3.0}
    (layout.work_dir / "render_report_20260101T102000Z.json").write_text(json.dumps(report), encoding="utf-8")


def _gt():
    return {
        "dataset_id": "SYN-T",
        "mission_id": "AEGIS-SYNV-T",
        "video": {"render_profile": "preview"},
        "provenance": {
            "plan_sha256": NEW,
            "blender_version": "4.5.17 LTS",
            "scenario_file": "t.yaml",
            "scenario_sha256": "c" * 64,
            "seed": 1,
            "scripts_sha256": "d" * 64,
            "script_version": "1.0.0",
            "asset_manifest": {"assets_used": []},
        },
    }


def test_manifest_lists_only_the_final_plan_and_points_to_the_history(tmp_path, png_factory):
    layout = _layout(tmp_path)
    _write_outputs(layout, png_factory)
    steps = normalise_steps(_legacy_log())
    history = build_run_history(layout=layout, gt=_gt(), steps=steps, generated_at="2026-01-02T00:00:00Z")
    layout.run_history.write_text(json.dumps(history), encoding="utf-8")
    m = build_generation_manifest(
        layout=layout, gt=_gt(), steps=steps, ffmpeg_version="ffmpeg t", generated_at="x", history=history
    )
    assert m["format"] == MANIFEST_FORMAT
    assert {s["plan_sha256"] for s in m["final_run"]["steps"]} == {NEW}
    assert [s["stage"] for s in m["final_run"]["steps"]] == ["plan", "scene", "render"]
    (attempt,) = m["final_run"]["render_attempts"]
    assert attempt["report"]["rendered"] == 2  # matched to its report by start time
    assert m["outputs"]["frames"]["count"] == 2
    assert len(m["outputs"]["frames"]["files_sha256"]) == 64
    assert m["inputs"]["scene"]["path"] == "blender/scenes/syn_t_preview.blend"
    assert m["history"]["superseded_runs"] == 1
    assert [r["final"] for r in history["runs"]] == [False, True]
    assert str(tmp_path) not in json.dumps(m) + json.dumps(history)  # repository-relative only


def test_supersede_moves_aside_and_never_replaces(tmp_path):
    src = tmp_path / "generation_manifest.json"
    src.write_text("old", encoding="utf-8")
    dest = tmp_path / "superseded"
    moved = supersede(src, dest, "20260101T000000Z")
    assert not src.exists()
    assert moved.read_text(encoding="utf-8") == "old"
    src.write_text("newer", encoding="utf-8")
    with pytest.raises(FileExistsError):
        supersede(src, dest, "20260101T000000Z")
    assert src.read_text(encoding="utf-8") == "newer"


def test_superseded_files_cover_this_profile_only(tmp_path):
    layout = _layout(tmp_path)
    layout.superseded_dir.mkdir()
    (layout.superseded_dir / "scene_plan_1.json").write_text("{}", encoding="utf-8")
    blend_old = layout.blend_path.parent / "superseded"
    blend_old.mkdir()
    (blend_old / "syn_t_preview_1.blend").write_text("b", encoding="utf-8")
    (blend_old / "syn_t_full_1.blend").write_text("b", encoding="utf-8")
    paths = [e["path"] for e in superseded_files(layout)]
    assert paths == [
        "build/synthetic/SYN-T/preview/superseded/scene_plan_1.json",
        "blender/scenes/superseded/syn_t_preview_1.blend",
    ]
