"""Validation of generated outputs: ground-truth JSON, PNG frame sequences and the MP4.

Each check appends a named result to a :class:`Report`. Nothing here mutates outputs.
JSON-Schema validation uses ``jsonschema`` (a dependency of altair, so present in the
project venv); it is imported lazily.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

from .ground_truth import evaluate_security_rules
from .png_check import frame_filename, inspect_png
from .zones import region_from_dict

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "schemas" / "syn_ground_truth.schema.json"
TIME_TOLERANCE_S = 1e-6


@dataclass
class Report:
    checks: list[dict[str, Any]] = field(default_factory=list)

    def add(self, name: str, ok: bool, detail: str = "") -> bool:
        self.checks.append({"check": name, "ok": bool(ok), "detail": detail})
        return ok

    @property
    def ok(self) -> bool:
        return all(c["ok"] for c in self.checks)

    @property
    def failures(self) -> list[dict[str, Any]]:
        return [c for c in self.checks if not c["ok"]]

    def extend(self, other: Report) -> None:
        self.checks.extend(other.checks)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "passed": sum(c["ok"] for c in self.checks),
            "failed": len(self.failures),
            "checks": self.checks,
        }


def load_schema(path: str | Path = SCHEMA_PATH) -> dict[str, Any]:
    schema: dict[str, Any] = json.loads(Path(path).read_text(encoding="utf-8"))
    return schema


def _schema_errors(doc: Mapping[str, Any], schema: Mapping[str, Any], limit: int = 5) -> list[str]:
    from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(doc), key=lambda e: list(e.absolute_path))
    return [f"{'/'.join(str(p) for p in e.absolute_path) or '<root>'}: {e.message}" for e in errors[:limit]]


def _first_problem(items: list[Any], predicate: Callable[[Any], bool]) -> Any:
    return next((i for i in items if not predicate(i)), None)


def validate_ground_truth(
    doc: Mapping[str, Any],
    *,
    schema: Mapping[str, Any] | None = None,
    expected: Mapping[str, Any] | None = None,
) -> Report:
    """Schema plus the semantic rules the schema cannot express.

    ``expected`` may pin ``frame_count``, ``fps``, ``width_px``, ``height_px`` and
    ``duration_s`` (e.g. 900 / 30 / 1920 / 1080 / 30.0 for the full profile).
    """
    rep = Report()
    if schema is not None:
        errors = _schema_errors(doc, schema)
        if not rep.add("schema", not errors, "; ".join(errors)):
            return rep  # the semantic checks below assume the schema's shape
    video = doc["video"]
    fps = int(video["fps"])
    first, last, count = int(video["first_frame"]), int(video["last_frame"]), int(video["frame_count"])
    frames = list(range(first, last + 1))
    rep.add("source_type_synthetic", doc["source_type"] == "SYNTHETIC")
    rep.add("coordinates_not_geographic", doc["coordinate_system"].get("geographic") is False)
    rep.add("frame_range", last - first + 1 == count, f"{first}..{last} for {count} frames")
    rep.add(
        "duration_matches_frames",
        math.isclose(video["duration_s"], count / fps, abs_tol=TIME_TOLERANCE_S),
        f"{video['duration_s']} s vs {count}/{fps}",
    )
    for key, value in (expected or {}).items():
        actual = video.get(key)
        same = (
            math.isclose(actual, value, abs_tol=TIME_TOLERANCE_S)
            if isinstance(value, float)
            else actual == value
        )
        rep.add(f"expected_{key}", same, f"{actual!r} (expected {value!r})")

    def ts_ok(frame: int, t: float) -> bool:
        return abs(t - (frame - first) / fps) <= TIME_TOLERANCE_S

    poses = doc["camera"]["poses"]
    rep.add(
        "camera_poses_cover_every_frame",
        [p["frame"] for p in poses] == frames,
        f"{len(poses)} poses for {count} frames",
    )
    bad = _first_problem(poses, lambda p: ts_ok(p["frame"], p["t_s"]))
    rep.add("camera_timestamps", bad is None, "" if bad is None else f"frame {bad['frame']} t_s={bad['t_s']}")
    bad = _first_problem(
        poses, lambda p: abs(math.sqrt(sum(c * c for c in p["rotation_quaternion_wxyz"])) - 1) < 1e-4
    )
    rep.add("camera_quaternions_unit", bad is None, "" if bad is None else f"frame {bad['frame']}")
    shot_ids = [s["id"] for s in doc["camera"]["shots"]]
    rep.add("camera_shot_refs", all(p["shot_id"] in shot_ids for p in poses))

    object_ids = [o["object_id"] for o in doc["objects"]]
    track_ids = [t["track_id"] for t in doc["tracks"]]
    zone_ids = [z["id"] for z in doc["zones"]]
    area_ids = [a["id"] for a in doc["areas"]]
    event_ids = [e["event_id"] for e in doc["events"]]
    for name, ids in (
        ("objects", object_ids),
        ("tracks", track_ids),
        ("zones", zone_ids),
        ("areas", area_ids),
        ("events", event_ids),
    ):
        rep.add(f"unique_{name}_ids", len(ids) == len(set(ids)), f"{len(ids)} ids")
    rep.add("zone_and_area_ids_disjoint", not set(zone_ids) & set(area_ids))
    rep.add(
        "object_track_refs",
        sorted(o["track_id"] for o in doc["objects"]) == sorted(track_ids)
        and sorted(t["object_id"] for t in doc["tracks"]) == sorted(object_ids),
    )
    rep.add("one_track_per_object", len(track_ids) == len(object_ids))

    for track in doc["tracks"]:
        tid = track["track_id"]
        tf = track["frames"]
        rep.add(f"{tid}:frames_complete", [f["frame"] for f in tf] == frames, f"{len(tf)} entries")
        bad = _first_problem(tf, lambda f: ts_ok(f["frame"], f["t_s"]))
        rep.add(f"{tid}:timestamps", bad is None, "" if bad is None else f"frame {bad['frame']}")
        bad = _first_problem(
            tf, lambda f: set(f["zone_ids"]) <= set(zone_ids) and set(f["area_ids"]) <= set(area_ids)
        )
        rep.add(f"{tid}:zone_refs", bad is None, "" if bad is None else f"frame {bad['frame']}")

        def box_ok(f: Mapping[str, Any]) -> bool:
            b = f["bbox"]
            if b is None:
                return (
                    f["in_frame"] is False and f["visible_fraction"] is None and f["bbox_truncated"] is False
                )
            return f["in_frame"] is True and all(0.0 <= v <= 1.0 for v in b) and b[0] < b[2] and b[1] < b[3]

        bad = _first_problem(tf, box_ok)
        rep.add(
            f"{tid}:bboxes_normalised",
            bad is None,
            "" if bad is None else f"frame {bad['frame']}: {bad['bbox']}",
        )
    events_ok = True
    detail = ""
    for e in doc["events"]:
        refs_ok = (
            all(o in object_ids for o in e["object_ids"])
            and (e["zone_id"] is None or e["zone_id"] in zone_ids)
            and (e["area_id"] is None or e["area_id"] in area_ids)
        )
        range_ok = first <= e["start_frame"] <= e["end_frame"] <= last
        time_ok = ts_ok(e["start_frame"], e["start_t_s"]) and ts_ok(e["end_frame"], e["end_t_s"])
        if not (refs_ok and range_ok and time_ok):
            events_ok, detail = False, f"{e['event_id']}: refs={refs_ok} range={range_ok} time={time_ok}"
            break
    rep.add("events_consistent", events_ok, detail)

    # Recompute the security rules from the tracks and the zone polygons, independently of the
    # values stored in the document, and compare with the scenario's expectation.
    zones = [
        region_from_dict(
            {
                "id": z["id"],
                "name": z["name"],
                "kind": z["kind"],
                "restricted": z["restricted"],
                "polygons": z["polygons_xy_m"],
            }
        )
        for z in doc["zones"]
    ]
    recomputed_zone_ids_ok = all(
        sorted(z.region_id for z in zones if z.contains(f["position_m"][0], f["position_m"][1]))
        == f["zone_ids"]
        for t in doc["tracks"]
        for f in t["frames"]
    )
    rep.add("zone_membership_recomputes", recomputed_zone_ids_ok)
    measured = sum(c["violations"] for c in evaluate_security_rules(doc["tracks"], zones))
    stored = sum(c["violations"] for c in doc["security_checks"])
    outcome = doc["expected_outcome"]
    rep.add(
        "security_checks_recompute",
        measured == stored == outcome["measured_security_violations"],
        f"recomputed {measured}, stored {stored}",
    )
    rep.add(
        "security_violations_as_expected",
        measured == outcome["security_violations"],
        f"measured {measured}, expected {outcome['security_violations']}",
    )
    return rep


def compare_deterministic(a: bytes, b: bytes) -> Report:
    rep = Report()
    rep.add("deterministic_bytes", a == b, f"{len(a)} vs {len(b)} bytes")
    return rep


def validate_frames(
    directory: str | Path, *, first: int, last: int, width: int, height: int, decode: bool = True
) -> Report:
    """Every expected frame present, structurally valid and of the right size; nothing extra."""
    rep = Report()
    root = Path(directory)
    expected = {frame_filename(f) for f in range(first, last + 1)}
    present = {p.name for p in root.glob("frame_*.png")} if root.is_dir() else set()
    missing = sorted(expected - present)
    extra = sorted(present - expected)
    rep.add(
        "frames_present",
        not missing,
        f"{len(expected) - len(missing)}/{len(expected)} present"
        + (f"; first missing {missing[0]}" if missing else ""),
    )
    rep.add("no_unexpected_frames", not extra, f"unexpected: {extra[:3]}" if extra else "")
    bad = []
    for name in sorted(expected & present):
        info = inspect_png(root / name, decode=decode)
        if not info.ok or (info.width, info.height) != (width, height):
            bad.append(f"{name}: {info.error or f'{info.width}x{info.height}'}")
    rep.add("frames_valid_png", not bad, "; ".join(bad[:3]))
    return rep


def check_probe(probe: Mapping[str, Any], *, width: int, height: int, fps: int, frame_count: int) -> Report:
    """Check ``ffprobe -count_frames -show_streams -show_format -of json`` output."""
    rep = Report()
    streams = [s for s in probe.get("streams", []) if s.get("codec_type") == "video"]
    if not rep.add("one_video_stream", len(streams) == 1, f"{len(streams)} video streams"):
        return rep
    s = streams[0]
    rep.add("codec_h264", s.get("codec_name") == "h264", str(s.get("codec_name")))
    rep.add("pixel_format_yuv420p", s.get("pix_fmt") == "yuv420p", str(s.get("pix_fmt")))
    rep.add(
        "resolution",
        (s.get("width"), s.get("height")) == (width, height),
        f"{s.get('width')}x{s.get('height')}",
    )
    rate = Fraction(str(s.get("avg_frame_rate", "0/1")))
    rep.add("frame_rate", rate == fps, f"{rate}")
    counted = int(s.get("nb_read_frames", -1))
    rep.add("decoded_frame_count", counted == frame_count, f"{counted} decoded (expected {frame_count})")
    duration = float(probe.get("format", {}).get("duration", s.get("duration", "nan")))
    rep.add(
        "duration",
        math.isclose(duration, frame_count / fps, abs_tol=0.5 / fps),
        f"{duration:.4f} s (expected {frame_count / fps:.4f})",
    )
    rep.add("no_audio", not [x for x in probe.get("streams", []) if x.get("codec_type") == "audio"])
    return rep
