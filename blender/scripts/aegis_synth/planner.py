"""Deterministic scene plan: every camera and actor pose, per frame, from scenario + seed.

The plan is the single input Blender needs: the Blender scripts only realise it (build the
geometry, keyframe the poses) and then read the evaluated scene back for ground truth. All
randomness comes from ``random.Random`` streams seeded by ``"<seed>:<stream>"``, one
stream per actor, so the same scenario and seed always give a byte-identical plan.

Timing: frame ``f`` (``frame_start``-based) is at ``t = (f - frame_start) / fps`` seconds.
"""

from __future__ import annotations

import bisect
import math
import random
from dataclasses import dataclass
from typing import Any

from . import PLAN_FORMAT, SCRIPT_VERSION
from .geometry import (
    ArcLengthPath,
    TimedSpline,
    continuous_quaternion,
    distance,
    look_at_matrix,
    matrix_to_quaternion,
    shortest_angle_delta,
    smoothstep,
    trapezoid_distance,
    trapezoid_profile,
    unwrap_angle,
)
from .outputs import json_sha256, r6, r6v
from .scenario import Actor, RenderProfile, Scenario

WALK_STRIDE_M = 0.75
WALK_BOB_M = 0.03
TURN_IN_PLACE_S = 0.8


def frame_time(frame: int, fps: int, frame_start: int = 1) -> float:
    return (frame - frame_start) / fps


def frame_at_time(t: float, fps: int, frame_start: int = 1) -> int:
    """The frame whose timestamp is closest to ``t`` seconds."""
    return frame_start + round(t * fps)


def rng_for(seed: int, stream: str) -> random.Random:
    return random.Random(f"{seed}:{stream}")


# ------------------------------------------------------------------------------ actors


@dataclass(frozen=True)
class _WalkSegment:
    t0: float
    t1: float
    moving: bool
    p0: tuple[float, float]
    p1: tuple[float, float]
    h0: float
    h1: float
    walked0: float  # distance walked before this segment


class WalkTimeline:
    """Piecewise walk: straight legs at constant speed, dwell (turning in place) between."""

    def __init__(self, motion: dict[str, Any], duration_s: float, rng: random.Random) -> None:
        legs = motion["legs"]
        speed = float(motion["speed_mps"])
        jitter = float(motion["dwell_jitter_s"])
        pos = (float(motion["start"][0]), float(motion["start"][1]))
        segments: list[_WalkSegment] = []
        t = 0.0
        walked = 0.0
        heading = self._heading(pos, legs[0]["to"])
        i = 0
        # Plan a little past the end so the last frame is always covered.
        while t <= duration_s + 1.0:
            if i > 10_000:
                raise ValueError("walk timeline does not advance; check legs and speed")
            leg = legs[i % len(legs)]
            dest = (float(leg["to"][0]), float(leg["to"][1]))
            d = distance(pos, dest)
            if d > 1e-9:
                heading = unwrap_angle(heading, self._heading(pos, dest))
                travel = d / speed
                segments.append(_WalkSegment(t, t + travel, True, pos, dest, heading, heading, walked))
                t += travel
                walked += d
                pos = dest
            dwell = max(0.0, float(leg["dwell_s"]) + rng.uniform(-jitter, jitter))
            nxt = (float(legs[(i + 1) % len(legs)]["to"][0]), float(legs[(i + 1) % len(legs)]["to"][1]))
            h_next = (
                heading + shortest_angle_delta(heading, self._heading(pos, nxt))
                if distance(pos, nxt) > 1e-9
                else heading
            )
            if dwell > 0.0:
                segments.append(_WalkSegment(t, t + dwell, False, pos, pos, heading, h_next, walked))
                t += dwell
            heading = h_next
            i += 1
        self.segments = segments
        self.starts = [s.t0 for s in segments]

    @staticmethod
    def _heading(a: tuple[float, float], b: Any) -> float:
        return math.atan2(float(b[1]) - a[1], float(b[0]) - a[0])

    def sample(self, t: float) -> tuple[tuple[float, float, float], float, bool]:
        """Return ((x, y, z), yaw_rad, moving) at time t."""
        i = max(0, bisect.bisect_right(self.starts, t) - 1)
        seg = self.segments[i]
        span = seg.t1 - seg.t0
        u = 0.0 if span <= 0 else min(1.0, max(0.0, (t - seg.t0) / span))
        if seg.moving:
            x = seg.p0[0] + (seg.p1[0] - seg.p0[0]) * u
            y = seg.p0[1] + (seg.p1[1] - seg.p0[1]) * u
            walked = seg.walked0 + distance(seg.p0, seg.p1) * u
            fade = min(1.0, (t - seg.t0) / 0.3, (seg.t1 - t) / 0.3)
            z = WALK_BOB_M * max(0.0, fade) * math.sin(math.pi * walked / WALK_STRIDE_M) ** 2
            return (x, y, z), seg.h0, True
        turn_start = seg.t1 - min(TURN_IN_PLACE_S, span)
        v = 0.0 if t <= turn_start else smoothstep((t - turn_start) / max(seg.t1 - turn_start, 1e-9))
        return (seg.p0[0], seg.p0[1], 0.0), seg.h0 + (seg.h1 - seg.h0) * v, False


