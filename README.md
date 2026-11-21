# tapetrace

Turn a KiCad board into a 3D-printable plate with raised ridges for the copper-tape method:
print it, lay copper tape over the ridges, cut along the ridge edges, poke the holes through,
insert through-hole parts from the flat side and solder on the tape.

The ridges are tape-friendly by default (1.7 mm traces, ≥ 0.6 mm gaps). tapetrace re-spaces the
parts and re-routes the board on one layer. Pin clusters keep their exact geometry, so DIPs,
headers and Arduino shields still plug in. Crossings the circuit forces become insulated jumper
wires on the component side.

## Install and run

```sh
uv sync
uv run tapetrace coupon -o out/coupon                 # print this first, tune the settings
uv run tapetrace convert board.kicad_pcb -o out/board
uv run tapetrace convert board.kicad_pcb -o out/board --set copper.trace_width=2.0 --set route.mode=reroute
uv run tapetrace schema > settings.schema.json        # every setting: unit, limits, description
```

The exit code is 0 when the independent rule check passes and 2 when it doesn't (the files are
written either way).

Other CAD formats: open them in KiCad 10 (Eagle, Altium, EasyEDA, CADSTAR, Fabmaster, Allegro,
PADS, gEDA importers) and save as `.kicad_pcb`. KiCad 6–10 files are read directly, without
needing KiCad installed.

## Output (`-o DIR`)

| file | what |
|---|---|
| `board.stl` | the plate, ridges up, ready to slice (no supports) |
| `preview/viewer.html` | offline 3D viewer (WebGL2, no network). Has a ridge-side view, a component-side view and the jumper wires |
| `copper_ridge_side.svg` | ridge layout as printed |
| `copper_cut_template.svg` | copper shapes 1:1, for a vinyl/knife cutter |
| `component_side_guide.svg` | part outlines + references, as engraved on the flat side |
| `report.md` / `report.json` | sizes, rule check, jumpers, wires to add by hand, continuity checklist (beep / no-beep pairs), assembly steps, and the full resolved settings |

## Modes

- `route.mode=auto` (default): use the board's own copper if it already meets the tape rules,
  otherwise re-route.
- `as-is`: keep the designed traces on one copper layer (for boards drawn with wide traces).
- `reroute`: always re-route.

When re-routing, `placement.mode=expand` (default) spreads the parts as a set of rigid groups.
Pin 1 of each group snaps to the 2.54 mm grid. Connectors that belong together are locked into
one group: same orientation, close together, offsets on a 10 mil lattice. That covers the Uno's
160 mil gap. The spread stops growing once the jumper count stops falling or the board would
no longer fit the bed. `placement.keep_outline=auto` keeps the original outline while the
parts fit inside it. Shields always keep theirs, and their connectors never move.

Small leaded parts finer than 2.54 mm (TO-92 at 1.27 mm) are spread to 2.54 mm, and the report
says to bend the legs.

## Settings

Everything is a setting: nothing in the geometry or the router is hard-coded. Use
`-c profile.toml` for a TOML file with the same sections, or `--set section.key=value`.
Sections: `printer`, `process`, `copper`, `placement`, `route`, `text`, `output`.

Physical defaults worth knowing:

- **Thickness at the pads:** plate 1.2 + ridge 0.8 = 2.0 mm. Leads must stick through, and the
  report warns when `lead_length − min_protrusion` is less than that.
- **Holes:** drill + 0.2 mm, at least 0.9 mm, octagonal so they print without support.
- **Mirroring:** `process.component_side=flat` mirrors the print so that the flat side, seen from
  where the parts go in, matches KiCad's top view.

## How it works

1. `ingest/kicad.py` parses the board with a lossless S-expression parser: pads, nets,
   courtyards and the Edge.Cuts outline.
2. `adapt/` finds the rigid groups, then handles spreading and snapping.
3. `route/` routes on a lattice with Dijkstra:
   - pads join the lattice through exact exit rays, so off-grid parts still route;
   - jumpers are graph edges of fixed kit spans;
   - paths are pulled taut afterwards;
   - several passes run, each putting the nets that failed first;
   - targeted rip-up and reroute frees pads that other nets have walled in.
4. `drc.py` is an independent checker. It doesn't share code with the router and covers gaps,
   widths, edge clearance, hole rings and connectivity (including through jumpers).
5. `solid.py` builds the plate with manifold3d. `export/` writes the STL, SVGs, reports and
   preview.

## Status

Where work stands, known issues and what comes next: [docs/STATUS.md](docs/STATUS.md).
Settled design choices: [docs/DECISIONS.md](docs/DECISIONS.md). To see every example board next to
its output: `uv run python tools/gallery.py`, then open `out/gallery/index.html`.

## Tests

```sh
tests/fetch_test_data.sh       # KiCad 6–10 demo boards (parser tests skip without them)
uv run pytest -m "not slow"    # ~15 s
uv run pytest                  # + the dense real board (~45 s)
```
