"""Scenario files: load, check and expose a synthetic-video scenario.

A scenario is a YAML file (``blender/scenarios/*.yaml``). Loading it needs PyYAML, which is
imported lazily so the rest of the package stays importable inside Blender's Python.
:func:`parse_scenario` works on an already-loaded mapping and has no dependencies.
"""

from __future__ import annotations

import dataclasses
import hashlib
import itertools
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .zones import Region, region_from_dict

SCENARIO_FORMAT = "aegis-synth-scenario/1"
ID_PATTERN = re.compile(r"^[A-Z][A-Z0-9_-]{1,39}$")
OBJECT_CLASSES = ("person", "vehicle")
MOTION_TYPES = ("static", "walk", "drive")


class ScenarioError(ValueError):
    """The scenario file is malformed or inconsistent."""


@dataclass(frozen=True)
class RenderProfile:
    name: str
    width: int
    height: int
    fps: int
    eevee_samples: int
    x264_crf: int
    x264_preset: str

    def frame_count(self, duration_s: float) -> int:
        return round(duration_s * self.fps)


@dataclass(frozen=True)
class Shot:
    shot_id: str
    start_s: float
    end_s: float
    description: str


@dataclass(frozen=True)
class CameraKey:
    t: float
    position: tuple[float, float, float]
    target: tuple[float, float, float]


@dataclass(frozen=True)
class CameraSpec:
    lens_mm: float
    sensor_width_mm: float
    clip_start_m: float
    clip_end_m: float
    min_altitude_m: float
    end_velocity_scale: float
    shots: tuple[Shot, ...]
    keys: tuple[CameraKey, ...]


@dataclass(frozen=True)
class Actor:
    object_id: str
    object_class: str
    subclass: str
    label: str
    model: str
    dimensions_m: tuple[float, float, float]  # length (local x), width (local y), height
    motion: Mapping[str, Any]


@dataclass(frozen=True)
class Scenario:
    dataset_id: str
    mission_id: str
    scenario_id: str
    title: str
    description: str
    seed: int
    duration_s: float
    frame_start: int
    coordinate_system: Mapping[str, Any]
    color_management: Mapping[str, Any]
    profiles: Mapping[str, RenderProfile]
    site: Mapping[str, Any]
    zones: tuple[Region, ...]
    areas: tuple[Region, ...]
    camera: CameraSpec
    actors: tuple[Actor, ...]
    scenery: Mapping[str, Any]
    moving_speed_mps: float
    expected_outcome: Mapping[str, Any]
    source_sha256: str = ""
    source_path: str = ""
    raw: Mapping[str, Any] = field(default_factory=dict, repr=False)

    def profile(self, name: str) -> RenderProfile:
        try:
            return self.profiles[name]
        except KeyError:
            raise ScenarioError(
                f"unknown render profile {name!r}; available: {', '.join(sorted(self.profiles))}"
            ) from None

    def actor(self, object_id: str) -> Actor:
        for actor in self.actors:
            if actor.object_id == object_id:
                return actor
        raise KeyError(object_id)


def _require(raw: Mapping[str, Any], key: str, where: str) -> Any:
    if key not in raw:
        raise ScenarioError(f"{where}: missing required key {key!r}")
    return raw[key]


def _vec(value: Any, n: int, where: str) -> tuple[float, ...]:
    if not isinstance(value, list | tuple) or len(value) != n:
        raise ScenarioError(f"{where}: expected a list of {n} numbers, got {value!r}")
    try:
        out = tuple(float(v) for v in value)
    except (TypeError, ValueError):
        raise ScenarioError(f"{where}: expected numbers, got {value!r}") from None
    if not all(math.isfinite(v) for v in out):
        raise ScenarioError(f"{where}: numbers must be finite")
    return out


def _check_id(value: Any, where: str) -> str:
    text = str(value)
    if not ID_PATTERN.match(text):
        raise ScenarioError(f"{where}: id {text!r} must match {ID_PATTERN.pattern}")
    return text


def _unique(ids: list[str], what: str) -> None:
    seen: set[str] = set()
    for i in ids:
        if i in seen:
            raise ScenarioError(f"duplicate {what} id {i!r}")
        seen.add(i)


