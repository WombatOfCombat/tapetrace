"""SVG output at 1:1 scale (mm). Input geometry is in the print frame (y up)."""
from __future__ import annotations

from shapely.geometry.base import BaseGeometry

from ..geom import as_polys


def _path(g: BaseGeometry) -> str:
    d = []
    for p in as_polys(g):
        for ring in [p.exterior, *p.interiors]:
            pts = list(ring.coords)
            d.append("M" + " L".join(f"{x:.4f},{-y:.4f}" for x, y in pts) + " Z")
    return " ".join(d)


def svg_document(layers: list[tuple[BaseGeometry | None, str]], bounds, margin: float = 2.0,
                 title: str = "") -> str:
    """layers: (geometry, style attribute string), drawn in order."""
    x0, y0, x1, y1 = bounds
    w, h = x1 - x0 + 2 * margin, y1 - y0 + 2 * margin
    vb = f"{x0 - margin:.3f} {-(y1 + margin):.3f} {w:.3f} {h:.3f}"
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:.3f}mm" height="{h:.3f}mm" viewBox="{vb}">']
    if title:
        out.append(f"<title>{title}</title>")
    for g, style in layers:
        if g is None or g.is_empty:
            continue
        out.append(f'<path fill-rule="evenodd" {style} d="{_path(g)}"/>')
    out.append("</svg>")
    return "\n".join(out)


def write_svg(path: str, layers, bounds, title: str = "") -> None:
    with open(path, "w") as f:
        f.write(svg_document(layers, bounds, title=title))
