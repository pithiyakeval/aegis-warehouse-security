"""Small, dependency-free vector, rotation and curve maths used by the planner.

Conventions: right-handed, z up. Quaternions are (w, x, y, z). A camera looks down its
local -Z axis with local +Y up, which is Blender's camera convention.
"""

from __future__ import annotations

import bisect
import itertools
import math
from collections.abc import Sequence

Vec = tuple[float, ...]
Vec2 = tuple[float, float]
Vec3 = tuple[float, float, float]
Quat = tuple[float, float, float, float]
Mat3 = tuple[Vec3, Vec3, Vec3]  # rows


def add(a: Sequence[float], b: Sequence[float]) -> Vec:
    return tuple(x + y for x, y in zip(a, b, strict=True))


def sub(a: Sequence[float], b: Sequence[float]) -> Vec:
    return tuple(x - y for x, y in zip(a, b, strict=True))


def scale(a: Sequence[float], k: float) -> Vec:
    return tuple(x * k for x in a)


def dot(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def norm(a: Sequence[float]) -> float:
    return math.sqrt(dot(a, a))


def distance(a: Sequence[float], b: Sequence[float]) -> float:
    return norm(sub(a, b))


def normalize(a: Sequence[float]) -> Vec:
    length = norm(a)
    if length == 0.0:
        raise ValueError("cannot normalise a zero-length vector")
    return scale(a, 1.0 / length)


def cross(a: Sequence[float], b: Sequence[float]) -> Vec3:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def lerp(a: Sequence[float], b: Sequence[float], u: float) -> Vec:
    return tuple(x + (y - x) * u for x, y in zip(a, b, strict=True))


# --------------------------------------------------------------------------- rotations


def look_at_matrix(
    position: Sequence[float], target: Sequence[float], world_up: Sequence[float] = (0.0, 0.0, 1.0)
) -> Mat3:
    """Rotation matrix (rows) whose columns are the camera's local X, Y, Z axes in world space.

    The camera's -Z points at ``target`` and its +Y is as close to ``world_up`` as possible
    (no roll).
    """
    forward = normalize(sub(target, position))
    right_raw = cross(forward, world_up)
    if norm(right_raw) < 1e-9:
        raise ValueError("look direction is parallel to the up vector; roll is undefined")
    right = normalize(right_raw)
    up = cross(right, forward)
    back = scale(forward, -1.0)
    cols = (right, up, back)
    return (
        (cols[0][0], cols[1][0], cols[2][0]),
        (cols[0][1], cols[1][1], cols[2][1]),
        (cols[0][2], cols[1][2], cols[2][2]),
    )


def matrix_to_quaternion(m: Mat3) -> Quat:
    """Convert a proper rotation matrix (rows) to a unit quaternion (w, x, y, z), w >= 0."""
    trace = m[0][0] + m[1][1] + m[2][2]
    if trace > 0.0:
        s = math.sqrt(trace + 1.0) * 2.0
        w = 0.25 * s
        x = (m[2][1] - m[1][2]) / s
        y = (m[0][2] - m[2][0]) / s
        z = (m[1][0] - m[0][1]) / s
    elif m[0][0] > m[1][1] and m[0][0] > m[2][2]:
        s = math.sqrt(1.0 + m[0][0] - m[1][1] - m[2][2]) * 2.0
        w = (m[2][1] - m[1][2]) / s
        x = 0.25 * s
        y = (m[0][1] + m[1][0]) / s
        z = (m[0][2] + m[2][0]) / s
    elif m[1][1] > m[2][2]:
        s = math.sqrt(1.0 + m[1][1] - m[0][0] - m[2][2]) * 2.0
        w = (m[0][2] - m[2][0]) / s
        x = (m[0][1] + m[1][0]) / s
        y = 0.25 * s
        z = (m[1][2] + m[2][1]) / s
    else:
        s = math.sqrt(1.0 + m[2][2] - m[0][0] - m[1][1]) * 2.0
        w = (m[1][0] - m[0][1]) / s
        x = (m[0][2] + m[2][0]) / s
        y = (m[1][2] + m[2][1]) / s
        z = 0.25 * s
    q = normalize((w, x, y, z))
    if q[0] < 0.0:
        q = scale(q, -1.0)
    return (q[0], q[1], q[2], q[3])


def quaternion_to_matrix(q: Sequence[float]) -> Mat3:
    w, x, y, z = normalize(q)
    return (
        (1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)),
        (2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)),
        (2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)),
    )


def mat_vec(m: Mat3, v: Sequence[float]) -> Vec3:
    return (dot(m[0], v), dot(m[1], v), dot(m[2], v))


