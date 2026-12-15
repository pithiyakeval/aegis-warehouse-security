"""Pipeline layout and the metadata documents written after a successful generation.

Kept free of subprocess calls so the path layout, disk estimate and metadata shapes can be
unit-tested. Paths recorded in metadata are repository-relative; no user name, host name or
absolute path is written into any output.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .outputs import sha256_file, tree_sha256

PNG_BYTES_PER_PIXEL_ESTIMATE = 1.6  # 8-bit RGB PNG of a textured render, measured upper bound
DISK_MARGIN_BYTES = 1_000_000_000
MANIFEST_FORMAT = "aegis-synth-generation-manifest/2"
HISTORY_FORMAT = "aegis-synth-run-history/1"


@dataclass(frozen=True)
class Layout:
    repo_root: Path
    dataset_dir: Path
    work_dir: Path
    blend_path: Path

    @property
    def frames_dir(self) -> Path:
        return self.dataset_dir / "frames"

    @property
    def video(self) -> Path:
        return self.dataset_dir / "source.mp4"

    @property
    def ground_truth(self) -> Path:
        return self.dataset_dir / "ground_truth.json"

    @property
    def metadata(self) -> Path:
        return self.dataset_dir / "metadata.json"

    @property
    def generation_manifest(self) -> Path:
        return self.dataset_dir / "generation_manifest.json"

    @property
    def run_history(self) -> Path:
        return self.dataset_dir / "run_history.json"

    @property
    def plan(self) -> Path:
        return self.work_dir / "scene_plan.json"

    @property
    def superseded_dir(self) -> Path:
        return self.work_dir / "superseded"

    def rel(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.repo_root.resolve()).as_posix()
        except ValueError:
            return path.name


def default_layout(repo_root: Path, dataset_id: str, scenario_stem: str, profile: str) -> Layout:
    base = repo_root / "datasets" / "synthetic" / dataset_id
    return Layout(
        repo_root=repo_root,
        dataset_dir=base if profile == "full" else base / profile,
        work_dir=repo_root / "build" / "synthetic" / dataset_id / profile,
        blend_path=repo_root / "blender" / "scenes" / f"{scenario_stem}_{profile}.blend",
    )


def estimate_frames_bytes(width: int, height: int, frame_count: int) -> int:
    return int(width * height * PNG_BYTES_PER_PIXEL_ESTIMATE * frame_count)


def disk_check(directory: Path, needed: int) -> tuple[bool, int]:
    probe = directory
    while not probe.exists():
        probe = probe.parent
    free = shutil.disk_usage(probe).free
    return free >= needed + DISK_MARGIN_BYTES, free


def file_entry(layout: Layout, path: Path) -> dict[str, Any]:
    return {"path": layout.rel(path), "bytes": path.stat().st_size, "sha256": sha256_file(path)}


def build_metadata(
    *,
    layout: Layout,
    gt: Mapping[str, Any],
    probe_stream: Mapping[str, Any],
    probe_format: Mapping[str, Any],
    validation: Mapping[str, Any],
) -> dict[str, Any]:
    video = gt["video"]
    return {
        "dataset_id": gt["dataset_id"],
        "mission_id": gt["mission_id"],
        "scenario_id": gt["scenario"]["id"],
        "title": gt["scenario"]["title"],
        "source_type": "SYNTHETIC",
        "render_profile": video["render_profile"],
        "video": {
            **file_entry(layout, layout.video),
            "container": "mp4",
            "codec": probe_stream.get("codec_name"),
            "pixel_format": probe_stream.get("pix_fmt"),
            "width_px": probe_stream.get("width"),
            "height_px": probe_stream.get("height"),
            "fps": video["fps"],
            "frame_count_decoded": int(probe_stream.get("nb_read_frames", -1)),
            "duration_s": float(probe_format.get("duration", "nan")),
        },
        "frames": {
            "directory": layout.rel(layout.frames_dir),
            "pattern": video["frame_filename_pattern"],
            "first_frame": video["first_frame"],
            "last_frame": video["last_frame"],
            "count": video["frame_count"],
        },
        "ground_truth": {
            **file_entry(layout, layout.ground_truth),
            "schema": "blender/schemas/syn_ground_truth.schema.json",
            "schema_version": gt["schema_version"],
            "objects": len(gt["objects"]),
            "events": len(gt["events"]),
        },
        "coordinate_system": gt["coordinate_system"]["name"],
        "expected_outcome": gt["expected_outcome"],
        "validation": {
            "ok": validation["ok"],
            "passed": validation["passed"],
            "failed": validation["failed"],
        },
        "content_note": (
            "Procedurally generated synthetic scene. No real site, person or vehicle is depicted, "
            "and no third-party asset is included."
        ),
    }


def normalise_steps(steps: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Run-log entries in time order, each tagged with the plan it ran under and its outcome.

    Entries logged since manifest format 2 carry ``plan_sha256`` themselves. Older entries take
    the hash of the most recent preceding ``plan`` entry: every orchestrator invocation runs the
    plan stage first, so that is the plan the invocation used. A Blender stage that logged
    ``started`` but never a completion record (the process was killed) becomes ``interrupted``.
    """
    current: str | None = None
    tagged: list[dict[str, Any]] = []
    for raw in steps:
        entry = dict(raw)
        if entry.get("stage") == "plan" and entry.get("plan_sha256"):
            current = entry["plan_sha256"]
        if entry.get("plan_sha256"):
            entry.setdefault("plan_sha256_basis", "logged")
        else:
            entry["plan_sha256"] = current
            entry["plan_sha256_basis"] = "preceding_plan_step"
        if "status" not in entry and "exit_code" in entry:
            entry["status"] = "completed" if entry["exit_code"] == 0 else "failed"
        tagged.append(entry)
    closed = {e["attempt_id"] for e in tagged if e.get("attempt_id") and e.get("status") != "started"}
    out: list[dict[str, Any]] = []
    for entry in tagged:
        if entry.get("status") == "started":
            if entry.get("attempt_id") in closed:
                continue
            entry = {
                **entry,
                "status": "interrupted",
                "note": "a start record without a completion record: the process ended before finishing",
            }
        out.append(entry)
    return sorted(out, key=lambda e: str(e.get("started_utc", "")))


