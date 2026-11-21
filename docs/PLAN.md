> Original design, approved 2026-11-21. Kept for reference; current state is in STATUS.md, settled choices in DECISIONS.md.

# tapetrace — KiCad board → raised-trace printable PCB (copper-tape method)

## Context

The user wants a program that turns a PCB design file into a 3D-printable STL. The STL is a plastic board with raised ridges for traces and pads. Copper tape goes over the ridges and is cut along their edges by hand. Through-hole parts are inserted from the flat back and soldered to the tape. Traces must be 1.5–2 mm wide so the tape is easy to apply and cut by hand. Spacing between parts can grow, but pin clusters must keep their exact geometry, with Arduino-style 2.54 mm arrays as the benchmark. No parameter may be hard-coded, because a front end with customization will come later.

**Reality check (2026-11-21): the method exists, the tool doesn't.**
- QZW Labs (Hackaday, Jan 2026) and Raccoon Lab (Hackaday, May 2026) do this by hand: they design in KiCad with 2 mm traces, extrude the traces in Fusion, then apply tape and cut. No tool, no re-routing.
- PCB Forge (castpixel, itch.io, closed-source web tool) takes a hand-drawn SVG and makes recessed channels plus a press mold. It reads no PCB files and doesn't re-route.
- Gerber→STL tools (gerb2stl, gerber_to_scad, pcb-to-stencil, svg2stl) make solder stencils or resin-exposure masks, not tape boards.
- So the new part is reading a real design, re-spacing and re-routing it for tape-width traces while keeping pin geometry, and writing the STL.

**Decisions made:**
- Input v1 is KiCad `.kicad_pcb`, read by a pure-Python parser. KiCad isn't installed here.
- Other formats are converted with KiCad 10's own importers: Eagle, Altium, EasyEDA, CADSTAR, Fabmaster, and (new in KiCad 10) Allegro, PADS and gEDA.
- Gerber + drill files come later and only in as-is mode, because Gerbers carry no netlist or footprints.

## Physical decisions the whole design depends on

1. **Mirroring.** The ridge side is the solder side, so looking at the flat (component) side must match KiCad's top view.
   - All 2D work happens in KiCad's frame.
   - Export applies one transform that mirrors X when ridges are printed facing up.
   - The `component_side` setting (default `flat`) controls this.
   - If this is wrong, DIPs and headers still fit but come out mirror-imaged.
2. **Lead length limits thickness.** Header, socket and DIP tails are about 3 mm long.
   - Default total height at a pad is 2.0 mm: base 1.2 + ridge 0.8.
   - A check warns when `lead_length − min_protrusion` is less than the total height.
   - An optional stiffening rim on the component side keeps clear of part footprints.
3. **Widths on a 2.54 mm grid.**
   - Trace width 1.7 mm, inside the user's 1.5–2 range, leaves 0.84 mm between traces on a 2.54 grid.
   - Two spacing rules: `min_gap` 0.6 mm is a hard limit (what FDM and a knife can do); `clearance` 0.8 mm is a soft preference that costs extra to break.
   - Narrow gaps are the easy case: one knife cut down a 0.6–0.8 mm slot isolates both sides, and the slot walls guide the blade.
4. **One copper layer, so jumpers are a normal part of the design.** Spreading parts out can't remove crossings the circuit forces.
   - Unroutable crossings become insulated jumper wires on the component side, through two extra pads.
   - Jumper spans match pre-bent jumper kits: 5.08 / 7.62 / 10.16 / 12.7 mm.
   - Spacing stops growing once the jumper count stops falling.
5. **Only pads and holes block routing on the ridge side.** Running traces under a part's body is the classic single-sided trick. Part outlines (courtyards) only block jumper holes and wires.
6. **Rigid groups.**
   - Every footprint keeps its pad geometry exactly.
   - Connector footprints are locked together as one group when they have a J/P/CN reference or a `Connector_*` library, face the same way, sit close together, and have pad offsets that are multiples of 0.254 mm (10 mil).
   - The 10 mil rule, rather than a 2.54 mm lattice, is because the Uno shield's D7–D8 gap is 160 mil.
   - Config can add or override groups, and the report always lists the groups found.

## Architecture: uv project at `~/tapetrace`

