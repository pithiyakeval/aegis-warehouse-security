"""Shared helpers for the synthetic-video tests (imported by conftest and test modules)."""

from __future__ import annotations

import math
import struct
import zlib
from typing import Any

from aegis_synth.projection import CameraIntrinsics, box_from_points, project_point


def intrinsics_for(plan: dict[str, Any]) -> CameraIntrinsics:
    i = plan["camera"]["intrinsics"]
    return CameraIntrinsics(
        i["lens_mm"],
        i["sensor_width_mm"],
        plan["profile"]["width"],
        plan["profile"]["height"],
        i["clip_start_m"],
        i["clip_end_m"],
    )


def box_corners(position: list[float], yaw: float, dims: list[float]) -> list[tuple[float, float, float]]:
    x, y, z = position
    length, width, height = dims
    c, s = math.cos(yaw), math.sin(yaw)
    return [
        (x + c * dx - s * dy, y + s * dx + c * dy, z + dz)
        for dx in (-length / 2, length / 2)
        for dy in (-width / 2, width / 2)
        for dz in (0.0, height)
    ]


def stand_in_samples(plan: dict[str, Any]) -> dict[str, Any]:
    """TEST STAND-IN for what export_ground_truth.py samples from Blender.

    Uses the plan's poses and each actor's nominal box instead of the evaluated Blender mesh,
    and marks every in-frame object fully visible. It exists only to exercise the ground-truth
    assembly and validation logic; it is never used to produce a dataset.
    """
    intr = intrinsics_for(plan)
    cams = plan["camera"]["frames"]
    objects: dict[str, list[dict[str, Any]]] = {}
    for actor in plan["actors"]:
        rows = []
        for cam, fr in zip(cams, actor["frames"], strict=True):
            pts = [
                project_point(p, cam["position"], cam["rotation_quaternion_wxyz"], intr)
                for p in box_corners(fr["position"], fr["yaw_rad"], actor["dimensions_m"])
            ]
            box = box_from_points(pts, intr.clip_start_m)
            rows.append(
                {
                    "frame": fr["frame"],
                    "position": fr["position"],
                    "yaw_rad": fr["yaw_rad"],
                    "bbox": None if box.bbox is None else list(box.bbox),
                    "truncated": box.truncated,
                    "visible_fraction": None if box.bbox is None else 1.0,
                    "camera_distance_m": math.dist(fr["position"], cam["position"]),
                }
            )
        objects[actor["object_id"]] = rows
    camera = [
        {
            "frame": c["frame"],
            "position": c["position"],
            "rotation_quaternion_wxyz": c["rotation_quaternion_wxyz"],
        }
        for c in cams
    ]
    return {"camera": camera, "objects": objects}


STAND_IN_PROVENANCE = {
    "blender_version": "TEST-STAND-IN (not Blender)",
    "scripts_sha256": "0" * 64,
    "asset_manifest": {"file": "blender/assets/asset_manifest.json", "sha256": "0" * 64, "asset_ids": []},
}


def make_png(width: int, height: int, color: tuple[int, int, int] = (40, 80, 120)) -> bytes:
    """A minimal valid 8-bit RGB PNG."""

    def chunk(kind: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body))
            + kind
            + body
            + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
        )

    row = b"\x00" + bytes(color) * width
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(row * height))
        + chunk(b"IEND", b"")
    )
