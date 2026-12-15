"""SYN-001 scenario file and the deterministic scene plan built from it."""

from __future__ import annotations

import copy
import dataclasses
import itertools
import math

import pytest
from aegis_synth.geometry import distance, quaternion_angle_deg
from aegis_synth.outputs import canonical_json
from aegis_synth.planner import build_plan, frame_at_time, frame_time, plan_sha256
from aegis_synth.projection import box_from_points, project_point
from aegis_synth.scenario import ScenarioError, parse_scenario
from synth_helpers import box_corners, intrinsics_for


def test_scenario_identity_and_profiles(scenario):
    assert scenario.dataset_id == "SYN-001"
    assert scenario.scenario_id == "NORMAL_WAREHOUSE_PATROL"
    assert scenario.mission_id != "AEGIS-SYN-001"  # distinct from the text-only fleet mission
    full, preview = scenario.profile("full"), scenario.profile("preview")
    assert (full.width, full.height, full.fps, full.frame_count(scenario.duration_s)) == (1920, 1080, 30, 900)
    assert (preview.width, preview.height, preview.fps, preview.frame_count(scenario.duration_s)) == (
        960,
        540,
        15,
        450,
    )
    assert {z.region_id for z in scenario.zones} == {"ZONE-A", "ZONE-B", "ZONE-C", "ZONE-D"}
    assert [z.region_id for z in scenario.zones if z.restricted] == ["ZONE-D"]
    assert len([a for a in scenario.areas if a.kind == "parking_space"]) in range(6, 9)
    assert scenario.coordinate_system["geographic"] is False
    assert scenario.expected_outcome == {
        **scenario.expected_outcome,
        "incident_count": 0,
        "security_violations": 0,
        "false_positive_test": True,
    }


def test_scenario_rejects_geographic_coordinates_and_bad_shots(scenario):
    raw = copy.deepcopy(dict(scenario.raw))
    raw["coordinate_system"]["geographic"] = True
    with pytest.raises(ScenarioError, match="not GPS"):
        parse_scenario(raw)
    raw = copy.deepcopy(dict(scenario.raw))
    raw["camera"]["shots"][2]["start_s"] = 11.0
    with pytest.raises(ScenarioError, match="gap or overlap"):
        parse_scenario(raw)
    raw = copy.deepcopy(dict(scenario.raw))
    raw["actors"][1]["id"] = raw["actors"][0]["id"]
    with pytest.raises(ScenarioError, match="duplicate actor"):
        parse_scenario(raw)


def test_frames_and_timestamps(full_plan, preview_plan):
    for plan, fps, count in ((full_plan, 30, 900), (preview_plan, 15, 450)):
        assert (plan["frame_start"], plan["frame_end"], plan["frame_count"]) == (1, count, count)
        cams = plan["camera"]["frames"]
        assert [c["frame"] for c in cams] == list(range(1, count + 1))
        assert all(c["t"] == pytest.approx((c["frame"] - 1) / fps, abs=1e-6) for c in cams)
        assert count / fps == 30.0
    assert frame_time(901, 30) == 30.0 and frame_at_time(15.0, 30) == 451


def test_plan_is_byte_identical_for_the_same_seed(scenario, full_plan):
    again = build_plan(scenario, "full")
    assert canonical_json(again) == canonical_json(full_plan)
    assert again["plan_sha256"] == plan_sha256(full_plan)


def test_a_different_seed_changes_only_the_randomised_parts(scenario, full_plan):
    other = build_plan(dataclasses.replace(scenario, seed=scenario.seed + 1), "full")
    assert other["plan_sha256"] != full_plan["plan_sha256"]
    assert other["camera"]["frames"] == full_plan["camera"]["frames"]
    by_id = {a["object_id"]: a for a in other["actors"]}
    for actor in full_plan["actors"]:
        same = by_id[actor["object_id"]]["frames"] == actor["frames"]
        assert same == (actor["motion"]["motion_type"] != "walk")  # only walk dwell times are jittered


def test_camera_is_one_continuous_smooth_shot(full_plan):
    cams = full_plan["camera"]["frames"]
    fps = full_plan["profile"]["fps"]
    speeds = [distance(a["position"], b["position"]) * fps for a, b in itertools.pairwise(cams)]
    turns = [
        quaternion_angle_deg(a["rotation_quaternion_wxyz"], b["rotation_quaternion_wxyz"])
        for a, b in itertools.pairwise(cams)
    ]
    assert max(speeds) < 20.0  # m/s: plausible for a patrol drone, no jump cuts
    assert max(turns) < 1.0  # degrees per frame
    accels = [abs(b - a) * fps for a, b in itertools.pairwise(speeds)]
    assert max(accels) < 10.0  # m/s^2: no velocity discontinuities
    assert min(c["position"][2] for c in cams) >= full_plan["camera"]["min_altitude_m"]
    assert speeds[0] < 0.5  # eased start from a hover
    assert speeds[-1] < 10.0  # still drifting back at the end, not braking