def _parse_profiles(raw: Mapping[str, Any], duration_s: float) -> dict[str, RenderProfile]:
    profiles: dict[str, RenderProfile] = {}
    for name, spec in raw.items():
        where = f"render_profiles.{name}"
        prof = RenderProfile(
            name=str(name),
            width=int(_require(spec, "width", where)),
            height=int(_require(spec, "height", where)),
            fps=int(_require(spec, "fps", where)),
            eevee_samples=int(_require(spec, "eevee_samples", where)),
            x264_crf=int(_require(spec, "x264_crf", where)),
            x264_preset=str(_require(spec, "x264_preset", where)),
        )
        if prof.width <= 0 or prof.height <= 0 or prof.width % 2 or prof.height % 2:
            raise ScenarioError(f"{where}: width and height must be positive and even (yuv420p)")
        if prof.fps <= 0 or prof.eevee_samples <= 0:
            raise ScenarioError(f"{where}: fps and samples must be positive")
        if abs(duration_s * prof.fps - round(duration_s * prof.fps)) > 1e-9:
            raise ScenarioError(f"{where}: duration x fps must be a whole number of frames")
        profiles[prof.name] = prof
    if not profiles:
        raise ScenarioError("render_profiles: at least one profile is required")
    return profiles


def _parse_camera(raw: Mapping[str, Any], duration_s: float) -> CameraSpec:
    shots = tuple(
        Shot(
            shot_id=_check_id(_require(s, "id", "camera.shots"), "camera.shots"),
            start_s=float(_require(s, "start_s", "camera.shots")),
            end_s=float(_require(s, "end_s", "camera.shots")),
            description=str(s.get("description", "")),
        )
        for s in _require(raw, "shots", "camera")
    )
    _unique([s.shot_id for s in shots], "shot")
    if not shots or shots[0].start_s != 0.0 or shots[-1].end_s != duration_s:
        raise ScenarioError("camera.shots must start at 0 and end at duration_s")
    for a, b in itertools.pairwise(shots):
        if a.end_s != b.start_s:
            raise ScenarioError(f"camera.shots: gap or overlap between {a.shot_id} and {b.shot_id}")
    for s in shots:
        if s.end_s <= s.start_s:
            raise ScenarioError(f"camera.shots: {s.shot_id} has no duration")
    keys = tuple(
        CameraKey(
            t=float(_require(k, "t", "camera.keys")),
            position=_vec(_require(k, "position", "camera.keys"), 3, "camera.keys.position"),  # type: ignore[arg-type]
            target=_vec(_require(k, "target", "camera.keys"), 3, "camera.keys.target"),  # type: ignore[arg-type]
        )
        for k in _require(raw, "keys", "camera")
    )
    if len(keys) < 2 or keys[0].t != 0.0 or keys[-1].t != duration_s:
        raise ScenarioError("camera.keys must start at t=0 and end at t=duration_s")
    if any(b.t <= a.t for a, b in itertools.pairwise(keys)):
        raise ScenarioError("camera.keys times must be strictly increasing")
    spec = CameraSpec(
        lens_mm=float(_require(raw, "lens_mm", "camera")),
        sensor_width_mm=float(_require(raw, "sensor_width_mm", "camera")),
        clip_start_m=float(_require(raw, "clip_start_m", "camera")),
        clip_end_m=float(_require(raw, "clip_end_m", "camera")),
        min_altitude_m=float(raw.get("min_altitude_m", 10.0)),
        end_velocity_scale=float(raw.get("end_velocity_scale", 0.0)),
        shots=shots,
        keys=keys,
    )
    if spec.lens_mm <= 0 or spec.sensor_width_mm <= 0 or not 0 < spec.clip_start_m < spec.clip_end_m:
        raise ScenarioError("camera: lens, sensor and clip range must be positive and ordered")
    return spec


def _parse_motion(raw: Mapping[str, Any], where: str) -> dict[str, Any]:
    kind = str(_require(raw, "type", where))
    if kind not in MOTION_TYPES:
        raise ScenarioError(f"{where}: motion type {kind!r} not in {MOTION_TYPES}")
    motion: dict[str, Any] = {"type": kind}
    if kind == "static":
        motion["position"] = _vec(_require(raw, "position", where), 2, f"{where}.position")
        motion["heading_deg"] = float(_require(raw, "heading_deg", where))
    elif kind == "walk":
        motion["start"] = _vec(_require(raw, "start", where), 2, f"{where}.start")
        motion["speed_mps"] = float(_require(raw, "speed_mps", where))
        motion["dwell_jitter_s"] = float(raw.get("dwell_jitter_s", 0.0))
        legs = []
        for i, leg in enumerate(_require(raw, "legs", where)):
            legs.append(
                {
                    "to": _vec(_require(leg, "to", f"{where}.legs[{i}]"), 2, f"{where}.legs[{i}].to"),
                    "dwell_s": float(leg.get("dwell_s", 0.0)),
                }
            )
        if not legs:
            raise ScenarioError(f"{where}: a walk needs at least one leg")
        if motion["speed_mps"] <= 0 or not 0 <= motion["dwell_jitter_s"] < 5:
            raise ScenarioError(f"{where}: speed must be > 0 and jitter in [0, 5) s")
        motion["legs"] = legs
    else:
        motion["waypoints"] = [_vec(p, 2, f"{where}.waypoints") for p in _require(raw, "waypoints", where)]
        motion["start_s"] = float(_require(raw, "start_s", where))
        motion["v_max_mps"] = float(_require(raw, "v_max_mps", where))
        motion["accel_mps2"] = float(_require(raw, "accel_mps2", where))
        if len(motion["waypoints"]) < 2 or motion["v_max_mps"] <= 0 or motion["accel_mps2"] <= 0:
            raise ScenarioError(f"{where}: a drive needs 2+ waypoints and positive speed/accel")
    return motion


