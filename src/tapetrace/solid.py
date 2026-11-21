"""2D layers (print frame, y up) -> one printable solid, ridges up."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import trimesh
from manifold3d import CrossSection, FillRule, Manifold
from shapely.geometry.base import BaseGeometry

from .geom import as_polys


def to_cross_section(g: BaseGeometry | None) -> CrossSection:
    contours = []
    for p in as_polys(g):
        contours.append(np.asarray(p.exterior.coords[:-1], dtype=float))
        contours.extend(np.asarray(r.coords[:-1], dtype=float) for r in p.interiors)
    if not contours:
        return CrossSection()
    return CrossSection(contours, FillRule.EvenOdd)


def extrude(g: BaseGeometry | None, z0: float, h: float) -> Manifold:
    cs = to_cross_section(g)
    if cs.is_empty():
        return Manifold()
    return Manifold.extrude(cs, h).translate((0, 0, z0))


@dataclass
class Layers:
    """Everything needed to build the part, already in the print frame."""
    plate: BaseGeometry                         # board outline incl. cutouts
    ridges: BaseGeometry | None                 # copper ridges (union of all nets)
    holes: BaseGeometry | None                  # through holes
    engrave_bottom: BaseGeometry | None = None  # component-side guide (cut into the bed face)
    engrave_top: BaseGeometry | None = None     # labels cut into the plate top (coupon only)
    rim: BaseGeometry | None = None             # stiffening rim on the ridge side, along the edge
    ridge_heights: list[tuple[BaseGeometry, float]] = field(default_factory=list)  # extra ridges, own height


def build(layers: Layers, base_h: float, ridge_h: float, engrave_depth: float, rim_h: float = 0.0) -> Manifold:
    z_plate = 0.0
    body = extrude(layers.plate, z_plate, base_h)
    if layers.rim is not None and rim_h > 0:
        body = body + extrude(layers.rim, base_h - 0.01, rim_h + 0.01)
    if layers.ridges is not None:
        body = body + extrude(layers.ridges, z_plate + base_h - 0.01, ridge_h + 0.01)
    for g, h in layers.ridge_heights:
        body = body + extrude(g, z_plate + base_h - 0.01, h + 0.01)
    top = z_plate + base_h + max([ridge_h, rim_h] + [h for _, h in layers.ridge_heights]) + 1
    if layers.engrave_top is not None:
        body = body - extrude(layers.engrave_top, z_plate + base_h - engrave_depth, engrave_depth + 0.01)
    if layers.engrave_bottom is not None:
        body = body - extrude(layers.engrave_bottom, z_plate - 1, engrave_depth + 1)
    if layers.holes is not None:
        body = body - extrude(layers.holes, -1, top + 2)
    return body


def to_trimesh(m: Manifold) -> trimesh.Trimesh:
    mesh = m.to_mesh()
    return trimesh.Trimesh(vertices=np.asarray(mesh.vert_properties)[:, :3], faces=np.asarray(mesh.tri_verts),
                           process=False)


def write_stl(m: Manifold, path: str) -> trimesh.Trimesh:
    tm = to_trimesh(m)
    tm.export(path)
    return tm


def mesh_checks(m: Manifold, expect_holes: int | None = None) -> dict:
    tm = to_trimesh(m)
    lo, hi = m.bounding_box()[:3], m.bounding_box()[3:]
    out = {
        "status": str(m.status()),
        "watertight": bool(tm.is_watertight),
        "genus": int(m.genus()),
        "triangles": int(m.num_tri()),
        "size": [round(hi[i] - lo[i], 3) for i in range(3)],
        "volume_cm3": round(m.volume() / 1000, 3),
    }
    if expect_holes is not None:
        out["expected_genus"] = expect_holes
    return out
