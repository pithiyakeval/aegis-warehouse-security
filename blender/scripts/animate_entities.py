"""Create the actors (workers, van, car) and keyframe them from the plan (Blender only).

Moving actors get a location and Z-rotation keyframe on every frame, taken verbatim from
the plan, so the evaluated scene at any integer frame holds exactly the planned pose.
Static actors are placed once and not keyframed.
"""

from __future__ import annotations

from typing import Any

import bpy
from create_assets import Materials, build_actor


def create_and_animate_actors(plan: dict[str, Any], materials: Materials) -> dict[str, bpy.types.Object]:
    col = bpy.data.collections.new("AEGIS_Actors")
    bpy.context.scene.collection.children.link(col)
    objects: dict[str, bpy.types.Object] = {}
    for actor in plan["actors"]:
        oid = actor["object_id"]
        obj = build_actor(actor["model"], f"ACTOR_{oid}", materials, col)
        obj["aegis_object_id"] = oid
        obj["aegis_class"] = actor["class"]
        obj.rotation_mode = "XYZ"
        frames = actor["frames"]
        if actor["motion"]["motion_type"] == "static":
            first = frames[0]
            obj.location = first["position"]
            obj.rotation_euler = (0.0, 0.0, first["yaw_rad"])
        else:
            for fr in frames:
                obj.location = fr["position"]
                obj.rotation_euler = (0.0, 0.0, fr["yaw_rad"])
                obj.keyframe_insert(data_path="location", frame=fr["frame"])
                obj.keyframe_insert(data_path="rotation_euler", frame=fr["frame"])
        objects[oid] = obj
    return objects
