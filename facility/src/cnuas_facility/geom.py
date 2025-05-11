"""USD geometry and material helpers.

Small, boring primitives. Everything the campus is built from is a box, a
cylinder, a ground plane or a point instancer, which is deliberate: the value
of this twin is in the arrangement, the naming and the numbers, not in the
modelling. Detailed vendor geometry can be referenced in later by pointing a
prototype prim at a SimReady asset.
"""

from __future__ import annotations

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt


def define_xform(stage: Usd.Stage, path: str, translate: tuple[float, float, float] | None = None,
                 rotate_z: float | None = None) -> UsdGeom.Xform:
    """An Xform, optionally translated and rotated about Z."""
    xform = UsdGeom.Xform.Define(stage, path)
    if translate is not None:
        xform.AddTranslateOp().Set(Gf.Vec3d(*translate))
    if rotate_z:
        xform.AddRotateZOp().Set(float(rotate_z))
    return xform


def box(
    stage: Usd.Stage,
    path: str,
    *,
    size: tuple[float, float, float],
    center: tuple[float, float, float],
    material: UsdShade.Material | None = None,
) -> UsdGeom.Cube:
    """An axis-aligned box of ``size`` metres centred on ``center``."""
    cube = UsdGeom.Cube.Define(stage, path)
    cube.CreateSizeAttr(1.0)
    cube.CreateExtentAttr(Vt.Vec3fArray([Gf.Vec3f(-0.5, -0.5, -0.5), Gf.Vec3f(0.5, 0.5, 0.5)]))

    prim = cube.GetPrim()
    xform = UsdGeom.Xformable(prim)
    xform.AddTranslateOp().Set(Gf.Vec3d(*center))
    xform.AddScaleOp().Set(Gf.Vec3f(*size))

    if material is not None:
        bind(prim, material)
    return cube


def slab(
    stage: Usd.Stage,
    path: str,
    *,
    rect,
    thickness: float,
    z: float = 0.0,
    material: UsdShade.Material | None = None,
) -> UsdGeom.Cube:
    """A horizontal slab covering ``rect``, sitting with its base at ``z``."""
    return box(
        stage,
        path,
        size=(rect.w, rect.d, thickness),
        center=(rect.cx, rect.cy, z + thickness / 2.0),
        material=material,
    )


def volume(
    stage: Usd.Stage,
    path: str,
    *,
    rect,
    height: float,
    z: float = 0.0,
    material: UsdShade.Material | None = None,
) -> UsdGeom.Cube:
    """The volume of a room or a building wing, standing on ``z``."""
    return box(
        stage,
        path,
        size=(rect.w, rect.d, height),
        center=(rect.cx, rect.cy, z + height / 2.0),
        material=material,
    )


def ellipse_pad(
    stage: Usd.Stage,
    path: str,
    *,
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    depth: float = 2.0,
    z: float = 0.0,
    material: UsdShade.Material | None = None,
) -> UsdGeom.Cylinder:
    """An elliptical body, used for the retention ponds."""
    cyl = UsdGeom.Cylinder.Define(stage, path)
    cyl.CreateAxisAttr(UsdGeom.Tokens.z)
    cyl.CreateRadiusAttr(1.0)
    cyl.CreateHeightAttr(1.0)
    cyl.CreateExtentAttr(Vt.Vec3fArray([Gf.Vec3f(-1, -1, -0.5), Gf.Vec3f(1, 1, 0.5)]))

    prim = cyl.GetPrim()
    xform = UsdGeom.Xformable(prim)
    xform.AddTranslateOp().Set(Gf.Vec3d(cx, cy, z - depth / 2.0))
    xform.AddScaleOp().Set(Gf.Vec3f(rx, ry, depth))

    if material is not None:
        bind(prim, material)
    return cyl


def ground_plane(
    stage: Usd.Stage,
    path: str,
    *,
    width: float,
    depth: float,
    z: float = 0.0,
    material: UsdShade.Material | None = None,
) -> UsdGeom.Mesh:
    """A single quad for the site. A mesh rather than a scaled cube so the
    ground has no thickness to z-fight with everything standing on it."""
    mesh = UsdGeom.Mesh.Define(stage, path)
    mesh.CreatePointsAttr(
        Vt.Vec3fArray([
            Gf.Vec3f(0.0, 0.0, z),
            Gf.Vec3f(width, 0.0, z),
            Gf.Vec3f(width, depth, z),
            Gf.Vec3f(0.0, depth, z),
        ])
    )
    mesh.CreateFaceVertexCountsAttr(Vt.IntArray([4]))
    mesh.CreateFaceVertexIndicesAttr(Vt.IntArray([0, 1, 2, 3]))
    mesh.CreateExtentAttr(Vt.Vec3fArray([Gf.Vec3f(0, 0, z), Gf.Vec3f(width, depth, z)]))
    mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)

    if material is not None:
        bind(mesh.GetPrim(), material)
    return mesh


