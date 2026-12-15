"""Pinhole projection matching a Blender perspective camera, and 2-D box normalisation.

Image convention used everywhere in the ground truth:

* coordinates are normalised to the full rendered image: x = column / width,
  y = row / height, so (0, 0) is the TOP-LEFT corner and (1, 1) the bottom-right;
* a box is ``[x_min, y_min, x_max, y_max]`` in that space, clipped to [0, 1].

Blender's ``world_to_camera_view`` returns y measured from the BOTTOM of the frame;
:func:`blender_view_to_image` converts it. The camera model assumes ``sensor_fit =
HORIZONTAL``, square pixels and zero lens shift, which is how the generator configures the
Blender camera.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from .geometry import mat_t_vec, quaternion_to_matrix, sub


@dataclass(frozen=True)
class CameraIntrinsics:
    lens_mm: float
    sensor_width_mm: float
    width_px: int
    height_px: int
    clip_start_m: float
    clip_end_m: float

    def __post_init__(self) -> None:
        if self.lens_mm <= 0 or self.sensor_width_mm <= 0:
            raise ValueError("focal length and sensor width must be positive")
        if self.width_px <= 0 or self.height_px <= 0:
            raise ValueError("image size must be positive")
        if not 0 < self.clip_start_m < self.clip_end_m:
            raise ValueError("clip range must satisfy 0 < start < end")

    @property
    def sensor_height_mm(self) -> float:
        return self.sensor_width_mm * self.height_px / self.width_px

    def as_dict(self) -> dict[str, object]:
        return {
            "model": "pinhole",
            "lens_mm": self.lens_mm,
            "sensor_width_mm": self.sensor_width_mm,
            "sensor_height_mm": round(self.sensor_height_mm, 6),
            "sensor_fit": "HORIZONTAL",
            "width_px": self.width_px,
            "height_px": self.height_px,
            "fx_px": round(self.lens_mm / self.sensor_width_mm * self.width_px, 6),
            "fy_px": round(self.lens_mm / self.sensor_height_mm * self.height_px, 6),
            "cx_px": self.width_px / 2.0,
            "cy_px": self.height_px / 2.0,
            "clip_start_m": self.clip_start_m,
            "clip_end_m": self.clip_end_m,
            "distortion": None,
        }


@dataclass(frozen=True)
class Projected:
    x: float  # normalised, 0 = left edge
    y: float  # normalised, 0 = TOP edge
    depth: float  # metres along the viewing axis; <= 0 means behind the camera


def world_to_camera_space(
    point: Sequence[float], cam_position: Sequence[float], cam_quaternion_wxyz: Sequence[float]
) -> tuple[float, float, float]:
    rot = quaternion_to_matrix(cam_quaternion_wxyz)
    return mat_t_vec(rot, sub(point, cam_position))


def project_point(
    point: Sequence[float],
    cam_position: Sequence[float],
    cam_quaternion_wxyz: Sequence[float],
    intr: CameraIntrinsics,
) -> Projected:
    """Project a world point. Coordinates may fall outside [0, 1] (off-screen)."""
    xc, yc, zc = world_to_camera_space(point, cam_position, cam_quaternion_wxyz)
    depth = -zc
    if depth <= 0.0:
        return Projected(float("nan"), float("nan"), depth)
    x = 0.5 + (xc / depth) * intr.lens_mm / intr.sensor_width_mm
    y_up = 0.5 + (yc / depth) * intr.lens_mm / intr.sensor_height_mm
    return Projected(x, 1.0 - y_up, depth)


def blender_view_to_image(x: float, y_from_bottom: float, depth: float) -> Projected:
    """Convert ``bpy_extras.object_utils.world_to_camera_view`` output to the image convention."""
    return Projected(x, 1.0 - y_from_bottom, depth)


@dataclass(frozen=True)
class BoxResult:
    bbox: tuple[float, float, float, float] | None
    truncated: bool  # the unclipped box extended past the image edge
    points_total: int
    points_in_front: int  # beyond the near clip plane
    points_in_image: int  # in front and inside [0, 1] x [0, 1]


def _r6(value: float) -> float:
    rounded = round(value, 6)
    return 0.0 if rounded == 0 else rounded


def box_from_points(points: Iterable[Projected], clip_start_m: float) -> BoxResult:
    """Axis-aligned image box of the projected points that lie in front of the near plane.

    Returns ``bbox=None`` when no point is in front of the camera, or when the box lies
    entirely outside the image. Otherwise the box is clipped to [0, 1]; ``truncated`` says
    whether clipping changed it. Points behind the near plane are dropped, so for an object
    that straddles the camera plane the box is a lower bound (never the case for a drone
    filming from altitude, but reported via ``points_in_front``).
    """
    pts = list(points)
    front = [p for p in pts if p.depth > clip_start_m]
    inside = sum(1 for p in front if 0.0 <= p.x <= 1.0 and 0.0 <= p.y <= 1.0)
    if not front:
        return BoxResult(None, False, len(pts), 0, 0)
    x0 = min(p.x for p in front)
    x1 = max(p.x for p in front)
    y0 = min(p.y for p in front)
    y1 = max(p.y for p in front)
    if x1 < 0.0 or x0 > 1.0 or y1 < 0.0 or y0 > 1.0:
        return BoxResult(None, False, len(pts), len(front), inside)
    cx0, cx1 = max(0.0, x0), min(1.0, x1)
    cy0, cy1 = max(0.0, y0), min(1.0, y1)
    if cx1 <= cx0 or cy1 <= cy0:
        return BoxResult(None, False, len(pts), len(front), inside)
    truncated = (cx0, cy0, cx1, cy1) != (x0, y0, x1, y1)
    return BoxResult((_r6(cx0), _r6(cy0), _r6(cx1), _r6(cy1)), truncated, len(pts), len(front), inside)


def box_to_pixels(bbox: Sequence[float], width_px: int, height_px: int) -> tuple[float, float, float, float]:
    """Convert a normalised box to pixel coordinates (top-left origin), for overlays/debugging."""
    return (bbox[0] * width_px, bbox[1] * height_px, bbox[2] * width_px, bbox[3] * height_px)
