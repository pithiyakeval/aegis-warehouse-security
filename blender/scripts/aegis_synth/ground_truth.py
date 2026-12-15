"""Assemble the ground-truth document from values sampled out of the evaluated Blender scene.

The Blender exporter (``export_ground_truth.py``) samples, for every frame, the camera's
world pose and each tracked object's world position, yaw, projected image box and visible
fraction. This module turns those samples into the ground-truth JSON: it derives zone
membership, speeds and events from the sampled positions, and evaluates the scenario's
security rules. It adds nothing that was not measured or derived from measurements: no
detections, no confidence scores, no model output.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from . import GROUND_TRUTH_SCHEMA_VERSION, SCRIPT_VERSION
from .geometry import mat_vec, quaternion_to_matrix, wrap_degrees
from .outputs import r6, r6v
from .zones import Region, region_from_dict

TIMESTAMP_CONVENTION = "t_s = (frame - frame_start) / fps; frame_start = 1; frame N covers [t_s, t_s + 1/fps)"

BBOX_CONVENTION: dict[str, Any] = {
    "format": "xyxy",
    "fields": ["x_min", "y_min", "x_max", "y_max"],
    "normalised": True,
    "origin": "top-left of the full rendered image",
    "x_axis": "right, x = column / image width",
    "y_axis": "down, y = row / image height",
    "range": [0.0, 1.0],
    "source": "every vertex of the object's evaluated mesh, projected through the Blender scene "
    "camera; the box is the axis-aligned bounds of the projected vertices in front of "
    "the near clip plane, clipped to the image",
    "null_when": "no vertex is in front of the camera, or the box lies entirely outside the image",
    "truncated": "true when clipping to the image changed the box",
    "occlusion": "the box is the full projected extent and does not shrink when the object is "
    "partly hidden; see visible_fraction",
}

VISIBILITY_METHOD: dict[str, Any] = {
    "field": "visible_fraction",
    "definition": "of the object's mesh vertices that project inside the image, the sampled share "
    "whose line of sight from the camera is not blocked by another object",
    "method": "Blender scene.ray_cast from the camera to each sampled vertex; up to 24 in-image "
    "vertices are taken at a fixed stride through the mesh's vertex order; hits on the object "
    "itself count as visible; ground surfaces and see-through chain-link fence panels "
    "are ignored as occluders",
    "sampled_vertices_max": 24,
    "null_when": "the object is not in frame",
    "reliability": "an estimate from vertex sampling, not a per-pixel visibility mask",
    "not_measured": [
        "self-occlusion: a vertex hidden only by the object's own body counts as visible, so the "
        "value is not the share of the object's surface the camera sees",
        "truncation: parts outside the image are not sampled; see bbox_truncated",
    ],
    "limitations": [
        "vertex-weighted, not area-weighted: finely modelled parts weigh more than large flat panels",
        "coarse when few vertices are in the image: with n samples the value moves in steps of 1/n",
        "not a pixel measure: a distant object can be fully visible yet cover only a few pixels",
    ],
}


def frame_timestamp(frame: int, fps: int, frame_start: int = 1) -> float:
    return r6((frame - frame_start) / fps)


def _runs(flags: Sequence[bool]) -> list[tuple[int, int]]:
    """Index ranges [start, end] (inclusive) where flags are True."""
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for i, flag in enumerate(flags):
        if flag and start is None:
            start = i
        elif not flag and start is not None:
            runs.append((start, i - 1))
            start = None
    if start is not None:
        runs.append((start, len(flags) - 1))
    return runs


def _speeds(positions: Sequence[Sequence[float]], fps: int) -> list[float]:
    """Ground-plane speed per frame: backward difference (forward for the first frame)."""
    n = len(positions)
    if n < 2:
        return [0.0] * n
    step = [
        math.hypot(positions[i][0] - positions[i - 1][0], positions[i][1] - positions[i - 1][1]) * fps
        for i in range(1, n)
    ]
    return [r6(step[0]), *(r6(s) for s in step)]


def _camera_forward(q: Sequence[float]) -> list[float]:
    """World direction of the camera's viewing axis (local -Z)."""
    rot = quaternion_to_matrix(q)
    return r6v(mat_vec(rot, (0.0, 0.0, -1.0)))