```
tapetrace/  pyproject.toml  uv.lock  README.md
 src/tapetrace/
   cli.py          tapetrace convert|coupon|schema   (--config x.toml, --set route.trace_width=2.0)
   config.py       pydantic v2 tree: printer / process / placement / route / output; None = derive
   model.py        BoardModel: components, pads (kind THT|SMD|NPTH, drill, oval, offset, net), nets by name,
                   outline + cutouts, rigid_group_id; jumpers = virtual 2-pad components
   sexpr.py        own lossless S-expr parser/serializer (~60 lines; quoted vs bare tokens kept)
   ingest/kicad.py     .kicad_pcb v6–v10 → BoardModel;  ingest/outline.py  Edge.Cuts → polygon
   adapt/groups.py     rigid-group detection;  adapt/place.py  scale + snap + compaction
   route/lattice.py    grid graph (scipy.sparse), keep-out sampling
   route/router.py     net ordering, tree growth, jumper edges, negotiated congestion (M4)
   route/smooth.py     pull paths taut, merge collinear segments, exact re-check
   rules.py        pad sizing from local pitch, hole compensation, height rounding to layer height
   copper.py       shapely copper per net (traces + regenerated pads)
   drc.py          independent checker (not shared with router)
   solid.py        shapely → manifold3d CrossSection → plate + ridges + polyholes + back-side engraving
   coupon.py       calibration coupon generator
   export/{stl,svg,report,preview}.py
 tests/{fixtures/,data/,test_*.py}
```

**Config.**
- pydantic v2 gives `tapetrace schema` → JSON Schema for the future front end.
- Every field has units, limits and a description.
- `--set` takes dotted overrides; values are parsed with `tomllib`.
- The report includes the fully resolved config.
- Profiles are TOML files; `default.toml` = 0.4 mm nozzle, 0.2 mm layers, 219×219 bed.

**Defaults (all config, nothing hard-coded):**

