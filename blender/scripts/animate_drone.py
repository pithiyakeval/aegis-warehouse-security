"""Create the drone camera and keyframe its planned pose on every frame (Blender only).

The plan's camera path is one continuous C1 spline (no cuts); keying every frame makes the
evaluated camera match it exactly. The camera is a pinhole with ``sensor_fit = HORIZONTAL``
and no lens shift, which is the model ``aegis_synth.projection`` reproduces.
"""

from __future__ import annotations

from typing import Any

import bpy


def create_drone_camera(plan: dict[str, Any]) -> bpy.types.Object:
    intr = plan["camera"]["intrinsics"]
    data = bpy.data.cameras.new("AEGIS_DroneCamera")
    data.type = "PERSP"
    data.lens_unit = "MILLIMETERS"
    data.lens = float(intr["lens_mm"])
    data.sensor_fit = "HORIZONTAL"
    data.sensor_width = float(intr["sensor_width_mm"])
    data.shift_x = 0.0
    data.shift_y = 0.0
    data.clip_start = float(intr["clip_start_m"])
    data.clip_end = float(intr["clip_end_m"])
    data.dof.use_dof = False
    cam = bpy.data.objects.new("AEGIS_DroneCamera", data)
    col = bpy.data.collections.new("AEGIS_Camera")
    bpy.context.scene.collection.children.link(col)
    col.objects.link(cam)
    cam.rotation_mode = "QUATERNION"
    for fr in plan["camera"]["frames"]:
        cam.location = fr["position"]
        cam.rotation_quaternion = fr["rotation_quaternion_wxyz"]
        cam.keyframe_insert(data_path="location", frame=fr["frame"])
        cam.keyframe_insert(data_path="rotation_quaternion", frame=fr["frame"])
    bpy.context.scene.camera = cam
    return cam