def build_tracks(
    plan: Mapping[str, Any],
    object_samples: Mapping[str, Sequence[Mapping[str, Any]]],
    zones: Sequence[Region],
    areas: Sequence[Region],
) -> list[dict[str, Any]]:
    fps = int(plan["profile"]["fps"])
    frame_start = int(plan["frame_start"])
    tracks = []
    for actor in plan["actors"]:
        oid = actor["object_id"]
        samples = sorted(object_samples[oid], key=lambda s: s["frame"])
        positions = [s["position"] for s in samples]
        speeds = _speeds(positions, fps)
        frames = []
        for s, speed in zip(samples, speeds, strict=True):
            x, y = s["position"][0], s["position"][1]
            bbox = s.get("bbox")
            frames.append(
                {
                    "frame": int(s["frame"]),
                    "t_s": frame_timestamp(int(s["frame"]), fps, frame_start),
                    "position_m": r6v(s["position"]),
                    "heading_deg": r6(wrap_degrees(math.degrees(float(s["yaw_rad"])))),
                    "speed_mps": speed,
                    "zone_ids": sorted(z.region_id for z in zones if z.contains(x, y)),
                    "area_ids": sorted(a.region_id for a in areas if a.contains(x, y)),
                    "in_frame": bbox is not None,
                    "bbox": None if bbox is None else r6v(bbox),
                    "bbox_truncated": bool(s.get("truncated", False)) if bbox is not None else False,
                    "visible_fraction": None
                    if bbox is None or s.get("visible_fraction") is None
                    else r6(float(s["visible_fraction"])),
                    "camera_distance_m": None
                    if s.get("camera_distance_m") is None
                    else r6(float(s["camera_distance_m"])),
                }
            )
        tracks.append({"track_id": f"T-{oid}", "object_id": oid, "frames": frames})
    return tracks


def _event(
    etype: str,
    oid: str,
    frames: Sequence[Mapping[str, Any]],
    i0: int,
    i1: int,
    description: str,
    zone_id: str | None = None,
    area_id: str | None = None,
) -> dict[str, Any]:
    return {
        "type": etype,
        "object_ids": [oid],
        "zone_id": zone_id,
        "area_id": area_id,
        "start_frame": frames[i0]["frame"],
        "end_frame": frames[i1]["frame"],
        "start_t_s": frames[i0]["t_s"],
        "end_t_s": frames[i1]["t_s"],
        "basis": "derived_from_tracks",
        "description": description,
    }


