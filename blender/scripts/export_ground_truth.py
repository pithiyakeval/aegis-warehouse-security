"""Sample the evaluated Blender scene and export the ground truth (Blender only).

For every frame: ``scene.frame_set``, then read the camera's evaluated world matrix and each
actor's evaluated world matrix, transform every vertex of the actor's mesh to world space,
project it through the camera and take the image box. The projection is done by
``aegis_synth.projection`` and cross-checked on every frame against Blender's own
``world_to_camera_view``; any disagreement aborts the export rather than writing wrong
boxes. Visibility is estimated with ``scene.ray_cast`` towards a sample of the projected
vertices.
"""

from __future__ import annotations

import sys
from typing import Any

import bpy
from aegis_synth.geometry import matrix_to_quaternion
from aegis_synth.ground_truth import VISIBILITY_METHOD, build_ground_truth
from aegis_synth.outputs import r6, r6v
from aegis_synth.projection import CameraIntrinsics, Projected, box_from_points, project_point
from bpy_extras.object_utils import world_to_camera_view

CROSSCHECK_TOLERANCE = 1e-4  # normalised image units (0.2 px at 1920 wide)
RAY_EPSILON_M = 0.02
MAX_SEE_THROUGH_HOPS = 12


class ProjectionMismatchError(RuntimeError):
    pass


def camera_intrinsics(scene: bpy.types.Scene, cam: bpy.types.Object) -> CameraIntrinsics:
    data = cam.data
    r = scene.render
    if data.type != "PERSP" or data.sensor_fit != "HORIZONTAL" or data.shift_x or data.shift_y:
        raise ProjectionMismatchError("camera must be perspective, sensor_fit HORIZONTAL, no shift")
    if r.pixel_aspect_x != r.pixel_aspect_y or r.resolution_percentage != 100:
        raise ProjectionMismatchError("render must use square pixels at 100% resolution")
    return CameraIntrinsics(
        lens_mm=data.lens,
        sensor_width_mm=data.sensor_width,
        width_px=r.resolution_x,
        height_px=r.resolution_y,
        clip_start_m=data.clip_start,
        clip_end_m=data.clip_end,
    )


def _crosscheck(
    scene: bpy.types.Scene, cam_eval: bpy.types.Object, point: Any, mine: Projected, frame: int
) -> None:
    ref = world_to_camera_view(scene, cam_eval, point)
    if ref.z <= 0.0 or mine.depth <= 0.0:
        return
    dx = abs(ref.x - mine.x)
    dy = abs((1.0 - ref.y) - mine.y)
    dz = abs(ref.z - mine.depth) / max(1.0, ref.z)
    if dx > CROSSCHECK_TOLERANCE or dy > CROSSCHECK_TOLERANCE or dz > 1e-4:
        raise ProjectionMismatchError(
            f"frame {frame}: projection disagrees with Blender (dx={dx:.2e}, dy={dy:.2e}, dz={dz:.2e})"
        )


