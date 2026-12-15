"""Resumable PNG-sequence rendering (Blender only).

Rules:

* A frame already on disk that passes :func:`aegis_synth.png_check.is_complete_frame` (valid
  PNG, right size) is never rendered again and never overwritten.
* Each frame is rendered to a hidden temporary file, validated, then renamed into place, so
  an interrupted render never leaves a half-written ``frame_NNNNNN.png``.
* A frame file that exists but is invalid (e.g. from a crash outside this script) is moved
  to ``frames/_invalid/``, not deleted, and re-rendered.
* ``frames/render_manifest.json`` pins the plan hash and render settings. A resume with a
  different plan or settings is refused, so frames from two different scenes never mix.

The MP4 is not produced here: ``encode_video.py`` encodes only after every frame validates.
"""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path
from typing import Any

import bpy
from aegis_synth.outputs import canonical_json, write_once
from aegis_synth.png_check import frame_filename, inspect_png, is_complete_frame


def render_manifest(plan: dict[str, Any], render: dict[str, Any], blender_version: str) -> dict[str, Any]:
    return {
        "dataset_id": plan["dataset_id"],
        "plan_sha256": plan["plan_sha256"],
        "profile": plan["profile"],
        "frame_start": plan["frame_start"],
        "frame_end": plan["frame_end"],
        "render": render,
        "blender_version": blender_version,
    }


def render_frames(
    plan: dict[str, Any], frames_dir: Path, render: dict[str, Any], limit: int | None = None
) -> dict[str, Any]:
    scene = bpy.context.scene
    frames_dir.mkdir(parents=True, exist_ok=True)
    manifest = render_manifest(plan, render, bpy.app.version_string)
    write_once(frames_dir / "render_manifest.json", canonical_json(manifest).encode("utf-8"))
    width, height = int(plan["profile"]["width"]), int(plan["profile"]["height"])
    first, last = int(plan["frame_start"]), int(plan["frame_end"])
    stats: dict[str, Any] = {"skipped_valid": 0, "rendered": 0, "quarantined": [], "seconds": 0.0}
    started = time.monotonic()
    for frame in range(first, last + 1):
        final = frames_dir / frame_filename(frame)
        if final.exists():
            if is_complete_frame(final, width, height):
                stats["skipped_valid"] += 1
                continue
            quarantine = frames_dir / "_invalid"
            quarantine.mkdir(exist_ok=True)
            moved = quarantine / f"{final.name}.{int(time.time())}"
            shutil.move(str(final), str(moved))
            stats["quarantined"].append(moved.name)
        if limit is not None and stats["rendered"] >= limit:
            break
        tmp = frames_dir / f".{final.name}.partial"
        if tmp.exists():
            tmp.unlink()  # our own unfinished temporary file, never a completed frame
        scene.frame_set(frame)
        t0 = time.monotonic()
        bpy.ops.render.render()
        # save_render writes exactly to this path with the scene's colour management and
        # PNG settings applied (no frame number or extension is appended).
        bpy.data.images["Render Result"].save_render(filepath=str(tmp), scene=scene)
        info = inspect_png(tmp)
        if not info.ok or (info.width, info.height) != (width, height):
            raise RuntimeError(
                f"frame {frame}: rendered file is not a valid {width}x{height} PNG ({info.error})"
            )
        os.replace(tmp, final)
        stats["rendered"] += 1
        done = stats["rendered"] + stats["skipped_valid"]
        print(
            f"[aegis] render: frame {frame} in {time.monotonic() - t0:.1f}s ({done}/{last - first + 1})",
            flush=True,
        )
    stats["seconds"] = round(time.monotonic() - started, 1)
    return stats