| Parameter | Default |
|---|---|
| trace_width | 1.7 |
| min_gap / clearance | 0.6 / 0.8 |
| pad_max | 2.6 (circle cut to the pad's share of space within its group, shrunk by min_gap/2) |
| min_ring | 0.3 |
| raise_height / base_thickness | 0.8 / 1.2, vertical walls |
| hole | KiCad drill + 0.2, minimum 0.9, octagonal |
| routing grid / placement snap / part margin / board-edge clearance | 0.635 / 2.54 / 1.27 / 1.0 |
| jumper cost | ≈ 40 mm of trace |
| smd_min_pitch | 2.0 (1206/MELF OK, SOIC opt-in, finer → warning, part not supported) |
| bed | 219 × 219 |

**KiCad parser pitfalls to handle:**
- Reference designators: v6/7 `fp_text reference` vs v8+ `property "Reference"`.
- Booleans: `(hide yes)` vs bare `hide`.
- Nets: numbered table vs name-only (confirm with a real v10 file).
- Pad position: pad `at` x,y are local to the footprint; the pad angle is absolute; absolute position = footprint position + R(θ)·local in KiCad's Y-down frame.
- Back-side footprints are stored already flipped, so never mirror twice.
- Drills: `drill oval` and `offset` (rotated with the pad).
- Pad types: `np_thru_hole` becomes a plain hole; skip `connect` pads and `dnp`/`board_only` parts; merge nets across net-tie footprints.
- Pad shapes: roundrect, trapezoid, custom and padstack only need centre, drill and bounding box, except in as-is mode, where custom pads use a convex hull.
- Outline: `gr_line`, `gr_arc`, `gr_circle`, `gr_rect`, `gr_poly` with arcs, and `fp_*` items on Edge.Cuts. Turn arcs into segments, snap endpoints, then `shapely.polygonize`: the largest loop is the outline, the rest are cutouts.
- Tracks can be arcs.
- Build connections from pad nets, not tracks, so nets joined only by a copper pour are kept.

**Placement (adapt/place.py).**
1. Keep the largest rigid group fixed.
2. Binary-search the smallest uniform scale at which the enlarged courtyards no longer overlap.
3. Snap each group's pin 1 to the routing grid.
4. Clean up with horizontal and vertical compaction that keeps the original left/right/above/below order (longest paths on constraint graphs). This is deterministic and needs no force-directed spreading.
5. An outer loop grows spacing while the jumper count keeps falling and the board fits the bed (tries 0° and 90°).

**Router (own code, no Java).**
- **Search:** `scipy.sparse.csgraph.dijkstra` on a grid graph cropped to each connection's bounding box plus a margin. Searching from several start points at once (`min_only=True`) grows each net's tree from everything already routed.
- **Jumpers:** straight edges of the configured spans with cost J + α·L. Both ends must have room for a jumper pad outside part outlines.
- **Keep-outs:** computed as exact shapes (shapely buffer of other nets' copper by min_gap + w/2) and sampled at grid nodes with `shapely.contains_xy`. The band between min_gap and clearance adds soft cost.
- **Pads:** any node inside a pad counts as reaching it, followed by a straight stub to the pad centre. This handles metric-pitch parts that sit off the grid.
- **Clean-up:** paths are pulled taut and re-checked exactly against an STRtree.
- **Order:** nets route shortest first. M4 adds negotiated congestion (history + present cost) and bend cost, because every corner is one more knife turn.

**Geometry.**
- Plate from the board outline, or the expanded bounding box plus margin if the original outline no longer fits.
- Ridges for traces and pads, octagonal through-holes, jumper pads and holes.
- Back side (bed side) gets engraved part outlines and reference names using an embedded Hershey stroke font; lines at least 0.8 mm wide and 0.4–0.6 mm deep.
- Heights are rounded to whole layers.
- Printed ridges-up, no supports.

**Outputs** (`outdir/`):
- `board.stl`
- `copper_ridge_side.svg`, also usable as a vinyl-cutter template
- `report.md` / `report.json`: scale, groups, jumpers, warnings, resolved config, and a continuity checklist of pairs that should and shouldn't beep
- `preview/viewer.html` + `viewer_data.js`, offline. Reuse the raw-WebGL, base64-mesh pattern from `~/stl/hinged_cover/preview/viewer.html` and `hinged_cover.py:795-830` (no three.js and no network). Layer toggles: ridges, holes, jumpers, component-side guide.

## Milestones (each ends with something printable)

- **M0, calibration coupon** (`tapetrace coupon`). One plate with:
  - holes from 0.8 to 1.4 mm;
  - ridge heights 0.6–1.2 mm;
  - slot widths 0.5–1.2 mm;
  - 1×8 and 2×8 header rows and a DIP-8 footprint;
  - trace widths 1.4–2.0 mm.

  Also builds config, rules, solid and STL export. Print it and tune the defaults.
- **M1, as-is mode.** Parser, outline and mirroring, plus finding the single copper layer that has tracks (an error lists tracks on the other layer). Exports STL, SVG and report, and runs the design-rule checker in report-only mode. Boards already designed with wide traces, the QZW/Raccoon way, work at this point.
- **M2, routing on the original placement.** Regenerated pads, one-net-at-a-time routing with jumper edges, design-rule check and continuity checklist.
- **M3, placement adaptation.** Rigid groups, scale, snap, compaction, and the outer loop that fits the bed and minimises jumpers.
- **M4, polish.** Negotiated congestion and bend cost, component-side assembly guide, `preview/viewer.html`, and KiCad write-back by editing the parsed tree, so the user can hand-fix in KiCad and re-run as-is.
- **M5, extras.** Gerber/Excellon as-is (via the `[gerber]` extra, gerbonara) and SMD parts.

## Dependencies

- **Runtime:** numpy, scipy, shapely ≥2.1, manifold3d ≥3.5, trimesh, pydantic ≥2.12. Standard library `tomllib` and `argparse` cover the rest.
- **Dev:** pytest, hypothesis, ruff.
- Python 3.14 wheels exist for all compiled packages (checked by the design review on PyPI).
- No kiutils (stale since Feb 2024), no scikit-image, no Java.

## Verification

- **Parser ground truth without KiCad:**
  - Download open-source boards as test data, each into its own new directory and parsed as data only. Use KiCad demo boards such as `ecc83` and `pic_programmer` at the 6.0–10.0 tags, plus repos that commit their drill files.
  - Every version of the same board must produce an identical BoardModel.
  - Parsed THT pad centres must match the Excellon drill hits.
  - Parsing then re-serialising a file must reproduce the same tree.
- **Rigid groups:** property tests (hypothesis) check that pad distances inside groups survive placement to within 1e-6 mm, and that 2.54-pitch pads land on grid nodes.
- **Synthetic fixtures:**
  - a Nano carrier (2×15 at 15.24 mm row spacing + DIP-8 + resistors + LED);
  - Uno shield headers (with the 160 mil gap);
  - a two-pin net, which must route straight with no jumpers;
  - the "three utilities" graph K3,3, which can't be drawn without a crossing, so exactly one jumper is optimal;
  - a header fan-out.
- **Independent design-rule check:**
  - gap between different nets ≥ min_gap (STRtree);
  - width ≥ trace_width (shrink then re-grow; anything that disappears is too thin);
  - every net connected (union-find across copper and jumpers);
  - no copper touching two nets' pads.
- **Mesh:** manifold status OK, watertight, the number of through-holes in the solid equals the expected hole count, heights correct, fits the bed.
- **Mirroring:** an asymmetric test footprint with a pin-1 marker reads correctly from the component side.
- **Determinism:** two runs produce identical output bytes; snapshot SVGs and reports.
- **Physical:**
  1. Print the M0 coupon and tune the defaults.
  2. Print a Nano carrier.
  3. Fit an Arduino Nano and a DIP socket.
  4. Apply tape, cut, and check the continuity checklist with a multimeter.
  5. Print in PETG, or solder fast with flux (PLA softens around 60 °C).
