"""Procedural materials, a mesh-building helper and the actor models (Blender only).

Everything here is generated from primitives and node-based procedural materials, so the
scene builds with no downloaded asset. Actor models are single meshes whose origin is at
ground level, centred, facing local +X, so an actor's location is its ground position and
its Z rotation is its heading.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import bmesh
import bpy
from mathutils import Matrix, Vector

# --------------------------------------------------------------------------- materials

# name: (base colour, roughness, metallic, options)
MATERIAL_SPECS: dict[str, tuple[tuple[float, float, float], float, float, dict]] = {
    "grass": ((0.20, 0.27, 0.11), 0.95, 0.0, {"noise": (0.08, (0.13, 0.20, 0.07), (0.30, 0.34, 0.15))}),
    "asphalt": ((0.07, 0.07, 0.075), 0.9, 0.0, {"noise": (0.6, (0.045, 0.045, 0.05), (0.10, 0.10, 0.105))}),
    "concrete": ((0.43, 0.42, 0.40), 0.85, 0.0, {"noise": (0.25, (0.36, 0.355, 0.34), (0.50, 0.49, 0.47))}),
    "yard_concrete": (
        (0.37, 0.365, 0.35),
        0.88,
        0.0,
        {"noise": (0.2, (0.31, 0.305, 0.29), (0.43, 0.42, 0.40))},
    ),
    "gravel": ((0.33, 0.31, 0.28), 0.95, 0.0, {"noise": (3.0, (0.24, 0.22, 0.20), (0.42, 0.40, 0.37))}),
    "paint_white": ((0.82, 0.82, 0.80), 0.6, 0.0, {}),
    "paint_yellow": ((0.85, 0.62, 0.04), 0.6, 0.0, {}),
    "wall_cladding": ((0.50, 0.55, 0.60), 0.5, 0.3, {"waves": ("X", 6.0, 0.25)}),
    "wall_cladding_dark": ((0.22, 0.27, 0.33), 0.5, 0.3, {"waves": ("X", 6.0, 0.25)}),
    "roof": ((0.30, 0.31, 0.33), 0.7, 0.2, {"waves": ("Y", 4.0, 0.15)}),
    "skylight": ((0.58, 0.64, 0.70), 0.2, 0.0, {}),
    "door_roller": ((0.30, 0.34, 0.40), 0.5, 0.4, {"waves": ("Z", 9.0, 0.3)}),
    "dock_bumper": ((0.04, 0.04, 0.04), 0.9, 0.0, {}),
    "glass_dark": ((0.04, 0.06, 0.08), 0.12, 0.2, {}),
    "metal_gray": ((0.36, 0.37, 0.38), 0.45, 0.8, {}),
    "hvac": ((0.62, 0.63, 0.62), 0.5, 0.5, {}),
    "fence_mesh": ((0.50, 0.52, 0.53), 0.5, 0.6, {"alpha": 0.35}),
    "fence_post": ((0.22, 0.28, 0.24), 0.5, 0.5, {}),
    "restricted_yellow": ((0.90, 0.68, 0.05), 0.5, 0.2, {}),
    "sign_red": ((0.70, 0.06, 0.05), 0.5, 0.0, {}),
    "container_red": ((0.45, 0.12, 0.08), 0.6, 0.4, {"waves": ("X", 10.0, 0.2)}),
    "container_blue": ((0.10, 0.22, 0.42), 0.6, 0.4, {"waves": ("X", 10.0, 0.2)}),
    "container_green": ((0.15, 0.32, 0.18), 0.6, 0.4, {"waves": ("X", 10.0, 0.2)}),
    "wood_pallet": ((0.45, 0.33, 0.20), 0.8, 0.0, {}),
    "cardboard": ((0.55, 0.42, 0.26), 0.8, 0.0, {}),
    "tree_trunk": ((0.20, 0.14, 0.09), 0.9, 0.0, {}),
    "tree_crown": ((0.12, 0.22, 0.08), 0.9, 0.0, {"noise": (0.9, (0.07, 0.15, 0.05), (0.16, 0.28, 0.10))}),
    "van_white": ((0.82, 0.83, 0.84), 0.35, 0.1, {}),
    "car_blue": ((0.04, 0.12, 0.45), 0.3, 0.6, {}),
    "trim_dark": ((0.05, 0.05, 0.055), 0.6, 0.2, {}),
    "tyre": ((0.02, 0.02, 0.02), 0.85, 0.0, {}),
    "headlight": ((0.90, 0.90, 0.85), 0.2, 0.3, {}),
    "taillight": ((0.55, 0.02, 0.02), 0.3, 0.0, {}),
    "vest_orange": ((1.00, 0.33, 0.02), 0.6, 0.0, {}),
    "vest_yellow": ((0.82, 0.90, 0.05), 0.6, 0.0, {}),
    "reflective": ((0.80, 0.80, 0.80), 0.3, 0.5, {}),
    "trousers": ((0.07, 0.08, 0.11), 0.8, 0.0, {}),
    "shirt": ((0.14, 0.19, 0.28), 0.8, 0.0, {}),
    "skin": ((0.55, 0.39, 0.29), 0.6, 0.0, {}),
    "helmet_white": ((0.90, 0.90, 0.88), 0.4, 0.0, {}),
    "boots": ((0.10, 0.07, 0.05), 0.8, 0.0, {}),
}


def _new_material(
    name: str, rgb: Sequence[float], roughness: float, metallic: float, opts: dict
) -> bpy.types.Material:
    mat = bpy.data.materials.new(f"AEGIS_{name}")
    mat.use_nodes = True
    mat.diffuse_color = (*rgb, 1.0)
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (*rgb, 1.0)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    coords = None
    if "noise" in opts or "waves" in opts:
        coords = nodes.new("ShaderNodeTexCoord")
    if "noise" in opts:
        scale, dark, light = opts["noise"]
        noise = nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = scale
        noise.inputs["Detail"].default_value = 6.0
        ramp = nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].color = (*dark, 1.0)
        ramp.color_ramp.elements[1].color = (*light, 1.0)
        links.new(coords.outputs["Object"], noise.inputs["Vector"])
        links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
        links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    if "waves" in opts:
        axis, scale, strength = opts["waves"]
        wave = nodes.new("ShaderNodeTexWave")
        wave.wave_type = "BANDS"
        wave.bands_direction = axis
        wave.inputs["Scale"].default_value = scale
        bump = nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = strength
        links.new(coords.outputs["Object"], wave.inputs["Vector"])
        links.new(wave.outputs["Fac"], bump.inputs["Height"])
        links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    if "alpha" in opts:
        bsdf.inputs["Alpha"].default_value = opts["alpha"]
        if hasattr(mat, "surface_render_method"):
            mat.surface_render_method = "DITHERED"
        elif hasattr(mat, "blend_method"):
            mat.blend_method = "HASHED"
    return mat


class Materials:
    """Lazily created procedural material library."""

    def __init__(self) -> None:
        self._cache: dict[str, bpy.types.Material] = {}

    def __getitem__(self, name: str) -> bpy.types.Material:
        if name not in self._cache:
            rgb, rough, metal, opts = MATERIAL_SPECS[name]
            self._cache[name] = _new_material(name, rgb, rough, metal, opts)
        return self._cache[name]


# ------------------------------------------------------------------------- mesh builder


class MeshBuilder:
    """Accumulates primitives into one bmesh, with per-primitive materials."""

    def __init__(self, materials: Materials) -> None:
        self.bm = bmesh.new()
        self.materials = materials
        self.slots: list[str] = []

    def _slot(self, material: str) -> int:
        if material not in self.slots:
            self.slots.append(material)
        return self.slots.index(material)

    def _assign(self, verts: Sequence[bmesh.types.BMVert], material: str) -> None:
        index = self._slot(material)
        for face in {f for v in verts for f in v.link_faces}:
            face.material_index = index

    @staticmethod
    def _matrix(
        center: Sequence[float],
        rot_z: float = 0.0,
        scale: Sequence[float] = (1, 1, 1),
        pre: Matrix | None = None,
    ) -> Matrix:
        m = Matrix.Translation(Vector(center)) @ Matrix.Rotation(rot_z, 4, "Z")
        if pre is not None:
            m = m @ pre
        return m @ Matrix.Diagonal((*scale, 1.0))

    def box(self, center: Sequence[float], size: Sequence[float], material: str, rot_z: float = 0.0) -> None:
        res = bmesh.ops.create_cube(self.bm, size=1.0, matrix=self._matrix(center, rot_z, size))
        self._assign(res["verts"], material)

    def box_minmax(self, lo: Sequence[float], hi: Sequence[float], material: str) -> None:
        center = [(a + b) / 2 for a, b in zip(lo, hi, strict=True)]
        size = [b - a for a, b in zip(lo, hi, strict=True)]
        self.box(center, size, material)

    def cylinder(
        self,
        center: Sequence[float],
        radius: float,
        depth: float,
        material: str,
        axis: str = "Z",
        segments: int = 12,
        rot_z: float = 0.0,
        radius_top: float | None = None,
    ) -> None:
        pre = {
            "Z": None,
            "X": Matrix.Rotation(math.pi / 2, 4, "Y"),
            "Y": Matrix.Rotation(math.pi / 2, 4, "X"),
        }[axis]
        res = bmesh.ops.create_cone(
            self.bm,
            cap_ends=True,
            cap_tris=False,
            segments=segments,
            radius1=radius,
            radius2=radius if radius_top is None else radius_top,
            depth=depth,
            matrix=self._matrix(center, rot_z, pre=pre),
        )
        self._assign(res["verts"], material)

    def sphere(
        self,
        center: Sequence[float],
        radius: float,
        material: str,
        scale: Sequence[float] = (1, 1, 1),
        segments: int = 12,
        rings: int = 8,
    ) -> None:
        res = bmesh.ops.create_uvsphere(
            self.bm,
            u_segments=segments,
            v_segments=rings,
            radius=radius,
            matrix=self._matrix(center, 0.0, scale),
        )
        self._assign(res["verts"], material)

    def to_object(self, name: str, collection: bpy.types.Collection) -> bpy.types.Object:
        mesh = bpy.data.meshes.new(name)
        self.bm.normal_update()
        self.bm.to_mesh(mesh)
        self.bm.free()
        for slot in self.slots:
            mesh.materials.append(self.materials[slot])
        mesh.update()
        obj = bpy.data.objects.new(name, mesh)
        collection.objects.link(obj)
        return obj


# ------------------------------------------------------------------------------ actors


def _worker(mb: MeshBuilder, vest: str) -> None:
    for side in (-1, 1):
        mb.box((0.0, side * 0.1, 0.41), (0.15, 0.15, 0.82), "trousers")
        mb.box((0.04, side * 0.1, 0.05), (0.27, 0.14, 0.10), "boots")
        mb.box((0.0, side * 0.29, 1.10), (0.12, 0.11, 0.62), "shirt")
        mb.box((0.0, side * 0.29, 0.76), (0.10, 0.10, 0.08), "skin")
    mb.box((0.0, 0.0, 1.12), (0.27, 0.47, 0.62), vest)
    mb.box((0.0, 0.0, 1.0), (0.275, 0.475, 0.05), "reflective")
    mb.box((0.0, 0.0, 1.22), (0.275, 0.475, 0.05), "reflective")
    mb.box((0.0, 0.0, 1.46), (0.10, 0.10, 0.06), "skin")
    mb.sphere((0.0, 0.0, 1.58), 0.115, "skin", segments=10, rings=6)
    mb.cylinder((0.0, 0.0, 1.66), 0.135, 0.06, "helmet_white", segments=12)
    mb.sphere((0.0, 0.0, 1.68), 0.125, "helmet_white", scale=(1, 1, 0.55), segments=10, rings=6)
    mb.box((0.11, 0.0, 1.64), (0.07, 0.22, 0.02), "helmet_white")


def _wheels(mb: MeshBuilder, xs: Sequence[float], y: float, radius: float, width: float) -> None:
    for x in xs:
        for side in (-1, 1):
            mb.cylinder((x, side * y, radius), radius, width, "tyre", axis="Y", segments=16)
            mb.cylinder(
                (x, side * (y + width / 2 + 0.005), radius),
                radius * 0.55,
                0.01,
                "metal_gray",
                axis="Y",
                segments=12,
            )


def _van(mb: MeshBuilder) -> None:
    mb.box_minmax((-3.0, -1.04, 0.45), (1.2, 1.04, 2.6), "van_white")  # cargo box
    mb.box_minmax((1.2, -1.0, 0.45), (2.95, 1.0, 1.95), "van_white")  # cab
    mb.box_minmax((2.62, -0.95, 1.2), (3.0, 0.95, 1.85), "glass_dark")  # windscreen
    mb.box_minmax((1.55, -1.01, 1.25), (2.5, 1.01, 1.85), "glass_dark")  # side windows
    mb.box_minmax((2.95, -1.02, 0.35), (3.05, 1.02, 0.7), "trim_dark")  # front bumper
    mb.box_minmax((-3.08, -1.04, 0.35), (-2.98, 1.04, 0.6), "trim_dark")  # rear bumper
    mb.box_minmax((-3.02, -0.02, 0.65), (-2.99, 0.02, 2.5), "trim_dark")  # rear door split
    for side in (-1, 1):
        mb.box((3.0, side * 0.75, 0.85), (0.06, 0.28, 0.14), "headlight")
        mb.box((-3.02, side * 0.9, 1.1), (0.05, 0.14, 0.4), "taillight")
    mb.box_minmax((-3.0, -1.045, 0.45), (1.2, 1.045, 0.58), "trim_dark")  # side skirt
    _wheels(mb, (-1.95, 1.95), 0.9, 0.36, 0.26)


def _car(mb: MeshBuilder) -> None:
    mb.box_minmax((-2.25, -0.9, 0.3), (2.25, 0.9, 0.92), "car_blue")  # lower body
    mb.box_minmax((1.25, -0.88, 0.92), (2.2, 0.88, 1.0), "car_blue")  # bonnet
    mb.box_minmax((-2.2, -0.88, 0.92), (-1.45, 0.88, 1.02), "car_blue")  # boot lid
    mb.box_minmax((-1.45, -0.8, 0.92), (1.25, 0.8, 1.38), "glass_dark")  # glasshouse
    mb.box_minmax((-1.2, -0.78, 1.38), (0.95, 0.78, 1.45), "car_blue")  # roof
    mb.box_minmax((2.24, -0.9, 0.3), (2.3, 0.9, 0.5), "trim_dark")
    mb.box_minmax((-2.3, -0.9, 0.3), (-2.24, 0.9, 0.5), "trim_dark")
    for side in (-1, 1):
        mb.box((2.26, side * 0.66, 0.72), (0.05, 0.3, 0.1), "headlight")
        mb.box((-2.26, side * 0.66, 0.78), (0.05, 0.3, 0.1), "taillight")
    _wheels(mb, (-1.4, 1.4), 0.8, 0.32, 0.22)


ACTOR_MODELS = {
    "worker_hivis_orange": lambda mb: _worker(mb, "vest_orange"),
    "worker_hivis_yellow": lambda mb: _worker(mb, "vest_yellow"),
    "delivery_van": _van,
    "passenger_car": _car,
}


def build_actor(
    model: str, name: str, materials: Materials, collection: bpy.types.Collection
) -> bpy.types.Object:
    if model not in ACTOR_MODELS:
        raise KeyError(f"no procedural model named {model!r}; known: {sorted(ACTOR_MODELS)}")
    mb = MeshBuilder(materials)
    ACTOR_MODELS[model](mb)
    obj = mb.to_object(name, collection)
    obj["aegis_role"] = "actor"
    return obj
