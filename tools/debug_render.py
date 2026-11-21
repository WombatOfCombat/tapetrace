"""Router debug render (KiCad view): colour per net, pad labels, dashed jumpers.

    uv run python tools/debug_render.py board.kicad_pcb out.svg [--set key=value ...]
    ADAPT=1 -> spread parts first (as the pipeline does); CROP=U2.9 or CROP=x0,y0,x1,y1 -> zoom.
"""
import sys, colorsys
from tapetrace.config import load_config
from tapetrace.ingest.kicad import load_kicad
from tapetrace.route.router import make_routed
from tapetrace.geom import as_polys
board_path, out_svg = sys.argv[1], sys.argv[2]
cfg = load_config(None, sys.argv[3:])
b = load_kicad(board_path)
import os
if os.environ.get("ADAPT"):
    from tapetrace.adapt.groups import spread_tight
    from tapetrace.adapt.place import adapt_and_route
    spread_tight(b, cfg)
    lay, _ = adapt_and_route(b, cfg)
else:
    lay, _ = make_routed(b, cfg)
x0, y0, x1, y1 = lay.outline.bounds
if os.environ.get("CROP"):
    pref = os.environ["CROP"]
    if "," in pref:
        x0, y0, x1, y1 = map(float, pref.split(","))
    else:  # centre on a pad label, 30 mm window
        cx, cy = lay.pad_xy[pref]; x0, y0, x1, y1 = cx-15, cy-15, cx+15, cy+15
sc = 10
L = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{(x1-x0+4)*sc}" height="{(y1-y0+4)*sc}" viewBox="{x0-2} {y0-2} {x1-x0+4} {y1-y0+4}" style="background:#fff">']
def path(g):
    d=[]
    for p in as_polys(g):
        for r in [p.exterior,*p.interiors]:
            d.append("M"+" L".join(f"{x:.3f},{y:.3f}" for x,y in r.coords)+"Z")
    return " ".join(d)
L.append(f'<path d="{path(lay.outline)}" fill="#eee" stroke="#999" stroke-width="0.1"/>')
nets = sorted(lay.copper)
for i, n in enumerate(nets):
    r,g,bb = colorsys.hsv_to_rgb((i*0.618)%1, 0.65, 0.85)
    col = f"#{int(r*255):02x}{int(g*255):02x}{int(bb*255):02x}"
    L.append(f'<path d="{path(lay.copper[n])}" fill="{col}" fill-opacity="0.8" fill-rule="evenodd"><title>{n}</title></path>')
for h in lay.holes:
    L.append(f'<path d="{path(h.poly)}" fill="#fff"/>')
for j in lay.jumpers:
    L.append(f'<line x1="{j.a[0]}" y1="{j.a[1]}" x2="{j.b[0]}" y2="{j.b[1]}" stroke="#000" stroke-width="0.3" stroke-dasharray="0.8,0.5"/>')
for lab,(x,y) in lay.pad_xy.items():
    L.append(f'<text x="{x}" y="{y-1.1}" font-size="0.9" text-anchor="middle" fill="#000">{lab}:{lay.pad_net[lab]}</text>')
L.append('</svg>')
open(out_svg,'w').write("\n".join(L))
print({k: v for k, v in lay.stats.items() if k != 'groups'}, lay.warnings[-6:], [(j.net, j.a, j.b) for j in lay.jumpers])