def mat_t_vec(m: Mat3, v: Sequence[float]) -> Vec3:
    """Transpose(m) @ v: for a rotation matrix, the inverse rotation."""
    return (
        m[0][0] * v[0] + m[1][0] * v[1] + m[2][0] * v[2],
        m[0][1] * v[0] + m[1][1] * v[1] + m[2][1] * v[2],
        m[0][2] * v[0] + m[1][2] * v[1] + m[2][2] * v[2],
    )


def quaternion_angle_deg(a: Sequence[float], b: Sequence[float]) -> float:
    """Smallest rotation angle between two orientations, in degrees."""
    d = abs(dot(normalize(a), normalize(b)))
    return math.degrees(2.0 * math.acos(min(1.0, d)))


def continuous_quaternion(q: Sequence[float], previous: Sequence[float] | None) -> Quat:
    """Flip ``q``'s sign if needed so it lies in the same hemisphere as ``previous``.

    q and -q are the same rotation; keyframing them alternately would make Blender
    interpolate the long way round.
    """
    out = tuple(q)
    if previous is not None and dot(out, previous) < 0.0:
        out = scale(out, -1.0)
    return (out[0], out[1], out[2], out[3])


def wrap_degrees(angle: float) -> float:
    """Wrap to [0, 360)."""
    wrapped = math.fmod(angle, 360.0)
    if wrapped < 0.0:
        wrapped += 360.0
    return 0.0 if wrapped >= 360.0 else wrapped


def shortest_angle_delta(a: float, b: float) -> float:
    """Signed radians to turn from angle a to angle b the short way, in (-pi, pi]."""
    delta = math.fmod(b - a, 2.0 * math.pi)
    if delta > math.pi:
        delta -= 2.0 * math.pi
    elif delta <= -math.pi:
        delta += 2.0 * math.pi
    return delta


def unwrap_angle(previous: float, angle: float) -> float:
    """Return the angle equivalent to ``angle`` that is closest to ``previous``."""
    return previous + shortest_angle_delta(previous, angle)


# ------------------------------------------------------------------------------ curves


def smoothstep(u: float) -> float:
    u = min(1.0, max(0.0, u))
    return u * u * (3.0 - 2.0 * u)


def hermite(
    p0: Sequence[float], p1: Sequence[float], m0: Sequence[float], m1: Sequence[float], u: float, span: float
) -> Vec:
    """Cubic Hermite between p0 and p1 at u in [0, 1]; tangents are per unit time."""
    u2, u3 = u * u, u * u * u
    h00 = 2 * u3 - 3 * u2 + 1
    h10 = u3 - 2 * u2 + u
    h01 = -2 * u3 + 3 * u2
    h11 = u3 - u2
    return tuple(
        h00 * a + h10 * span * ma + h01 * b + h11 * span * mb
        for a, b, ma, mb in zip(p0, p1, m0, m1, strict=True)
    )


class TimedSpline:
    """C1-continuous curve through timed keys (Catmull-Rom tangents, eased ends).

    Tangents at interior keys are the non-uniform Catmull-Rom estimate. The first key has
    zero velocity (ease in). The last key's velocity is ``end_velocity_scale`` times the
    final segment's average velocity: 0 eases out to a stop, larger values keep drifting.
    The curve passes exactly through every key and has no discontinuity in position or
    velocity (no cuts).
    """

    def __init__(
        self, times: Sequence[float], points: Sequence[Sequence[float]], end_velocity_scale: float = 0.0
    ) -> None:
        if len(times) != len(points) or len(times) < 2:
            raise ValueError("a timed spline needs at least two keys, one time per point")
        if any(b <= a for a, b in itertools.pairwise(times)):
            raise ValueError("key times must be strictly increasing")
        dims = {len(p) for p in points}
        if len(dims) != 1:
            raise ValueError("all keys must have the same dimension")
        self.times = [float(t) for t in times]
        self.points = [tuple(float(c) for c in p) for p in points]
        zero = tuple(0.0 for _ in self.points[0])
        tangents: list[Vec] = [zero]
        for i in range(1, len(self.points) - 1):
            span = self.times[i + 1] - self.times[i - 1]
            tangents.append(scale(sub(self.points[i + 1], self.points[i - 1]), 1.0 / span))
        last_span = self.times[-1] - self.times[-2]
        tangents.append(scale(sub(self.points[-1], self.points[-2]), end_velocity_scale / last_span))
        self.tangents = tangents

    @property
    def start(self) -> float:
        return self.times[0]

    @property
    def end(self) -> float:
        return self.times[-1]

    def sample(self, t: float) -> Vec:
        if t <= self.times[0]:
            return self.points[0]
        if t >= self.times[-1]:
            return self.points[-1]
        i = bisect.bisect_right(self.times, t) - 1
        t0, t1 = self.times[i], self.times[i + 1]
        span = t1 - t0
        return hermite(
            self.points[i], self.points[i + 1], self.tangents[i], self.tangents[i + 1], (t - t0) / span, span
        )


