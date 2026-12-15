"""Curve, rotation and projection maths of the synthetic-video generator."""

from __future__ import annotations

import itertools
import math

import pytest
from aegis_synth.geometry import (
    ArcLengthPath,
    TimedSpline,
    continuous_quaternion,
    look_at_matrix,
    mat_vec,
    matrix_to_quaternion,
    quaternion_angle_deg,
    quaternion_to_matrix,
    trapezoid_distance,
    trapezoid_profile,
    unwrap_angle,
    wrap_degrees,
)
from aegis_synth.projection import (
    CameraIntrinsics,
    Projected,
    blender_view_to_image,
    box_from_points,
    project_point,
)

INTR = CameraIntrinsics(
    lens_mm=24.0, sensor_width_mm=36.0, width_px=1920, height_px=1080, clip_start_m=0.5, clip_end_m=1500.0
)


def _look(pos, target):
    return matrix_to_quaternion(look_at_matrix(pos, target))


def test_look_at_points_the_camera_minus_z_at_the_target_without_roll():
    pos, target = (10.0, -20.0, 30.0), (0.0, 5.0, 0.0)
    rot = quaternion_to_matrix(_look(pos, target))
    forward = mat_vec(rot, (0.0, 0.0, -1.0))
    expected = [t - p for t, p in zip(target, pos, strict=True)]
    norm = math.sqrt(sum(e * e for e in expected))
    assert forward == pytest.approx([e / norm for e in expected], abs=1e-9)
    right = mat_vec(rot, (1.0, 0.0, 0.0))
    assert right[2] == pytest.approx(0.0, abs=1e-12)  # no roll: camera X stays horizontal
    assert mat_vec(rot, (0.0, 1.0, 0.0))[2] > 0  # camera up points skywards


def test_look_straight_down_is_rejected_because_roll_is_undefined():
    with pytest.raises(ValueError):
        look_at_matrix((0.0, 0.0, 10.0), (0.0, 0.0, 0.0))


def test_quaternion_round_trip_and_hemisphere_continuity():
    q = _look((3.0, -40.0, 25.0), (1.0, 2.0, 0.0))
    back = matrix_to_quaternion(quaternion_to_matrix(q))
    assert back == pytest.approx(q, abs=1e-12)
    flipped = tuple(-c for c in q)
    assert continuous_quaternion(flipped, q) == pytest.approx(q)
    assert quaternion_angle_deg(q, flipped) == pytest.approx(0.0, abs=1e-6)


def test_angles_wrap_and_unwrap():
    assert wrap_degrees(-90.0) == 270.0
    assert wrap_degrees(360.0) == 0.0
    assert unwrap_angle(math.radians(350), math.radians(10)) == pytest.approx(math.radians(370))


def test_timed_spline_hits_keys_eases_ends_and_is_c1():
    spline = TimedSpline([0.0, 5.0, 10.0, 15.0], [(0, 0, 50), (40, 10, 40), (60, 50, 30), (80, 40, 60)])
    for t, p in zip(spline.times, spline.points, strict=True):
        assert spline.sample(t) == pytest.approx(p)
    h = 1e-4
    start_speed = math.dist(spline.sample(0.0), spline.sample(h)) / h
    assert start_speed < 1e-2  # eased start
    for knot in (5.0, 10.0):  # velocity continuous across keys
        before = [
            (b - a) / h for a, b in zip(spline.sample(knot - 2 * h), spline.sample(knot - h), strict=True)
        ]
        after = [
            (b - a) / h for a, b in zip(spline.sample(knot + h), spline.sample(knot + 2 * h), strict=True)
        ]
        assert after == pytest.approx(before, abs=1e-2)
    end_speed = math.dist(spline.sample(15.0 - h), spline.sample(15.0)) / h
    assert end_speed < 1e-2  # eased end by default
    drifting = TimedSpline(spline.times, spline.points, end_velocity_scale=0.5)
    end_speed = math.dist(drifting.sample(15.0 - h), drifting.sample(15.0)) / h
    assert end_speed == pytest.approx(0.5 * math.dist(spline.points[-1], spline.points[-2]) / 5.0, rel=1e-3)