def derive_events(
    plan: Mapping[str, Any],
    tracks: Sequence[Mapping[str, Any]],
    zones: Sequence[Region],
    areas: Sequence[Region],
) -> list[dict[str, Any]]:
    """Events derived only from sampled positions and speeds, in a stable order with ids."""
    moving_threshold = float(plan["moving_speed_mps"])
    classes = {a["object_id"]: a["class"] for a in plan["actors"]}
    zone_names = {z.region_id: z.name for z in zones}
    area_by_id = {a.region_id: a for a in areas}
    site = next((a for a in areas if a.kind == "site_boundary"), None)
    events: list[dict[str, Any]] = []
    for track in tracks:
        oid = track["object_id"]
        frames = track["frames"]
        cls = classes[oid]
        for zone in zones:
            for i0, i1 in _runs([zone.region_id in f["zone_ids"] for f in frames]):
                events.append(
                    _event(
                        "ZONE_PRESENCE",
                        oid,
                        frames,
                        i0,
                        i1,
                        f"{oid} inside {zone.region_id} ({zone_names[zone.region_id]})",
                        zone_id=zone.region_id,
                    )
                )
        moving = [f["speed_mps"] > moving_threshold for f in frames]
        moving_type = "PERSON_WALKING" if cls == "person" else "VEHICLE_MOVING"
        still_type = "PERSON_STATIONARY" if cls == "person" else "VEHICLE_STATIONARY"
        for i0, i1 in _runs(moving):
            events.append(_event(moving_type, oid, frames, i0, i1, f"{oid} moving"))
        for i0, i1 in _runs([not m for m in moving]):
            events.append(_event(still_type, oid, frames, i0, i1, f"{oid} stationary"))
            if cls != "vehicle":
                continue
            for kind, etype in (
                ("parking_space", "VEHICLE_PARKED"),
                ("loading_bay_stand", "VEHICLE_AT_LOADING_BAY"),
            ):
                common = set.intersection(*(set(f["area_ids"]) for f in frames[i0 : i1 + 1]))
                for area_id in sorted(a for a in common if area_by_id[a].kind == kind):
                    events.append(
                        _event(
                            etype,
                            oid,
                            frames,
                            i0,
                            i1,
                            f"{oid} stationary in {area_id} ({area_by_id[area_id].name})",
                            area_id=area_id,
                        )
                    )
        if site is not None:
            inside = [site.region_id in f["area_ids"] for f in frames]
            for i in range(1, len(frames)):
                if inside[i] and not inside[i - 1]:
                    events.append(
                        _event(
                            "SITE_ENTRY",
                            oid,
                            frames,
                            i,
                            i,
                            f"{oid} crossed into the site boundary",
                            area_id=site.region_id,
                        )
                    )
                elif inside[i - 1] and not inside[i]:
                    events.append(
                        _event(
                            "SITE_EXIT",
                            oid,
                            frames,
                            i,
                            i,
                            f"{oid} crossed out of the site boundary",
                            area_id=site.region_id,
                        )
                    )
    events.sort(
        key=lambda e: (
            e["start_frame"],
            e["end_frame"],
            e["type"],
            e["object_ids"],
            e["zone_id"] or "",
            e["area_id"] or "",
        )
    )
    for n, event in enumerate(events, start=1):
        event["event_id"] = f"EV-{n:04d}"
    return events


def evaluate_security_rules(
    tracks: Sequence[Mapping[str, Any]], zones: Sequence[Region]
) -> list[dict[str, Any]]:
    """Apply the scenario's rule set to the tracks. Each check counts entry intervals."""
    restricted = sorted(z.region_id for z in zones if z.restricted)
    entries = []
    for track in tracks:
        for zid in restricted:
            for i0, _ in _runs([zid in f["zone_ids"] for f in track["frames"]]):
                entries.append(
                    {"object_id": track["object_id"], "zone_id": zid, "frame": track["frames"][i0]["frame"]}
                )
    return [
        {
            "rule": "RESTRICTED_ZONE_ENTRY",
            "description": "any tracked person or vehicle inside a zone marked restricted",
            "zones": restricted,
            "violations": len(entries),
            "instances": entries,
        }
    ]