def _visible_fraction(
    scene: bpy.types.Scene,
    depsgraph: Any,
    cam_pos: Any,
    world_pts: list[Any],
    proj: list[Projected],
    clip_start: float,
    own_name: str,
    skip: set[str],
) -> float | None:
    in_image = [
        i for i, p in enumerate(proj) if p.depth > clip_start and 0.0 <= p.x <= 1.0 and 0.0 <= p.y <= 1.0
    ]
    if not in_image:
        return None
    limit = int(VISIBILITY_METHOD["sampled_vertices_max"])
    step = max(1, len(in_image) // limit)
    chosen = in_image[::step][:limit]
    visible = 0
    for i in chosen:
        target = world_pts[i]
        delta = target - cam_pos
        dist = delta.length
        direction = delta / dist
        origin = cam_pos.copy()
        remaining = dist - RAY_EPSILON_M
        seen = True
        for _ in range(MAX_SEE_THROUGH_HOPS):
            if remaining <= 0.0:
                break
            hit, loc, _n, _i, hit_obj, _m = scene.ray_cast(depsgraph, origin, direction, distance=remaining)
            if not hit or hit_obj is None or hit_obj.name == own_name:
                break
            if hit_obj.name in skip:
                travelled = (loc - origin).length + 0.01
                origin = loc + direction * 0.01
                remaining -= travelled
                continue
            seen = False
            break
        visible += seen
    return visible / len(chosen)


def sample_scene(
    plan: dict[str, Any],
    actors: dict[str, bpy.types.Object],
    cam: bpy.types.Object,
    frames: list[int] | None = None,
    progress: bool = True,
) -> dict[str, Any]:
    scene = bpy.context.scene
    intr = camera_intrinsics(scene, cam)
    see_through = {o.name for o in scene.objects if o.get("aegis_see_through")}
    skip = see_through | {o.name for o in scene.objects if o.get("aegis_occluder") is False}
    local = {oid: [v.co.copy() for v in obj.data.vertices] for oid, obj in actors.items()}
    camera_samples: list[dict[str, Any]] = []
    object_samples: dict[str, list[dict[str, Any]]] = {oid: [] for oid in actors}
    frame_list = frames or list(range(int(plan["frame_start"]), int(plan["frame_end"]) + 1))
    for n, frame in enumerate(frame_list):
        scene.frame_set(frame)
        depsgraph = bpy.context.evaluated_depsgraph_get()
        cam_eval = cam.evaluated_get(depsgraph)
        cmw = cam_eval.matrix_world.copy()
        cam_pos = cmw.translation.copy()
        # Canonical sign (w >= 0) per frame, independent of frame order, so re-sampling any
        # subset of frames in any order reproduces the same values.
        rot = cmw.to_3x3().normalized()
        q = matrix_to_quaternion((tuple(rot[0]), tuple(rot[1]), tuple(rot[2])))
        camera_samples.append({"frame": frame, "position": r6v(cam_pos), "rotation_quaternion_wxyz": r6v(q)})
        for oid, obj in actors.items():
            ev = obj.evaluated_get(depsgraph)
            omw = ev.matrix_world.copy()
            world_pts = [omw @ co for co in local[oid]]
            proj = [project_point(tuple(p), tuple(cam_pos), q, intr) for p in world_pts]
            origin = omw.translation.copy()
            origin_proj = project_point(tuple(origin), tuple(cam_pos), q, intr)
            _crosscheck(scene, cam_eval, origin, origin_proj, frame)
            far = max(range(len(proj)), key=lambda k: proj[k].depth)
            _crosscheck(scene, cam_eval, world_pts[far], proj[far], frame)
            box = box_from_points(proj, intr.clip_start_m)
            vis = None
            if box.bbox is not None:
                vis = _visible_fraction(
                    scene, depsgraph, cam_pos, world_pts, proj, intr.clip_start_m, obj.name, skip
                )
            object_samples[oid].append(
                {
                    "frame": frame,
                    "position": r6v(origin),
                    "yaw_rad": r6(omw.to_euler("XYZ").z),
                    "bbox": None if box.bbox is None else list(box.bbox),
                    "truncated": box.truncated,
                    "visible_fraction": None if vis is None else r6(vis),
                    "camera_distance_m": r6((origin - cam_pos).length),
                }
            )
        if progress and (n % 60 == 0 or n == len(frame_list) - 1):
            print(f"[aegis] ground truth: sampled frame {frame} ({n + 1}/{len(frame_list)})", flush=True)
    return {"camera": camera_samples, "objects": object_samples}


def measured_dimensions(actors: dict[str, bpy.types.Object]) -> dict[str, list[float]]:
    """Mesh bounding-box size in the object's local axes (length x, width y, height z)."""
    return {oid: r6v(obj.dimensions) for oid, obj in actors.items()}


def export(
    plan: dict[str, Any],
    actors: dict[str, bpy.types.Object],
    cam: bpy.types.Object,
    render: dict[str, Any],
    provenance: dict[str, Any],
    recheck_every: int = 15,
) -> dict[str, Any]:
    samples = sample_scene(plan, actors, cam)
    if recheck_every > 0:
        # Determinism self-check: re-sample a spread of frames in a different order and compare.
        subset = list(range(int(plan["frame_end"]), int(plan["frame_start"]) - 1, -recheck_every))
        again = sample_scene(plan, actors, cam, frames=subset, progress=False)
        first = {s["frame"]: s for s in samples["camera"]}
        for s in again["camera"]:
            if first[s["frame"]] != s:
                raise RuntimeError(f"camera sample for frame {s['frame']} changed on re-sampling")
        for oid, rows in again["objects"].items():
            ref = {s["frame"]: s for s in samples["objects"][oid]}
            for s in rows:
                if ref[s["frame"]] != s:
                    raise RuntimeError(f"{oid} sample for frame {s['frame']} changed on re-sampling")
    dims = measured_dimensions(actors)
    plan_with_dims = {**plan, "actors": [{**a, "dimensions_m": dims[a["object_id"]]} for a in plan["actors"]]}
    return build_ground_truth(
        plan=plan_with_dims,
        camera_samples=samples["camera"],
        object_samples=samples["objects"],
        render=render,
        provenance={
            **provenance,
            "blender_python": sys.version.split()[0],
            "dimensions_source": "Blender mesh bounding boxes",
        },
    )