def test_arc_length_path_endpoints_length_and_heading():
    path = ArcLengthPath([(0.0, 0.0), (10.0, 0.0), (10.0, 10.0)])
    assert path.position_at(0.0) == pytest.approx((0.0, 0.0))
    assert path.position_at(path.length) == pytest.approx((10.0, 10.0))
    assert 18.0 < path.length < 22.0
    assert path.heading_at(0.5) == pytest.approx(0.0, abs=0.15)  # starts heading east
    assert path.heading_at(path.length) == pytest.approx(math.pi / 2, abs=0.15)
    with pytest.raises(ValueError):
        ArcLengthPath([(1.0, 1.0), (1.0, 1.0)])


@pytest.mark.parametrize(("total", "v_max", "accel"), [(70.0, 6.0, 1.6), (4.0, 6.0, 1.6)])
def test_trapezoid_profile_is_rest_to_rest_and_monotonic(total, v_max, accel):
    duration, peak, _ = trapezoid_profile(total, v_max, accel)
    assert peak <= v_max + 1e-12
    samples = [trapezoid_distance(duration * k / 200, total, v_max, accel) for k in range(201)]
    assert samples[0] == 0.0 and samples[-1] == pytest.approx(total)
    assert all(b >= a for a, b in itertools.pairwise(samples))
    assert trapezoid_distance(duration + 5, total, v_max, accel) == total


# ------------------------------------------------------------------------------ projection


def test_the_look_at_target_projects_to_the_image_centre():
    pos, target = (-20.0, -50.0, 30.0), (0.0, -16.0, 0.0)
    p = project_point(target, pos, _look(pos, target), INTR)
    assert (p.x, p.y) == pytest.approx((0.5, 0.5), abs=1e-12)
    assert p.depth == pytest.approx(math.dist(pos, target))


def test_image_convention_is_top_left_origin():
    pos, target = (0.0, -50.0, 30.0), (0.0, 0.0, 0.0)
    q = _look(pos, target)
    above = project_point((0.0, 0.0, 5.0), pos, q, INTR)  # higher in the world
    east = project_point((5.0, 0.0, 0.0), pos, q, INTR)  # camera looks north: east is right
    assert above.y < 0.5
    assert east.x > 0.5


def test_projection_matches_the_pinhole_focal_length_in_pixels():
    pos, q = (0.0, 0.0, 0.0), _look((0.0, 0.0, 0.0), (0.0, 10.0, 0.0))
    p = project_point((1.0, 10.0, 0.0), pos, q, INTR)  # 1 m right at 10 m
    fx = INTR.as_dict()["fx_px"]
    assert (p.x - 0.5) * INTR.width_px == pytest.approx(fx * 1.0 / 10.0)
    assert fx == pytest.approx(1280.0)


def test_points_behind_the_camera_have_no_image_position():
    pos, q = (0.0, 0.0, 0.0), _look((0.0, 0.0, 0.0), (0.0, 10.0, 0.0))
    behind = project_point((0.0, -5.0, 0.0), pos, q, INTR)
    assert behind.depth < 0 and math.isnan(behind.x)


def test_blender_view_conversion_flips_y():
    assert blender_view_to_image(0.25, 0.9, 10.0) == Projected(0.25, pytest.approx(0.1), 10.0)


def test_box_inside_the_image_is_not_truncated():
    pts = [Projected(0.2, 0.3, 10.0), Projected(0.4, 0.6, 10.0)]
    box = box_from_points(pts, 0.5)
    assert box.bbox == (0.2, 0.3, 0.4, 0.6) and not box.truncated and box.points_in_image == 2


def test_box_crossing_the_edge_is_clipped_and_flagged():
    box = box_from_points([Projected(-0.1, 0.3, 10.0), Projected(0.2, 1.2, 10.0)], 0.5)
    assert box.bbox == (0.0, 0.3, 0.2, 1.0) and box.truncated


@pytest.mark.parametrize(
    "pts",
    [
        [Projected(1.2, 0.3, 10.0), Projected(1.5, 0.6, 10.0)],  # entirely right of the frame
        [Projected(float("nan"), float("nan"), -3.0)],  # behind the camera
        [],
    ],
)
def test_box_is_none_when_nothing_is_visible(pts):
    assert box_from_points(pts, 0.5).bbox is None


def test_intrinsics_reject_impossible_values():
    with pytest.raises(ValueError):
        CameraIntrinsics(24.0, 36.0, 1920, 1080, 5.0, 1.0)