class DriveTimeline:
    """Rest-to-rest drive along a smooth path with a trapezoidal speed profile."""

    def __init__(self, motion: dict[str, Any]) -> None:
        self.path = ArcLengthPath(motion["waypoints"])
        self.start_s = float(motion["start_s"])
        self.v_max = float(motion["v_max_mps"])
        self.accel = float(motion["accel_mps2"])
        self.duration, _, _ = trapezoid_profile(self.path.length, self.v_max, self.accel)

    @property
    def stop_s(self) -> float:
        return self.start_s + self.duration

    def sample(self, t: float) -> tuple[tuple[float, float, float], float]:
        s = trapezoid_distance(t - self.start_s, self.path.length, self.v_max, self.accel)
        p = self.path.position_at(s)
        return (p[0], p[1], 0.0), self.path.heading_at(s)


def _actor_frames(
    actor: Actor, frames: list[tuple[int, float]], duration_s: float, seed: int
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    motion = dict(actor.motion)
    kind = motion["type"]
    out: list[dict[str, Any]] = []
    info: dict[str, Any] = {"motion_type": kind}
    yaw_prev: float | None = None

    def emit(frame: int, t: float, pos: tuple[float, float, float], yaw: float) -> None:
        nonlocal yaw_prev
        yaw = yaw if yaw_prev is None else unwrap_angle(yaw_prev, yaw)
        yaw_prev = yaw
        out.append({"frame": frame, "t": r6(t), "position": r6v(pos), "yaw_rad": r6(yaw)})

    if kind == "static":
        yaw = math.radians(float(motion["heading_deg"]))
        x, y = motion["position"]
        for frame, t in frames:
            emit(frame, t, (x, y, 0.0), yaw)
    elif kind == "walk":
        timeline = WalkTimeline(motion, duration_s, rng_for(seed, actor.object_id))
        info["dwell_schedule_s"] = [
            [r6(s.t0), r6(s.t1)] for s in timeline.segments if not s.moving and s.t0 < duration_s
        ]
        for frame, t in frames:
            pos, yaw, _ = timeline.sample(t)
            emit(frame, t, pos, yaw)
    else:
        drive = DriveTimeline(motion)
        info.update(
            {
                "path_length_m": r6(drive.path.length),
                "drive_start_s": r6(drive.start_s),
                "drive_stop_s": r6(drive.stop_s),
            }
        )
        if drive.stop_s > duration_s:
            raise ValueError(f"{actor.object_id}: the drive ends at {drive.stop_s:.2f}s, after the video")
        for frame, t in frames:
            pos, yaw = drive.sample(t)
            emit(frame, t, pos, yaw)
    return out, info


# ------------------------------------------------------------------------------ camera


def _camera_frames(scenario: Scenario, frames: list[tuple[int, float]]) -> list[dict[str, Any]]:
    cam = scenario.camera
    times = [k.t for k in cam.keys]
    pos_spline = TimedSpline(times, [k.position for k in cam.keys], cam.end_velocity_scale)
    tgt_spline = TimedSpline(times, [k.target for k in cam.keys], cam.end_velocity_scale)
    out: list[dict[str, Any]] = []
    prev_q: tuple[float, float, float, float] | None = None
    for frame, t in frames:
        pos = pos_spline.sample(t)
        tgt = tgt_spline.sample(t)
        q = continuous_quaternion(matrix_to_quaternion(look_at_matrix(pos, tgt)), prev_q)
        prev_q = q
        shot = next(s for s in cam.shots if s.start_s <= t < s.end_s or (t >= s.end_s == scenario.duration_s))
        out.append(
            {
                "frame": frame,
                "t": r6(t),
                "position": r6v(pos),
                "target": r6v(tgt),
                "rotation_quaternion_wxyz": r6v(q),
                "shot_id": shot.shot_id,
            }
        )
    return out


# ----------------------------------------------------------------------------- scenery


def _scenery(scenario: Scenario) -> dict[str, Any]:
    spec = scenario.scenery.get("trees")
    trees: list[dict[str, Any]] = []
    if spec:
        rng = rng_for(scenario.seed, "scenery.trees")
        keep_clear = [tuple(float(v) for v in r) for r in spec.get("keep_clear_rects", [])]
        r_min, r_max = float(spec["ring_min_m"]), float(spec["ring_max_m"])
        attempts = 0
        while len(trees) < int(spec["count"]) and attempts < 10_000:
            attempts += 1
            angle = rng.uniform(0.0, 2.0 * math.pi)
            radius = rng.uniform(r_min, r_max)
            x, y = radius * math.cos(angle), radius * math.sin(angle)
            height = rng.uniform(float(spec["height_min_m"]), float(spec["height_max_m"]))
            if any(x0 <= x <= x1 and y0 <= y <= y1 for x0, y0, x1, y1 in keep_clear):
                continue
            if any(math.hypot(x - t["position"][0], y - t["position"][1]) < 4.0 for t in trees):
                continue
            trees.append(
                {"position": r6v((x, y, 0.0)), "height_m": r6(height), "crown_radius_m": r6(height * 0.32)}
            )
    return {"trees": trees}


# -------------------------------------------------------------------------------- plan


def plan_frames(scenario: Scenario, profile: RenderProfile) -> list[tuple[int, float]]:
    count = profile.frame_count(scenario.duration_s)
    return [(scenario.frame_start + i, i / profile.fps) for i in range(count)]


def build_plan(scenario: Scenario, profile_name: str) -> dict[str, Any]:
    profile = scenario.profile(profile_name)
    frames = plan_frames(scenario, profile)
    actors = []
    for actor in scenario.actors:
        actor_frames, info = _actor_frames(actor, frames, scenario.duration_s, scenario.seed)
        actors.append(
            {
                "object_id": actor.object_id,
                "class": actor.object_class,
                "subclass": actor.subclass,
                "label": actor.label,
                "model": actor.model,
                "dimensions_m": r6v(actor.dimensions_m),
                "motion": info,
                "frames": actor_frames,
            }
        )
    plan: dict[str, Any] = {
        "plan_format": PLAN_FORMAT,
        "script_version": SCRIPT_VERSION,
        "dataset_id": scenario.dataset_id,
        "mission_id": scenario.mission_id,
        "scenario_id": scenario.scenario_id,
        "scenario_title": scenario.title,
        "scenario_description": scenario.description,
        "scenario_file": scenario.source_path.rsplit("/", 1)[-1] if scenario.source_path else "",
        "scenario_sha256": scenario.source_sha256,
        "seed": scenario.seed,
        "profile": {
            "name": profile.name,
            "width": profile.width,
            "height": profile.height,
            "fps": profile.fps,
            "eevee_samples": profile.eevee_samples,
            "x264_crf": profile.x264_crf,
            "x264_preset": profile.x264_preset,
        },
        "color_management": dict(scenario.color_management),
        "duration_s": scenario.duration_s,
        "frame_start": frames[0][0],
        "frame_end": frames[-1][0],
        "frame_count": len(frames),
        "coordinate_system": dict(scenario.coordinate_system),
        "moving_speed_mps": scenario.moving_speed_mps,
        "expected_outcome": dict(scenario.expected_outcome),
        "site": dict(scenario.site),
        "zones": [z.as_dict() for z in scenario.zones],
        "areas": [a.as_dict() for a in scenario.areas],
        "camera": {
            "intrinsics": {
                "lens_mm": scenario.camera.lens_mm,
                "sensor_width_mm": scenario.camera.sensor_width_mm,
                "sensor_fit": "HORIZONTAL",
                "clip_start_m": scenario.camera.clip_start_m,
                "clip_end_m": scenario.camera.clip_end_m,
            },
            "min_altitude_m": scenario.camera.min_altitude_m,
            "end_velocity_scale": scenario.camera.end_velocity_scale,
            "shots": [
                {"id": s.shot_id, "start_s": s.start_s, "end_s": s.end_s, "description": s.description}
                for s in scenario.camera.shots
            ],
            "frames": _camera_frames(scenario, frames),
        },
        "actors": actors,
        "scenery": _scenery(scenario),
    }
    plan["plan_sha256"] = plan_sha256(plan)
    return plan


def plan_sha256(plan: dict[str, Any]) -> str:
    """Hash of the plan's content, excluding the hash field itself."""
    return json_sha256({k: v for k, v in plan.items() if k != "plan_sha256"})