def build_ground_truth(
    *,
    plan: Mapping[str, Any],
    camera_samples: Sequence[Mapping[str, Any]],
    object_samples: Mapping[str, Sequence[Mapping[str, Any]]],
    render: Mapping[str, Any],
    provenance: Mapping[str, Any],
) -> dict[str, Any]:
    """Build the ground-truth document. ``render`` and ``provenance`` hold values read from Blender."""
    zones = [region_from_dict(_region_raw(z)) for z in plan["zones"]]
    areas = [region_from_dict(_region_raw(a)) for a in plan["areas"]]
    fps = int(plan["profile"]["fps"])
    frame_start = int(plan["frame_start"])
    shots_by_frame = {c["frame"]: c["shot_id"] for c in plan["camera"]["frames"]}
    tracks = build_tracks(plan, object_samples, zones, areas)
    events = derive_events(plan, tracks, zones, areas)
    checks = evaluate_security_rules(tracks, zones)
    poses = []
    for c in sorted(camera_samples, key=lambda s: s["frame"]):
        q = r6v(c["rotation_quaternion_wxyz"])
        poses.append(
            {
                "frame": int(c["frame"]),
                "t_s": frame_timestamp(int(c["frame"]), fps, frame_start),
                "position_m": r6v(c["position"]),
                "altitude_m": r6(float(c["position"][2])),
                "rotation_quaternion_wxyz": q,
                "forward_unit": _camera_forward(q),
                "shot_id": shots_by_frame[int(c["frame"])],
            }
        )
    expected = dict(plan["expected_outcome"])
    return {
        "schema_version": GROUND_TRUTH_SCHEMA_VERSION,
        "dataset_id": plan["dataset_id"],
        "mission_id": plan["mission_id"],
        "scenario": {
            "id": plan["scenario_id"],
            "title": plan["scenario_title"],
            "description": plan["scenario_description"],
            "seed": plan["seed"],
        },
        "source_type": "SYNTHETIC",
        "annotation_policy": (
            "Every value is read from the evaluated Blender scene or derived deterministically from "
            "those values. There are no detections, no confidence scores and no model outputs."
        ),
        "coordinate_system": dict(plan["coordinate_system"]),
        "video": {
            "file": "source.mp4",
            "frames_directory": "frames",
            "frame_filename_pattern": "frame_{frame:06d}.png",
            "width_px": int(plan["profile"]["width"]),
            "height_px": int(plan["profile"]["height"]),
            "fps": fps,
            "frame_count": int(plan["frame_count"]),
            "first_frame": frame_start,
            "last_frame": int(plan["frame_end"]),
            "duration_s": r6(int(plan["frame_count"]) / fps),
            "timestamp_convention": TIMESTAMP_CONVENTION,
            "codec": "H.264",
            "render_profile": plan["profile"]["name"],
            "render": dict(render),
        },
        "camera": {
            "intrinsics": _intrinsics(plan),
            "shots": plan["camera"]["shots"],
            "pose_convention": "position in site metres; rotation maps camera-local axes to the site "
            "frame; the camera looks along its local -Z with +Y up (Blender)",
            "poses": poses,
        },
        "bbox_convention": BBOX_CONVENTION,
        "visibility_method": VISIBILITY_METHOD,
        "zones": [z.as_dict() for z in zones],
        "areas": [a.as_dict() for a in areas],
        "objects": [
            {
                "object_id": a["object_id"],
                "class": a["class"],
                "subclass": a["subclass"],
                "label": a["label"],
                "model": a["model"],
                "dimensions_m": a["dimensions_m"],
                "motion_type": a["motion"]["motion_type"],
                "track_id": f"T-{a['object_id']}",
            }
            for a in plan["actors"]
        ],
        "tracks": tracks,
        "events": events,
        "security_checks": checks,
        "expected_outcome": {
            "incident_count": expected["incident_count"],
            "security_violations": expected["security_violations"],
            "false_positive_test": expected["false_positive_test"],
            "measured_security_violations": sum(c["violations"] for c in checks),
            "notes": str(expected.get("notes", "")).strip(),
        },
        "provenance": {
            "generator": "aegis-synth",
            "script_version": SCRIPT_VERSION,
            "seed": plan["seed"],
            "scenario_file": plan["scenario_file"],
            "scenario_sha256": plan["scenario_sha256"],
            "plan_sha256": plan["plan_sha256"],
            **dict(provenance),
        },
    }


def _intrinsics(plan: Mapping[str, Any]) -> dict[str, Any]:
    from .projection import CameraIntrinsics

    i = plan["camera"]["intrinsics"]
    return CameraIntrinsics(
        lens_mm=float(i["lens_mm"]),
        sensor_width_mm=float(i["sensor_width_mm"]),
        width_px=int(plan["profile"]["width"]),
        height_px=int(plan["profile"]["height"]),
        clip_start_m=float(i["clip_start_m"]),
        clip_end_m=float(i["clip_end_m"]),
    ).as_dict()


def _region_raw(d: Mapping[str, Any]) -> dict[str, Any]:
    """Region.as_dict() output back into region_from_dict() input."""
    return {
        "id": d["id"],
        "name": d["name"],
        "kind": d["kind"],
        "restricted": d["restricted"],
        "polygons": d["polygons_xy_m"],
    }
