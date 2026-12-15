"""Site zones and named areas: ground-plane polygons in local site metres.

A zone may be the union of several simple polygons (ZONE-C is the perimeter road ring plus
the parking row). Membership is tested on an object's ground position (its x, y).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

Polygon = tuple[tuple[float, float], ...]


def point_in_polygon(x: float, y: float, polygon: Sequence[Sequence[float]]) -> bool:
    """Even-odd ray test. Points exactly on an edge may fall either way; zones in the
    scenario are laid out so that tracked objects never sit exactly on a shared edge."""
    inside = False
    n = len(polygon)
    for i in range(n):
        x1, y1 = polygon[i][0], polygon[i][1]
        x2, y2 = polygon[(i + 1) % n][0], polygon[(i + 1) % n][1]
        if (y1 > y) != (y2 > y):
            x_cross = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < x_cross:
                inside = not inside
    return inside


def rect_polygon(x_min: float, y_min: float, x_max: float, y_max: float) -> Polygon:
    if x_max <= x_min or y_max <= y_min:
        raise ValueError(f"empty rectangle {(x_min, y_min, x_max, y_max)}")
    return ((x_min, y_min), (x_max, y_min), (x_max, y_max), (x_min, y_max))


def polygon_area(polygon: Sequence[Sequence[float]]) -> float:
    total = 0.0
    for i in range(len(polygon)):
        x1, y1 = polygon[i][0], polygon[i][1]
        x2, y2 = polygon[(i + 1) % len(polygon)][0], polygon[(i + 1) % len(polygon)][1]
        total += x1 * y2 - x2 * y1
    return abs(total) / 2.0


@dataclass(frozen=True)
class Region:
    """A zone or a named area (parking space, loading-bay stand)."""

    region_id: str
    name: str
    kind: str
    polygons: tuple[Polygon, ...]
    restricted: bool = False

    def contains(self, x: float, y: float) -> bool:
        return any(point_in_polygon(x, y, poly) for poly in self.polygons)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.region_id,
            "name": self.name,
            "kind": self.kind,
            "restricted": self.restricted,
            "polygons_xy_m": [[[x, y] for x, y in poly] for poly in self.polygons],
        }


def region_from_dict(raw: Mapping[str, Any]) -> Region:
    polys: list[Polygon] = []
    for rect in raw.get("rects", []):
        polys.append(rect_polygon(*(float(v) for v in rect)))
    for poly in raw.get("polygons", []):
        pts = tuple((float(p[0]), float(p[1])) for p in poly)
        if len(pts) < 3 or polygon_area(pts) <= 0.0:
            raise ValueError(f"{raw.get('id')}: polygon needs three non-collinear points")
        polys.append(pts)
    if not polys:
        raise ValueError(f"{raw.get('id')}: a region needs at least one rect or polygon")
    return Region(
        region_id=str(raw["id"]),
        name=str(raw.get("name", raw["id"])),
        kind=str(raw.get("kind", "zone")),
        polygons=tuple(polys),
        restricted=bool(raw.get("restricted", False)),
    )


def regions_containing(x: float, y: float, regions: Iterable[Region]) -> list[str]:
    return sorted(r.region_id for r in regions if r.contains(x, y))
