# tapetrace

Turn a KiCad board into 3D-printable plates with raised ridges for the copper-tape method.

The default makes a **two-sided board out of two plates**:
1. Print both plates ridges up, with a 1 mm solid base each and no supports.
2. Tape and cut each plate on its own.
3. Glue them flat face to flat face, with filament dowels for alignment.
4. Insert through-hole parts from the top plate and solder.

Copper changes sides in two ways:
- **Bridges:** a wire through a hole, soldered on both plates.
- **Component-side joints:** a pin soldered on the top plate too. This is only done on pins the
  part body doesn't cover, read from KiCad's Fab outline. Covered pins (headers, sockets, LEDs)
  use bridges instead.

Both cost work, so the router avoids them when it can.

`process.sides=1` gives the original single plate, where crossings become insulated jumper wires
on the component side.

**The design's own tracks come first.**
- If the board already meets the tape rules (1.7 mm traces, ≥ 0.6 mm gaps), it is used as designed.
- Otherwise every track that still works once widened is kept.
- Only the rest is re-routed, along the original paths where they fit.
- Parts stay where the design put them if everything connects that way. Otherwise they are spread,
  but pin clusters keep their exact geometry, so DIPs, headers and Arduino shields still plug in.

## The app

```sh
./install.sh                 # Linux, any distribution, no root: CLI + app launcher entry + offline page
tapetrace gui [board.kicad_pcb]
./install.sh --uninstall     # removes exactly what it installed (--purge also deletes finished runs)
```

`install.sh` uses [uv](https://docs.astral.sh/uv/) when it is there (uv fetches its own Python), or
`python3` 3.12+ with a virtual environment. If neither is there it offers to install uv, and only
does so if you say yes.

`tapetrace gui` is a local app.
- **How it runs:** a small server on 127.0.0.1 (standard library only), shown in a frameless
  window by any Chromium-family browser (`--app`), or in your default browser.
  - Each launch has its own access token.
  - Closing the window quits the app (`gui.idle_timeout_s`), unless a run is still going.
  - `TAPETRACE_BROWSER` picks the browser.
- **Settings:** every setting is listed with its unit, limits, default and help text on hover.
  - Settings changed from their defaults are marked `*`.
  - Profiles save and load as `.toml`, the same files `tapetrace convert -c` reads.
  - `[copy command]` gives the matching `tapetrace convert … --set …` line.
- **Runs:** each run shows its progress and can be cancelled.
- **Results:** the board as designed, each plate's ridges and holes, the 3D preview, the report,
  and downloads of every file or a zip.

**Other systems:** `tapetrace gui --export-static tapetrace-offline.html` writes one
self-contained page (install.sh puts one in `~/.local/share/tapetrace/`).
- It works from a file, with no server and no network.
- It edits settings and exports the profile or command line.
- `[open results folder]` shows a finished `tapetrace convert` output folder.
- The CLI itself runs anywhere Python 3.12+ does: `pip install .`.

## Install and run (CLI)

```sh
uv sync
uv run tapetrace coupon -o out/coupon                 # print this first, tune the settings
uv run tapetrace convert board.kicad_pcb -o out/board
uv run tapetrace convert board.kicad_pcb -o out/board --set copper.trace_width=2.0 --set route.mode=reroute
uv run tapetrace convert board.kicad_pcb -o out/board --set process.sides=1   # one plate, jumper wires
uv run tapetrace schema > settings.schema.json        # every setting: unit, limits, description
```

The exit code is 0 when the independent rule check passes and 2 when it doesn't (the files are
written either way).

Other CAD formats: open them in KiCad 10 (Eagle, Altium, EasyEDA, CADSTAR, Fabmaster, Allegro,
PADS, gEDA importers) and save as `.kicad_pcb`. KiCad 6–10 files are read directly, without
needing KiCad installed.

## Output (`-o DIR`)

Two plates (default):

| file | what |
|---|---|
| `plate_top.stl`, `plate_bottom.stl` | the plates, ridges up, ready to slice (no supports) |
| `plates_bed.stl` | both side by side, when they fit the bed together |
| `preview/viewer.html` | offline 3D viewer (WebGL2, no network). Shows the plates assembled, with a "plates apart" slider, component-side and solder-side views, and the bridges |
| `copper_top.svg`, `copper_bottom.svg` | each plate as printed and taped |
| `copper_cut_template_top.svg`, `…_bottom.svg` | copper shapes 1:1, for a vinyl/knife cutter |
| `component_side_guide.svg` | the top plate with part outlines and references (engraved between its ridges) |
| `report.md` / `report.json` | sizes, rule check, bridges, component-side joints, nets kept as designed, wires to add by hand, continuity checklist (beep / no-beep pairs), assembly steps, and the full resolved settings |