def test_six_five_second_shots_in_order(full_plan):
    shots = full_plan["camera"]["shots"]
    assert [(s["start_s"], s["end_s"]) for s in shots] == [(i * 5.0, i * 5.0 + 5.0) for i in range(6)]
    per_frame = [c["shot_id"] for c in full_plan["camera"]["frames"]]
    assert per_frame[0] == shots[0]["id"] and per_frame[-1] == shots[-1]["id"]
    assert per_frame.count(shots[3]["id"]) == 150


def _visible_ids(plan, frame):
    intr = intrinsics_for(plan)
    cam = plan["camera"]["frames"][frame - 1]
    seen = set()
    for actor in plan["actors"]:
        fr = actor["frames"][frame - 1]
        pts = [
            project_point(p, cam["position"], cam["rotation_quaternion_wxyz"], intr)
            for p in box_corners(fr["position"], fr["yaw_rad"], actor["dimensions_m"])
        ]
        if box_from_points(pts, intr.clip_start_m).bbox is not None:
            seen.add(actor["object_id"])
    return seen


def test_shots_frame_their_subjects(full_plan):
    every = {a["object_id"] for a in full_plan["actors"]}
    assert _visible_ids(full_plan, 1) == every  # establishing view shows the whole site
    assert {"W-01", "W-02", "V-01"} <= _visible_ids(full_plan, frame_at_time(13.0, 30))  # loading pass
    assert _visible_ids(full_plan, frame_at_time(19.0, 30)) == every  # observe
    assert _visible_ids(full_plan, 900) == every  # pull back


def _actor(plan, oid):
    return next(a for a in plan["actors"] if a["object_id"] == oid)


def test_actors_never_enter_restricted_storage(scenario, full_plan):
    restricted = [z for z in scenario.zones if z.restricted]
    for actor in full_plan["actors"]:
        assert not any(z.contains(*f["position"][:2]) for z in restricted for f in actor["frames"])


def test_workers_stay_in_the_loading_area(scenario, full_plan):
    zone_b = next(z for z in scenario.zones if z.region_id == "ZONE-B")
    for oid in ("W-01", "W-02"):
        assert all(zone_b.contains(*f["position"][:2]) for f in _actor(full_plan, oid)["frames"])


def test_car_enters_through_the_gate_and_parks_in_p04(scenario, full_plan):
    car = _actor(full_plan, "V-02")
    site = next(a for a in scenario.areas if a.kind == "site_boundary")
    p04 = next(a for a in scenario.areas if a.region_id == "P-04")
    frames = car["frames"]
    assert not site.contains(*frames[0]["position"][:2])
    assert site.contains(*frames[-1]["position"][:2])
    crossing = next(f for f in frames if site.contains(*f["position"][:2]))
    assert -5.0 < crossing["position"][0] < 5.0  # through the main gate opening
    stop = car["motion"]["drive_stop_s"]
    assert 10.0 < stop < 20.0
    parked = [f for f in frames if f["t"] >= stop]
    assert parked and all(p04.contains(*f["position"][:2]) for f in parked)
    assert {tuple(f["position"]) for f in parked} == {tuple(parked[0]["position"])}
    assert math.degrees(parked[0]["yaw_rad"]) % 360 == pytest.approx(90.0, abs=3.0)  # nose north


def test_van_is_docked_at_bay_1_for_the_whole_video(scenario, full_plan):
    van = _actor(full_plan, "V-01")
    stand = next(a for a in scenario.areas if a.region_id == "BAY-1-STAND")
    assert {tuple(f["position"]) for f in van["frames"]} == {(-12.0, -16.0, 0.0)}
    assert stand.contains(-12.0, -16.0)


def test_walkers_move_at_walking_speed_and_turn_smoothly(full_plan):
    fps = full_plan["profile"]["fps"]
    for oid in ("W-01", "W-02"):
        frames = _actor(full_plan, oid)["frames"]
        speeds = [
            math.dist(a["position"][:2], b["position"][:2]) * fps for a, b in itertools.pairwise(frames)
        ]
        yaw_steps = [abs(b["yaw_rad"] - a["yaw_rad"]) for a, b in itertools.pairwise(frames)]
        assert max(speeds) < 1.6 and max(speeds) > 0.9
        assert max(yaw_steps) < math.radians(15)  # turns happen in place over several frames


def test_trees_are_seeded_and_off_the_access_road(full_plan):
    trees = full_plan["scenery"]["trees"]
    assert len(trees) == 46
    assert not any(-9 <= t["position"][0] <= 9 and t["position"][1] <= -40 for t in trees)