def point_instancer(
    stage: Usd.Stage,
    path: str,
    *,
    prototypes: list[str],
    positions: list[tuple[float, float, float]],
    proto_indices: list[int] | None = None,
    orientations: list[float] | None = None,
) -> UsdGeom.PointInstancer:
    """Scatter many copies of a prototype.

    This is how the tree planting and the plant yards are built. A hundred
    generators as a hundred prims would bloat the stage for no benefit, because
    nothing needs to address one of them individually.
    """
    instancer = UsdGeom.PointInstancer.Define(stage, path)
    instancer.CreatePrototypesRel().SetTargets([Sdf.Path(p) for p in prototypes])
    instancer.CreatePositionsAttr(Vt.Vec3fArray([Gf.Vec3f(*p) for p in positions]))
    instancer.CreateProtoIndicesAttr(
        Vt.IntArray(proto_indices if proto_indices is not None else [0] * len(positions))
    )

    if orientations is not None:
        quats = []
        for yaw in orientations:
            rot = Gf.Rotation(Gf.Vec3d(0, 0, 1), yaw).GetQuat()
            imag = rot.GetImaginary()
            quats.append(Gf.Quath(float(rot.GetReal()), float(imag[0]), float(imag[1]), float(imag[2])))
        instancer.CreateOrientationsAttr(Vt.QuathArray(quats))

    return instancer


# --- Materials -------------------------------------------------------------


def make_material(
    stage: Usd.Stage,
    path: str,
    *,
    colour: tuple[float, float, float],
    roughness: float = 0.6,
    metallic: float = 0.0,
    opacity: float = 1.0,
    emissive: tuple[float, float, float] | None = None,
) -> UsdShade.Material:
    """A UsdPreviewSurface material, which every USD renderer understands."""
    material = UsdShade.Material.Define(stage, path)
    shader = UsdShade.Shader.Define(stage, f"{path}/Surface")
    shader.CreateIdAttr("UsdPreviewSurface")
    shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*colour))
    shader.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(roughness)
    shader.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(metallic)
    if opacity < 1.0:
        shader.CreateInput("opacity", Sdf.ValueTypeNames.Float).Set(opacity)
    if emissive is not None:
        shader.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*emissive))

    material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")
    return material


PALETTE: dict[str, dict] = {
    "Grass": dict(colour=(0.24, 0.42, 0.18), roughness=0.95),
    "Meadow": dict(colour=(0.35, 0.48, 0.20), roughness=0.95),
    "Water": dict(colour=(0.09, 0.24, 0.38), roughness=0.08, metallic=0.1),
    "Concrete": dict(colour=(0.62, 0.62, 0.60), roughness=0.9),
    "Asphalt": dict(colour=(0.16, 0.16, 0.17), roughness=0.85),
    "Shell": dict(colour=(0.72, 0.74, 0.78), roughness=0.55, opacity=0.18),
    "WhiteSpace": dict(colour=(0.86, 0.88, 0.92), roughness=0.4),
    "Electrical": dict(colour=(0.82, 0.55, 0.15), roughness=0.6),
    "Mechanical": dict(colour=(0.20, 0.55, 0.68), roughness=0.6),
    "Network": dict(colour=(0.45, 0.35, 0.72), roughness=0.6),
    "Support": dict(colour=(0.55, 0.57, 0.60), roughness=0.7),
    "RackAI": dict(colour=(0.10, 0.11, 0.13), roughness=0.45),
    "RackCnuas": dict(colour=(0.06, 0.52, 0.36), roughness=0.45, emissive=(0.02, 0.16, 0.11)),
    "Plant": dict(colour=(0.70, 0.71, 0.73), roughness=0.5, metallic=0.3),
    "Generator": dict(colour=(0.78, 0.72, 0.45), roughness=0.7),
    "Foliage": dict(colour=(0.16, 0.34, 0.14), roughness=0.9),
    "Trunk": dict(colour=(0.24, 0.17, 0.11), roughness=0.9),
    "Busway": dict(colour=(0.85, 0.68, 0.10), roughness=0.4, metallic=0.4),
    "Containment": dict(colour=(0.85, 0.90, 0.95), roughness=0.15, opacity=0.25),
}


def build_palette(stage: Usd.Stage, scope: str = "/World/Looks") -> dict[str, UsdShade.Material]:
    """Create every material once, under a Looks scope."""
    UsdGeom.Scope.Define(stage, scope)
    return {
        name: make_material(stage, f"{scope}/{name}", **kwargs)
        for name, kwargs in PALETTE.items()
    }


def bind(prim: Usd.Prim, material: UsdShade.Material) -> None:
    UsdShade.MaterialBindingAPI.Apply(prim)
    UsdShade.MaterialBindingAPI(prim).Bind(material)


ROOM_MATERIAL = {
    "white": "WhiteSpace",
    "electrical": "Electrical",
    "mechanical": "Mechanical",
    "network": "Network",
    "support": "Support",
}