One plate (`process.sides=1`): `board.stl`, `copper_ridge_side.svg`, `copper_cut_template.svg`,
`component_side_guide.svg` (engraved on the flat side), the same reports and the preview with
jumper wires.

## Modes

- `route.mode=auto` (default): use the board's own copper if it already meets the tape rules.
  Otherwise keep the tracks that still work (`route.reuse_tracks`) and re-route the rest.
- `as-is`: keep the designed copper (F.Cu on the top plate, B.Cu on the bottom one, vias as bridges;
  one plate: the layer with the most tracks).
- `reroute`: route from the netlist. Original tracks are still used, as kept pieces or as hints,
  unless `route.reuse_tracks=false`.

**Kept tracks and hints**
- When kept tracks leave pads unreachable, the board is also routed with nothing kept, following
  the original tracks as cheaper corridors (`route.hint_factor`). The better result wins.
- Tracks move with their parts only when every part they join moved the same way.

**Placement**
- `placement.try_original_first` routes the parts where the design put them first. If everything
  connects, nothing moves.
- Otherwise `placement.mode=expand` (default) spreads the parts as a set of rigid groups.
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
Sections: `printer`, `process`, `copper`, `placement`, `route`, `text`, `output`, and `gui`
(the app only; it never changes an output and is left out of the report). `-c` also takes a
`.json` file with the same shape.

Physical defaults worth knowing:

- **Thickness:** each plate is base 1.0 + ridge 0.8 = 1.8 mm, so the glued board is 3.6 mm at
  the pads (`process.max_thickness` 8 mm is a hard limit).
  - **This is more than the 3 mm tails of pin headers and DIP sockets.** Use long-tail headers or
    machined sockets, or lower `process.raise_height`. The report warns about this.
  - One plate: base 1.2 + ridge 0.8 = 2.0 mm.
- **Holes:** drill + 0.2 mm, at least 0.9 mm, octagonal so they print without support. On two
  plates, top-plate holes with no pad there get `process.align_tolerance` (0.1 mm) extra, so a
  small offset between the glued plates doesn't pinch the leads.
- **Alignment:** `process.dowels` (3) holes for 1.75 mm filament near three corners. Three corners
  make an L, so the plates only fit together one way round.
- **Bridges:** `copper.via_drill` 0.8 mm (for a lead offcut) with a 2.2 mm pad on both plates,
  never under a part body. Each costs `route.via_cost` (30 mm of trace).
- **Component-side joints:** `route.top_joints` = `exposed` (default), `all` or `none`, with
  per-part overrides `top_joint_parts` and `no_top_joint_parts`. A part with no closed Fab outline
  counts as covered.
- **Mirroring:**
  - Top plate: printed as KiCad shows it.
  - Bottom plate: mirrored, because it is seen from the back.
  - One plate: `process.component_side=flat` mirrors the print, so the flat side seen from where
    the parts go in matches KiCad's top view.

## How it works

1. `ingest/kicad.py` parses the board with a lossless S-expression parser: pads, nets,
   courtyards and the Edge.Cuts outline.
2. `adapt/` finds the rigid groups, then handles spreading and snapping.
3. `route/reuse.py` picks the original tracks to keep and the rest become hints.
4. `route/` routes on a lattice with Dijkstra, stacked once per copper side:
   - pads join the lattice through exact exit rays, so off-grid parts still route; a pad joins
     only the sides it may be soldered on;
   - bridges are edges between the layers; jumpers (one plate) are graph edges of fixed kit spans;
   - paths are pulled taut afterwards;
   - several passes run, each putting the nets that failed first;
   - targeted rip-up and reroute frees pads that other nets have walled in.
5. `drc.py` is an independent checker. It doesn't share code with the router and covers, per
   plate: gaps, widths, edge clearance and hole rings. It also checks connectivity (through
   jumpers, bridges and pins), joints on covered pins, bridges under parts, and thickness.
6. `solid.py` builds each plate with manifold3d. `plates.py` places the dowels and labels.
   `export/` writes the STLs, SVGs, reports and preview.

## Status

Where work stands, known issues and what comes next: [docs/STATUS.md](docs/STATUS.md).
Settled design choices: [docs/DECISIONS.md](docs/DECISIONS.md). To see every example board next to
its output: `uv run python tools/gallery.py`, then open `out/gallery/index.html`.

## License

GPL-3.0-or-later, see [LICENSE](LICENSE).

## Tests

```sh
tests/fetch_test_data.sh       # KiCad 6–10 demo boards (parser tests skip without them)
uv run pytest -m "not slow"    # ~15 s
uv run pytest                  # + the dense real board (~45 s)
```