def render_report_for(layout: Layout, step: Mapping[str, Any]) -> dict[str, Any] | None:
    """The render report a render step wrote (logged path, else matched by start time)."""
    if step.get("report"):
        path = layout.repo_root / str(step["report"])
    else:
        stamp = str(step.get("started_utc", "")).replace("-", "").replace(":", "")
        path = layout.work_dir / f"render_report_{stamp}.json"
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return {
        "file": layout.rel(path),
        "rendered": data.get("rendered"),
        "skipped_valid": data.get("skipped_valid"),
        "quarantined": len(data.get("quarantined", [])),
        "seconds": data.get("seconds"),
    }


def frames_entry(layout: Layout) -> dict[str, Any]:
    """Count, bytes and one hash over every frame's name and contents."""
    pngs = sorted(layout.frames_dir.glob("frame_*.png"))
    digest = hashlib.sha256()
    for path in pngs:
        digest.update(f"{path.name}\0{sha256_file(path)}\n".encode())
    render_manifest = layout.frames_dir / "render_manifest.json"
    return {
        "directory": layout.rel(layout.frames_dir),
        "count": len(pngs),
        "bytes": sum(p.stat().st_size for p in pngs),
        "files_sha256": digest.hexdigest(),
        "files_sha256_method": "sha256 over lines '<file name>\\0<sha256 of file>\\n' in name order",
        "render_manifest": file_entry(layout, render_manifest) if render_manifest.exists() else None,
    }


def superseded_files(layout: Layout) -> list[dict[str, Any]]:
    """Earlier intermediates of this dataset/profile that were moved aside rather than deleted."""
    found = sorted(layout.superseded_dir.glob("*")) if layout.superseded_dir.is_dir() else []
    blend_dir = layout.blend_path.parent / "superseded"
    if blend_dir.is_dir():
        found += sorted(blend_dir.glob(f"{layout.blend_path.stem}_*"))
    return [file_entry(layout, p) for p in found if p.is_file()]


