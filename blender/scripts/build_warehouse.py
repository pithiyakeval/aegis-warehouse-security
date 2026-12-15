"""Build the static warehouse site, lighting and render settings from a scene plan (Blender only).

Layout (local site metres, x east, y north): a 60 x 35 m warehouse with three loading bays
on its south facade, a loading apron, a perimeter road ring, a 6-space parking row, a
fenced restricted storage yard (ZONE-D), a perimeter fence with the main gate on its south
side, and an access road outside the gate. Paved surfaces have their top face at z = 0;
the surrounding grass sits 3 cm lower.

Objects that can never hide an actor from a camera above (ground, paving, road markings)
carry ``aegis_occluder = False``; the chain-link fence panels carry
``aegis_see_through = True``. The ground-truth visibility ray casts skip both.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

import bpy
from create_assets import Materials, MeshBuilder

SLAB_THICKNESS = 0.03
MARK_HEIGHT = 0.004


def set_eevee_engine(render: bpy.types.RenderSettings) -> str:
    """Select Eevee. Blender 4.2-4.5 call it BLENDER_EEVEE_NEXT, 5.x BLENDER_EEVEE.

    The engine enum is dynamic, so try each identifier instead of reading enum_items.
    """
    for candidate in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
        try:
            render.engine = candidate
        except TypeError:
            continue
        return candidate
    raise RuntimeError("no Eevee render engine is available in this Blender build")


def configure_scene(plan: dict[str, Any]) -> dict[str, Any]:
    """Apply render settings and return the values Blender actually holds afterwards."""
    scene = bpy.context.scene
    prof = plan["profile"]
    render = scene.render
    set_eevee_engine(render)
    render.resolution_x = int(prof["width"])
    render.resolution_y = int(prof["height"])
    render.resolution_percentage = 100
    render.pixel_aspect_x = 1.0
    render.pixel_aspect_y = 1.0
    render.fps = int(prof["fps"])
    render.fps_base = 1.0
    render.film_transparent = False
    if hasattr(render, "use_motion_blur"):
        render.use_motion_blur = False
    scene.frame_start = int(plan["frame_start"])
    scene.frame_end = int(plan["frame_end"])
    scene.eevee.taa_render_samples = int(prof["eevee_samples"])
    if hasattr(scene.eevee, "use_raytracing"):
        scene.eevee.use_raytracing = False
    cm = plan.get("color_management", {})
    scene.view_settings.view_transform = cm.get("view_transform", "AgX")
    look = cm.get("look")
    if look:
        try:  # look names depend on the view transform (a dynamic enum)
            scene.view_settings.look = look
        except TypeError:
            print(f"[aegis] WARNING: look {look!r} not available; using 'None'", flush=True)
            scene.view_settings.look = "None"
    scene.view_settings.exposure = float(cm.get("exposure", 0.0))
    scene.view_settings.gamma = 1.0
    image = render.image_settings
    image.file_format = "PNG"
    image.color_mode = "RGB"
    image.color_depth = "8"
    image.compression = 15
    render.use_file_extension = False
    render.use_overwrite = True
    render.use_placeholder = False
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0
    return read_render_settings()


def read_render_settings() -> dict[str, Any]:
    scene = bpy.context.scene
    r = scene.render
    return {
        "engine": r.engine,
        "eevee_taa_render_samples": scene.eevee.taa_render_samples,
        "resolution": [r.resolution_x, r.resolution_y],
        "resolution_percentage": r.resolution_percentage,
        "fps": r.fps / r.fps_base,
        "frame_range": [scene.frame_start, scene.frame_end],
        "view_transform": scene.view_settings.view_transform,
        "look": scene.view_settings.look,
        "exposure": scene.view_settings.exposure,
        "display_device": scene.display_settings.display_device,
        "motion_blur": bool(getattr(r, "use_motion_blur", False)),
        "image_format": " ".join(
            (r.image_settings.file_format, r.image_settings.color_mode, f"{r.image_settings.color_depth}-bit")
        ),
    }


def build_world_and_light() -> None:
    scene = bpy.context.scene
    world = bpy.data.worlds.new("AEGIS_Overcast")
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    bg.inputs["Color"].default_value = (0.60, 0.63, 0.67, 1.0)
    bg.inputs["Strength"].default_value = 1.1
    scene.world = world
    sun = bpy.data.lights.new("AEGIS_Sun", type="SUN")
    sun.energy = 1.8
    sun.angle = math.radians(30.0)  # wide angle: soft, diffuse overcast shadows
    sun.color = (0.95, 0.97, 1.0)
    obj = bpy.data.objects.new("AEGIS_Sun", sun)
    obj.rotation_euler = (math.radians(38.0), 0.0, math.radians(30.0))
    scene.collection.objects.link(obj)


def _collection(name: str) -> bpy.types.Collection:
    col = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(col)
    return col


def _slab(mb: MeshBuilder, rect: Sequence[float], material: str, top: float = 0.0) -> None:
    x0, y0, x1, y1 = rect
    mb.box_minmax((x0, y0, top - SLAB_THICKNESS), (x1, y1, top), material)


def _mark(mb: MeshBuilder, rect: Sequence[float], material: str) -> None:
    x0, y0, x1, y1 = rect
    mb.box_minmax((x0, y0, 0.0), (x1, y1, MARK_HEIGHT), material)


def _dashes(
    mb: MeshBuilder,
    start: Sequence[float],
    end: Sequence[float],
    material: str,
    dash: float = 3.0,
    gap: float = 3.0,
    width: float = 0.15,
) -> None:
    sx, sy = start
    ex, ey = end
    length = math.hypot(ex - sx, ey - sy)
    ux, uy = (ex - sx) / length, (ey - sy) / length
    s = gap / 2
    while s + dash <= length:
        cx, cy = sx + ux * (s + dash / 2), sy + uy * (s + dash / 2)
        size = (dash, width) if abs(ux) > abs(uy) else (width, dash)
        mb.box((cx, cy, MARK_HEIGHT / 2), (*size, MARK_HEIGHT), material)
        s += dash + gap


def _fence_line(
    posts: MeshBuilder,
    panels: MeshBuilder,
    a: Sequence[float],
    b: Sequence[float],
    height: float,
    spacing: float,
    post_mat: str = "fence_post",
) -> None:
    ax, ay = a
    bx, by = b
    length = math.hypot(bx - ax, by - ay)
    n = max(1, round(length / spacing))
    for i in range(n + 1):
        u = i / n
        posts.cylinder(
            (ax + (bx - ax) * u, ay + (by - ay) * u, height / 2), 0.04, height, post_mat, segments=8
        )
    angle = math.atan2(by - ay, bx - ax)
    mid = ((ax + bx) / 2, (ay + by) / 2)
    posts.cylinder((*mid, height), 0.025, length, post_mat, axis="X", segments=8, rot_z=angle)
    panels.box((*mid, height / 2), (length, 0.01, height - 0.1), "fence_mesh", rot_z=angle)


def _rect_fence(
    posts: MeshBuilder,
    panels: MeshBuilder,
    rect: Sequence[float],
    height: float,
    spacing: float,
    gap_south: tuple[float, float] | None = None,
    post_mat: str = "fence_post",
) -> None:
    x0, y0, x1, y1 = rect
    if gap_south:
        g0, g1 = gap_south
        _fence_line(posts, panels, (x0, y0), (g0, y0), height, spacing, post_mat)
        _fence_line(posts, panels, (g1, y0), (x1, y0), height, spacing, post_mat)
    else:
        _fence_line(posts, panels, (x0, y0), (x1, y0), height, spacing, post_mat)
    _fence_line(posts, panels, (x1, y0), (x1, y1), height, spacing, post_mat)
    _fence_line(posts, panels, (x1, y1), (x0, y1), height, spacing, post_mat)
    _fence_line(posts, panels, (x0, y1), (x0, y0), height, spacing, post_mat)


def build_site(plan: dict[str, Any], materials: Materials) -> list[bpy.types.Object]:
    site = plan["site"]
    col = _collection("AEGIS_Site")
    built: list[bpy.types.Object] = []

    def finish(mb: MeshBuilder, name: str, occluder: bool = True, see_through: bool = False) -> None:
        obj = mb.to_object(name, col)
        obj["aegis_occluder"] = occluder
        obj["aegis_see_through"] = see_through
        built.append(obj)

    # Ground ---------------------------------------------------------------------------
    half = float(site["ground_size_m"]) / 2
    ground = MeshBuilder(materials)
    ground.box_minmax((-half, -half, -0.06), (half, half, -SLAB_THICKNESS), "grass")
    finish(ground, "SITE_Ground", occluder=False)

    paving = MeshBuilder(materials)
    road = site["perimeter_road"]
    ox0, oy0, ox1, oy1 = road["outer"]
    ix0, iy0, ix1, iy1 = road["inner"]
    _slab(paving, (ix0, iy0, ix1, iy1), "yard_concrete", top=-0.005)
    for rect in ((ox0, oy0, ox1, iy0), (ox0, iy1, ox1, oy1), (ox0, iy0, ix0, iy1), (ix1, iy0, ox1, iy1)):
        _slab(paving, rect, "asphalt")
    _slab(paving, site["gate_throat"], "asphalt")
    _slab(paving, site["access_road"], "asphalt")
    _slab(paving, site["loading_apron"], "concrete")
    park = site["parking"]
    px0, py0 = float(park["x_min"]), float(park["y_min"])
    pw, pd, pn = float(park["space_width_m"]), float(park["space_depth_m"]), int(park["count"])
    _slab(paving, (px0, py0, px0 + pw * pn, py0 + pd), "asphalt")
    _slab(paving, site["restricted_yard"], "gravel")
    finish(paving, "SITE_Paving", occluder=False)

    # Markings -------------------------------------------------------------------------
    marks = MeshBuilder(materials)
    cy_s, cy_n = (oy0 + iy0) / 2, (oy1 + iy1) / 2
    cx_w, cx_e = (ox0 + ix0) / 2, (ox1 + ix1) / 2
    _dashes(marks, (cx_w, cy_s), (cx_e, cy_s), "paint_white")
    _dashes(marks, (cx_w, cy_n), (cx_e, cy_n), "paint_white")
    _dashes(marks, (cx_w, cy_s), (cx_w, cy_n), "paint_white")
    _dashes(marks, (cx_e, cy_s), (cx_e, cy_n), "paint_white")
    for i in range(pn + 1):
        x = px0 + pw * i
        _mark(marks, (x - 0.06, py0 + 0.3, x + 0.06, py0 + pd), "paint_white")
    gx0, gx1 = site["main_gate"]["x_min"], site["main_gate"]["x_max"]
    fy0 = site["fence"]["rect"][1]
    _mark(marks, (gx0 + 0.3, fy0 + 3.2, gx1 - 0.3, fy0 + 3.5), "paint_white")  # stop line
    apron = site["loading_apron"]
    for bay in site["loading_bays"]:
        x = float(bay["x"])
        for side in (-1, 1):
            _mark(
                marks,
                (x + side * 1.7 - 0.08, apron[1] + 10.0, x + side * 1.7 + 0.08, apron[3] - 0.3),
                "paint_yellow",
            )
    ry = site["restricted_yard"]
    for rect in (
        (ry[0], ry[1], ry[2], ry[1] + 0.25),
        (ry[0], ry[3] - 0.25, ry[2], ry[3]),
        (ry[0], ry[1], ry[0] + 0.25, ry[3]),
        (ry[2] - 0.25, ry[1], ry[2], ry[3]),
    ):
        _mark(marks, rect, "paint_yellow")
    finish(marks, "SITE_Markings", occluder=False)

    # Warehouse ------------------------------------------------------------------------
    wx0, wy0, wx1, wy1 = site["warehouse"]["rect"]
    wh = float(site["warehouse"]["height_m"])
    wb = MeshBuilder(materials)
    wb.box_minmax((wx0, wy0, -0.005), (wx1, wy1, wh * 0.18), "wall_cladding_dark")  # plinth band
    wb.box_minmax((wx0 + 0.01, wy0 + 0.01, wh * 0.18), (wx1 - 0.01, wy1 - 0.01, wh), "wall_cladding")
    wb.box_minmax((wx0 - 0.3, wy0 - 0.3, wh), (wx1 + 0.3, wy1 + 0.3, wh + 0.35), "roof")
    for i in range(6):  # skylight strips
        x = wx0 + 6.0 + i * (wx1 - wx0 - 12.0) / 5
        wb.box((x, (wy0 + wy1) / 2, wh + 0.4), (1.4, (wy1 - wy0) * 0.7, 0.1), "skylight")
    for j, (hx, hy) in enumerate(((-18.0, 15.0), (-6.0, 17.0), (9.0, 15.5), (21.0, 17.0))):
        wb.box((hx, hy, wh + 0.95), (2.8 if j % 2 else 2.2, 1.8, 1.2), "hvac")
        wb.cylinder((hx + 0.5, hy, wh + 1.6), 0.45, 0.1, "metal_gray", segments=12)
    door = site["bay_door"]
    dw, dh = float(door["width_m"]), float(door["height_m"])
    for bay in site["loading_bays"]:
        x = float(bay["x"])
        wb.box((x, wy0 - 0.04, dh / 2), (dw, 0.08, dh), "door_roller")
        wb.box((x, wy0 - 0.75, dh + 0.55), (dw + 1.2, 1.5, 0.15), "metal_gray")  # canopy
        for side in (-1, 1):
            wb.box((x + side * (dw / 2 + 0.2), wy0 - 0.15, 1.0), (0.25, 0.3, 0.45), "dock_bumper")
            wb.box((x + side * (dw / 2 + 0.06), wy0 - 0.06, dh / 2), (0.12, 0.12, dh), "restricted_yellow")
    wb.box((-22.0, wy0 - 0.04, 1.1), (1.0, 0.08, 2.2), "door_roller")  # personnel door
    for i in range(5):  # office windows
        wb.box((wx0 + 2.0 + i * 2.2, wy0 - 0.02, 7.2), (1.6, 0.06, 1.2), "glass_dark")
    for i in range(8):  # high windows
        wb.box((wx0 + 8.0 + i * 6.5, wy1 + 0.02, 8.0), (3.0, 0.06, 0.9), "glass_dark")
    finish(wb, "SITE_Warehouse")

    # Perimeter fence, gate ------------------------------------------------------------
    fence = site["fence"]
    posts = MeshBuilder(materials)
    panels = MeshBuilder(materials)
    _rect_fence(
        posts,
        panels,
        fence["rect"],
        float(fence["height_m"]),
        float(fence["post_spacing_m"]),
        gap_south=(gx0, gx1),
    )
    gh = float(fence["height_m"])
    for gx in (gx0, gx1):
        posts.cylinder((gx, fy0, gh / 2 + 0.2), 0.09, gh + 0.4, "metal_gray", segments=10)
    for g0, g1 in ((gx0 - 5.0, gx0), (gx1, gx1 + 5.0)):  # gate leaves, open
        _fence_line(posts, panels, (g0, fy0 - 0.35), (g1, fy0 - 0.35), gh, 2.5, "metal_gray")
    finish(posts, "SITE_FencePosts")
    finish(panels, "SITE_FenceMesh", see_through=True)

    # Restricted storage yard ----------------------------------------------------------
    yard_posts = MeshBuilder(materials)
    yard_panels = MeshBuilder(materials)
    _rect_fence(yard_posts, yard_panels, ry, 2.2, 2.5, post_mat="restricted_yellow")
    yard = MeshBuilder(materials)
    for i, (cy, mat) in enumerate(
        ((3.6, "container_red"), (10.2, "container_blue"), (16.8, "container_green"))
    ):
        yard.box((ry[0] + 2.0, cy, 1.295), (2.44, 6.06, 2.59), mat)
        if i == 1:
            yard.box((ry[0] + 2.0, cy, 3.885), (2.44, 6.06, 2.59), "container_red")
    for k in range(6):
        px, py = ry[2] - 1.6, ry[1] + 2.5 + k * 3.4
        yard.box((px, py, 0.07), (1.2, 1.0, 0.14), "wood_pallet")
        yard.box((px, py, 0.62), (1.1, 0.95, 0.95), "cardboard")
    yard.box((ry[0] - 0.2, (ry[1] + ry[3]) / 2, 1.6), (0.05, 0.9, 0.6), "sign_red")
    finish(yard_posts, "SITE_RestrictedFencePosts")
    finish(yard_panels, "SITE_RestrictedFenceMesh", see_through=True)
    finish(yard, "SITE_RestrictedStorage")

    # Apron props, lamps ---------------------------------------------------------------
    props = MeshBuilder(materials)
    for k, (px, py) in enumerate(((21.5, -14.2), (21.5, -16.0), (22.8, -14.2), (-20.5, -14.0))):
        props.box((px, py, 0.07), (1.2, 1.0, 0.14), "wood_pallet")
        if k != 2:
            props.box((px, py, 0.55), (1.1, 0.95, 0.8), "cardboard")
    props.box((-27.5, -14.5, 0.75), (1.8, 1.2, 1.5), "container_green")  # waste bin
    lamps = MeshBuilder(materials)
    for lx, ly in (
        (ox0 - 0.6, oy0 - 0.6),
        (ox0 - 0.6, 0.0),
        (ox0 - 0.6, oy1 + 0.6),
        (0.0, oy1 + 0.6),
        (ox1 + 0.6, oy1 + 0.6),
        (ox1 + 0.6, 0.0),
        (ox1 + 0.6, oy0 - 0.6),
        (-16.0, oy0 - 0.6),
        (16.0, oy0 - 0.6),
    ):  # just outside the road edge
        lamps.cylinder((lx, ly, 4.0), 0.08, 8.0, "metal_gray", segments=8)
        lamps.box((lx, ly, 8.05), (0.7, 0.3, 0.12), "headlight")
    finish(props, "SITE_Props")
    finish(lamps, "SITE_Lamps")

    # Trees (seeded positions from the plan) -------------------------------------------
    trees = MeshBuilder(materials)
    for tree in plan["scenery"]["trees"]:
        x, y, _ = tree["position"]
        h, r = float(tree["height_m"]), float(tree["crown_radius_m"])
        trees.cylinder((x, y, h * 0.25), 0.18, h * 0.5, "tree_trunk", segments=8)
        trees.sphere((x, y, h * 0.62), r, "tree_crown", scale=(1, 1, 1.25), segments=10, rings=7)
    if plan["scenery"]["trees"]:
        finish(trees, "SITE_Trees")
    return built