def _centripetal_segment(p0: Vec, p1: Vec, p2: Vec, p3: Vec, u: float, alpha: float = 0.5) -> Vec:
    """Barry-Goldman evaluation of the centripetal Catmull-Rom segment p1 -> p2."""

    def knot(t: float, a: Vec, b: Vec) -> float:
        return t + float(max(distance(a, b), 1e-6) ** alpha)

    t0 = 0.0
    t1 = knot(t0, p0, p1)
    t2 = knot(t1, p1, p2)
    t3 = knot(t2, p2, p3)
    t = t1 + (t2 - t1) * u

    def mix(a: Vec, b: Vec, ta: float, tb: float) -> Vec:
        return lerp(a, b, (t - ta) / (tb - ta))

    a1 = mix(p0, p1, t0, t1)
    a2 = mix(p1, p2, t1, t2)
    a3 = mix(p2, p3, t2, t3)
    b1 = mix(a1, a2, t0, t2)
    b2 = mix(a2, a3, t1, t3)
    return mix(b1, b2, t1, t2)


class ArcLengthPath:
    """A smooth 2-D path through waypoints, parameterised by distance travelled.

    The path is a centripetal Catmull-Rom spline (no cusps or self-loops between close
    waypoints). It is sampled densely and indexed by cumulative arc length, so a motion
    profile in metres maps to a position and a heading.
    """

    SAMPLES_PER_SEGMENT = 96

    def __init__(self, waypoints: Sequence[Sequence[float]]) -> None:
        pts = [tuple(float(c) for c in p) for p in waypoints]
        if len(pts) < 2:
            raise ValueError("a path needs at least two waypoints")
        for a, b in itertools.pairwise(pts):
            if distance(a, b) < 1e-6:
                raise ValueError("consecutive waypoints must differ")
        ext = [sub(scale(pts[0], 2.0), pts[1]), *pts, sub(scale(pts[-1], 2.0), pts[-2])]
        samples: list[Vec] = [pts[0]]
        for i in range(1, len(ext) - 2):
            for k in range(1, self.SAMPLES_PER_SEGMENT + 1):
                u = k / self.SAMPLES_PER_SEGMENT
                samples.append(_centripetal_segment(ext[i - 1], ext[i], ext[i + 1], ext[i + 2], u))
        cumulative = [0.0]
        for a, b in itertools.pairwise(samples):
            cumulative.append(cumulative[-1] + distance(a, b))
        self.samples = samples
        self.cumulative = cumulative

    @property
    def length(self) -> float:
        return self.cumulative[-1]

    def _locate(self, s: float) -> tuple[int, float]:
        s = min(max(s, 0.0), self.length)
        i = bisect.bisect_right(self.cumulative, s) - 1
        i = min(max(i, 0), len(self.samples) - 2)
        seg = self.cumulative[i + 1] - self.cumulative[i]
        u = 0.0 if seg <= 0.0 else (s - self.cumulative[i]) / seg
        return i, u

    def position_at(self, s: float) -> Vec:
        i, u = self._locate(s)
        return lerp(self.samples[i], self.samples[i + 1], u)

    def heading_at(self, s: float) -> float:
        """Direction of travel at distance s: radians from +x, counter-clockwise."""
        i, _ = self._locate(s)
        d = sub(self.samples[i + 1], self.samples[i])
        return math.atan2(d[1], d[0])


def trapezoid_profile(total: float, v_max: float, accel: float) -> tuple[float, float, float]:
    """Return (duration, peak speed, accel time) for a rest-to-rest move of ``total`` metres."""
    if total < 0 or v_max <= 0 or accel <= 0:
        raise ValueError("distance must be >= 0 and speed and acceleration > 0")
    if total == 0:
        return 0.0, 0.0, 0.0
    d_acc = v_max * v_max / (2.0 * accel)
    if 2.0 * d_acc >= total:
        v_peak = math.sqrt(total * accel)
        t_acc = v_peak / accel
        return 2.0 * t_acc, v_peak, t_acc
    t_acc = v_max / accel
    return 2.0 * t_acc + (total - 2.0 * d_acc) / v_max, v_max, t_acc


def trapezoid_distance(tau: float, total: float, v_max: float, accel: float) -> float:
    """Distance covered ``tau`` seconds after starting a rest-to-rest trapezoidal move."""
    duration, v_peak, t_acc = trapezoid_profile(total, v_max, accel)
    if tau <= 0.0 or duration == 0.0:
        return 0.0
    if tau >= duration:
        return total
    if tau < t_acc:
        return 0.5 * accel * tau * tau
    if tau <= duration - t_acc:
        return 0.5 * accel * t_acc * t_acc + v_peak * (tau - t_acc)
    remaining = duration - tau
    return total - 0.5 * accel * remaining * remaining