def parse_scenario(raw: Mapping[str, Any]) -> Scenario:
    if raw.get("format") != SCENARIO_FORMAT:
        raise ScenarioError(f"format must be {SCENARIO_FORMAT!r}")
    duration_s = float(_require(raw, "duration_s", "scenario"))
    if duration_s <= 0:
        raise ScenarioError("duration_s must be positive")
    coords = dict(_require(raw, "coordinate_system", "scenario"))
    if coords.get("geographic") is not False:
        raise ScenarioError(
            "coordinate_system.geographic must be false: scene coordinates are local, not GPS"
        )
    zones = tuple(region_from_dict(z) for z in _require(raw, "zones", "scenario"))
    areas = tuple(region_from_dict(a) for a in raw.get("areas", []))
    for region in (*zones, *areas):
        _check_id(region.region_id, "zones/areas")
    _unique([r.region_id for r in (*zones, *areas)], "zone/area")
    actors = []
    for i, a in enumerate(_require(raw, "actors", "scenario")):
        where = f"actors[{i}]"
        cls = str(_require(a, "class", where))
        if cls not in OBJECT_CLASSES:
            raise ScenarioError(f"{where}: class {cls!r} not in {OBJECT_CLASSES}")
        actors.append(
            Actor(
                object_id=_check_id(_require(a, "id", where), where),
                object_class=cls,
                subclass=str(_require(a, "subclass", where)),
                label=str(a.get("label", "")),
                model=str(_require(a, "model", where)),
                dimensions_m=_vec(_require(a, "dimensions_m", where), 3, f"{where}.dimensions_m"),  # type: ignore[arg-type]
                motion=_parse_motion(_require(a, "motion", where), f"{where}.motion"),
            )
        )
    _unique([a.object_id for a in actors], "actor")
    expected = dict(_require(raw, "expected_outcome", "scenario"))
    for key in ("incident_count", "security_violations", "false_positive_test"):
        _require(expected, key, "expected_outcome")
    seed = raw.get("seed")
    if not isinstance(seed, int) or isinstance(seed, bool) or seed < 0:
        raise ScenarioError("seed must be a non-negative integer")
    return Scenario(
        dataset_id=_check_id(_require(raw, "dataset_id", "scenario"), "dataset_id"),
        mission_id=_check_id(_require(raw, "mission_id", "scenario"), "mission_id"),
        scenario_id=_check_id(_require(raw, "scenario_id", "scenario"), "scenario_id"),
        title=str(raw.get("title", "")),
        description=str(raw.get("description", "")).strip(),
        seed=seed,
        duration_s=duration_s,
        frame_start=int(raw.get("frame_start", 1)),
        coordinate_system=coords,
        color_management=dict(raw.get("color_management", {})),
        profiles=_parse_profiles(_require(raw, "render_profiles", "scenario"), duration_s),
        site=dict(_require(raw, "site", "scenario")),
        zones=zones,
        areas=areas,
        camera=_parse_camera(_require(raw, "camera", "scenario"), duration_s),
        actors=tuple(actors),
        scenery=dict(raw.get("scenery", {})),
        moving_speed_mps=float(raw.get("moving_speed_mps", 0.15)),
        expected_outcome=expected,
        raw=raw,
    )


def load_scenario(path: str | Path) -> Scenario:
    import yaml  # type: ignore[import-untyped]  # lazy: not available inside Blender's Python

    source = Path(path)
    data = source.read_bytes()
    raw = yaml.safe_load(data.decode("utf-8"))
    if not isinstance(raw, dict):
        raise ScenarioError(f"{source}: top level must be a mapping")
    return dataclasses.replace(
        parse_scenario(raw),
        source_sha256=hashlib.sha256(data).hexdigest(),
        source_path=source.as_posix(),
    )