def supersede(path: Path, dest_dir: Path, stamp: str) -> Path:
    """Move ``path`` into ``dest_dir`` as ``<stem>_<stamp><suffix>``; never replaces a file."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / f"{path.stem}_{stamp}{path.suffix}"
    if target.exists():
        raise FileExistsError(f"{target} already exists; nothing was moved")
    os.replace(path, target)
    return target


def build_run_history(
    *, layout: Layout, gt: Mapping[str, Any], steps: Sequence[Mapping[str, Any]], generated_at: str
) -> dict[str, Any]:
    final = gt["provenance"]["plan_sha256"]
    plans: list[str | None] = []
    for s in steps:
        if s.get("plan_sha256") not in plans:
            plans.append(s.get("plan_sha256"))
    return {
        "format": HISTORY_FORMAT,
        "dataset_id": gt["dataset_id"],
        "render_profile": gt["video"]["render_profile"],
        "generated_at_utc": generated_at,
        "final_plan_sha256": final,
        "runs": [
            {"plan_sha256": h, "final": h == final, "steps": [s for s in steps if s.get("plan_sha256") == h]}
            for h in plans
        ],
        "superseded_files": superseded_files(layout),
        "scope": (
            "Work done through generate_dataset.py, from its run log. Entries with source "
            "'reconstructed' were added after the fact from evidence named in the entry."
        ),
    }


def build_generation_manifest(
    *,
    layout: Layout,
    gt: Mapping[str, Any],
    steps: Sequence[Mapping[str, Any]],
    ffmpeg_version: str,
    generated_at: str,
    history: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Describe the final generation only: the plan, scene, scripts and steps that produced the
    outputs. Steps of superseded plans are left to the run history (``history``)."""
    prov = gt["provenance"]
    final = prov["plan_sha256"]
    final_steps = [s for s in steps if s.get("plan_sha256") == final]
    attempts = []
    for s in final_steps:
        if s.get("stage") == "render":
            attempts.append({**s, "report": render_report_for(layout, s)})
    blender_dir = layout.repo_root / "blender"
    return {
        "format": MANIFEST_FORMAT,
        "generator": "aegis-synth",
        "generated_at_utc": generated_at,
        "dataset_id": gt["dataset_id"],
        "mission_id": gt["mission_id"],
        "render_profile": gt["video"]["render_profile"],
        "environment": {
            "orchestrator_python": platform.python_version(),
            "os": f"{platform.system()} {platform.release()}",
            "blender_version": prov["blender_version"],
            "blender_build_hash": prov.get("blender_build_hash"),
            "blender_python": prov.get("blender_python"),
            "ffmpeg": ffmpeg_version,
        },
        "inputs": {
            "scenario": {
                "file": f"blender/scenarios/{prov['scenario_file']}",
                "sha256": prov["scenario_sha256"],
                "seed": prov["seed"],
            },
            "plan": {**file_entry(layout, layout.plan), "plan_sha256": final},
            "scene": {
                **file_entry(layout, layout.blend_path),
                "built_from_plan_sha256": final,
                "check": "the ground-truth and render stages refuse a .blend whose stored plan hash differs",
            },
            "scripts": {
                "sha256_at_ground_truth_export": prov["scripts_sha256"],
                "sha256_now": tree_sha256(blender_dir / "scripts", blender_dir / "schemas"),
                "covers": "every .py and .json under blender/scripts and blender/schemas",
                "script_version_at_ground_truth_export": prov.get("script_version"),
                "note": (
                    "sha256_now is taken when this manifest is written; a different value means "
                    "generator files changed after the ground truth was exported"
                ),
            },
            "asset_manifest": prov["asset_manifest"],
        },
        "final_run": {
            "plan_sha256": final,
            "steps": final_steps,
            "render_attempts": attempts,
        },
        "outputs": {
            "video": file_entry(layout, layout.video),
            "ground_truth": file_entry(layout, layout.ground_truth),
            "metadata": file_entry(layout, layout.metadata),
            "frames": frames_entry(layout),
        },
        "history": None
        if history is None
        else {
            **file_entry(layout, layout.run_history),
            "superseded_runs": sum(1 for r in history["runs"] if not r["final"]),
            "superseded_files": len(history["superseded_files"]),
        },
    }
