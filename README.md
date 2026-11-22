# tapetrace

Turn a KiCad board into 3D-printable plates with raised ridges for the **copper-tape method**:
print the plates, lay copper tape over the ridges, cut along their edges, and solder through-hole
parts to the tape. No etching, no chemicals, no PCB order.

> **Disclaimer: this project is mostly coded by AI (vibecoded).** Most of the code was written by an AI coding
> assistant (Claude) under the author's direction and review (feel free to dig for my API keys), with automated tests and checks, but
> without the line-by-line scrutiny of hand-written software. It works on the boards it has been
> tried on. The printed and taped results **have not been physically verified yet** (see
> [Project status](#project-status)). Check the rule-check report and the continuity list
> before you power anything, and use it at your own risk.

## Contents

1. [What it does](#what-it-does)
2. [Project status](#project-status)
3. [Installation](#installation)
4. [Quick start](#quick-start)
5. [The app](#the-app)
6. [Making a board: print, tape, glue, solder](#making-a-board-print-tape-glue-solder)
7. [Output files](#output-files)
8. [Modes and placement](#modes-and-placement)
9. [Settings](#settings)
10. [How it works](#how-it-works)
11. [Project layout](#project-layout)
12. [Development and tests](#development-and-tests)
13. [Contributing](#contributing)
14. [License](#license)
15. [Acknowledgements](#acknowledgements)

## What it does

People already make copper-tape boards by hand: they draw wide traces in KiCad, extrude them in a
CAD program, print, tape and cut. tapetrace automates the part in between. It reads a real
`.kicad_pcb` file, makes the copper tape-friendly, and writes printable STL files.

- **Two-sided boards from two plates** (default). Each plate is printed ridges up, taped and cut on
  its own, then the two are glued flat face to flat face, with filament dowels for alignment.
  Copper changes sides in two ways:
  - **Bridges:** a wire through a hole, soldered on both plates.
  - **Component-side joints:** a pin soldered on the top plate too. This is only done on pins the
    part body doesn't cover (read from KiCad's Fab outline).
- **One plate** (`process.sides=1`). Crossings become insulated jumper wires on the component side,
  at standard jumper-kit lengths.
- **The design's own tracks come first.**
  - If the board already meets the tape rules (1.7 mm traces, gaps of at least 0.6 mm), it is used
    as designed.
  - Otherwise every track that still works once widened is kept, and only the rest is re-routed,
    along the original paths where they fit.
- **Parts move only if they must.**
  - If everything connects at the original placement, nothing moves.
  - Otherwise parts are spread apart, but pin clusters keep their exact geometry, so DIPs, headers
    and Arduino shields still plug in.
- **Nothing is dropped silently.**
  - Connections the router can't make are listed as wires to add by hand.
  - An independent rule checker verifies gaps, widths, rings, connectivity and thickness.
- **A rough electrical estimate.**
  - From the tape thickness and its tolerance, each trace's current capacity is estimated (IPC-2221,
    derated for plastic), with its resistance and voltage drop.
  - Warnings flag where a tape board falls short of a PCB: nets above their expected current,
    gaps too small for the voltage, plastic that would soften, SMD parts that can't be reflowed,
    tombstoning risk, hot power packages, and fast signals without a ground plane.
- **Every number is a setting:** trace width, gaps, heights, holes, router costs and more, each
  with its unit, limits and a description.

## Project status

| | |
|---|---|
| Works | KiCad 6–10 boards, one or two plates, routing with bridges/jumpers, part spreading, rule check, STL/SVG/report output, 3D preview, the local app, the offline page |
| Tested | 50+ automated tests, synthetic boards (Arduino Nano carrier, Uno shield, …) and KiCad's own demo boards |
| Not yet verified physically | Printing the calibration coupon, taping and cutting, gluing two plates, soldering. The defaults are educated guesses until then |
| Known limits | Current ratings are an IPC-2221 estimate derated for plastic, not measured. Dense boards can need a hand wire (KiCad's PIC programmer demo: 1 wire, ~4.5 min). The default 3.6 mm two-plate stack is thicker than standard 3 mm header tails, so it needs long-tail headers or machined sockets (the report warns). SMD parts are limited to simple 2-pad parts. Gerber input is planned, not done |

Details, numbers and the to-do list: [docs/STATUS.md](docs/STATUS.md). Settled design choices and
why: [docs/DECISIONS.md](docs/DECISIONS.md).

## Installation

**Requirements**
- Python 3.12 or newer. The Linux installer can fetch one through uv if yours is older.
- For the app window: any Chromium-family browser (Chromium, Chrome, Brave, Vivaldi, Edge).
  Without one, the app opens in your default browser.
- For the 3D preview: a browser with WebGL2.
- KiCad itself is **not** needed: tapetrace reads `.kicad_pcb` files directly.

### Linux (any distribution): `install.sh`

```sh
git clone https://github.com/WombatOfCombat/tapetrace.git
cd tapetrace
./install.sh
```

It installs into your home folder and needs no root.
- It uses [uv](https://docs.astral.sh/uv/) when present, otherwise `python3` with a virtual
  environment. If neither is usable, it offers to install uv and does so only if you answer yes.
- It adds:
  - the `tapetrace` command;
  - an app-launcher entry and icon;
  - an offline copy of the app page in `~/.local/share/tapetrace/`.
- `./install.sh --uninstall` removes exactly what it installed (`--purge` also deletes the app's
  cache of finished runs).
- Options: `--yes` (don't ask), `--no-desktop` (no launcher entry).

### Manual install (any OS with Python)

```sh
git clone https://github.com/WombatOfCombat/tapetrace.git
cd tapetrace
pip install .            # or: uv tool install .
tapetrace --help
```

For development, use `uv sync`, then run everything with `uv run tapetrace …`.

### Windows / macOS without Python: the offline page

On a machine that has tapetrace, run `tapetrace gui --export-static tapetrace-offline.html`.
Copy that single file anywhere and open it in a browser. No server or network is needed.
- It edits settings and exports them as a profile (`.toml`) or as a `tapetrace convert` command
  line.
- `[open results folder]` shows a finished output folder: plates, 3D, report, warnings.
- It cannot read KiCad files or run the router itself; that needs Python.

## Quick start

```sh
tapetrace gui                                    # the app
tapetrace gui my_board.kicad_pcb                 # the app, with a board loaded

tapetrace coupon -o out/coupon                   # calibration coupon: print this first
tapetrace convert my_board.kicad_pcb -o out/my_board
tapetrace convert my_board.kicad_pcb -o out/my_board --set copper.trace_width=2.0
tapetrace convert my_board.kicad_pcb -o out/my_board --set process.sides=1     # one plate
tapetrace convert my_board.kicad_pcb -o out/my_board -c my_profile.toml
tapetrace schema > settings.schema.json          # every setting with unit, limits, description
```

`convert` exits with 0 when the rule check passes and 2 when it doesn't. The files are written
either way.

Other CAD formats: open them in KiCad 10 (it imports Eagle, Altium, EasyEDA, CADSTAR, Fabmaster,
Allegro, PADS and gEDA) and save as `.kicad_pcb`.

## The app

`tapetrace gui` starts a small local server and opens it as an app window.
- The server uses the Python standard library only and listens on `127.0.0.1` only.
- Each launch gets a random access token, and requests that name a foreign host are refused.
- Closing the window quits the app a minute later (`gui.idle_timeout_s`), unless a run is still
  going.
- `TAPETRACE_BROWSER` chooses the browser.

**What's in it:**
- **Settings panel:** every setting, grouped by section.
  - Hover or focus shows its description, unit, limits and default.
  - Changed values are marked `*`, invalid ones in red.
  - The filter box narrows the list, and `[ ] changed only` shows just what you changed.
  - Fields that take part references autocomplete from the loaded board.
- **Profiles:** `[save profile]` writes the changed settings as TOML, the same file
  `tapetrace convert -c` reads. `[copy command]` gives the equivalent command line.
- **Runs:** progress in the status line, and `[cancel]` stops a run.
- **Tabs:**
  - board: the design as drawn in KiCad.
  - plates: each plate's ridges, holes and engraved guide, plus the cut templates.
  - 3d: the plates assembled, with a "plates apart" slider.
  - report: the numbers, warnings, hand wires and downloads (each file, or a zip).
  - log: run messages.

The look follows a fixed set of rules:
- Black background, text and outlines only.
- White is the default colour; green, magenta, mint and red are for highlights.
- Pressable things turn green on hover; grey means not pressable.
- Corners are snipped at 45°.
- ASCII is used instead of icons.

## Making a board: print, tape, glue, solder

1. **Calibrate.** Print `tapetrace coupon`. It has holes, ridge heights, slot widths, header and DIP
   footprints, and trace widths. Adjust `printer.hole_compensation`, `printer.min_gap` and the
   heights to your printer.
2. **Convert** your board and read `report.md`, especially the rule check, the warnings and any
   hand wires.
3. **Print** `plate_top.stl` and `plate_bottom.stl` (or `plates_bed.stl`, both at once), ridges up,
   with no supports.
4. **Tape and cut.** Lay copper tape over the ridges of each plate and cut along the ridge edges
   with a sharp knife. The 0.6–0.8 mm slots between ridges guide the blade. The
   `copper_cut_template_*.svg` files are 1:1 for a vinyl cutter instead.
5. **Glue** the plates flat face to flat face, with 1.75 mm filament pieces in the dowel holes for
   alignment.
6. **Assemble.** Insert parts from the top plate, using the engraved outlines and references.
   Solder on the bottom plate, and on the top plate where the report lists component-side joints.
   Push a lead offcut through each bridge hole and solder it on both plates.
7. **Check** with a multimeter, using the continuity list in the report: pairs that must beep and
   pairs that must not.

## Output files

Two plates (default):

| file | what |
|---|---|
| `plate_top.stl`, `plate_bottom.stl` | the plates, ridges up, ready to slice (no supports) |
| `plates_bed.stl` | both plates side by side, when they fit the bed together |
| `preview/viewer.html` | offline 3D viewer (WebGL2, no network): plates assembled, "plates apart" slider, component-side and solder-side views, bridges |
| `copper_top.svg`, `copper_bottom.svg` | each plate as printed and taped |
| `copper_cut_template_top.svg`, `…_bottom.svg` | copper shapes 1:1, for a vinyl/knife cutter |
| `component_side_guide.svg` | the top plate with part outlines and references (engraved between its ridges) |
| `report.md` / `report.json` | sizes, rule check, bridges, component-side joints, nets kept as designed, wires to add by hand, continuity checklist, assembly steps, the full resolved settings |

One plate (`process.sides=1`): `board.stl`, `copper_ridge_side.svg`, `copper_cut_template.svg`,
`component_side_guide.svg` (engraved on the flat side), the same reports, and the preview with
jumper wires.

## Modes and placement

- `route.mode=auto` (default): use the board's own copper if it already meets the tape rules.
  Otherwise keep the tracks that still work (`route.reuse_tracks`) and re-route the rest.
- `as-is`: keep the designed copper. Two plates: F.Cu on the top plate, B.Cu on the bottom one,
  vias as bridges. One plate: the layer with the most tracks.
- `reroute`: route from the netlist. Original tracks are still used, as kept pieces or as cheaper
  corridors ("hints"), unless `route.reuse_tracks=false`.

When kept tracks leave pads unreachable, the board is also routed with nothing kept, following the
original tracks as hints (`route.hint_factor`). The better result wins.

**Placement**
- `placement.try_original_first` routes the parts where the design put them first. If everything
  connects, nothing moves.
- Otherwise `placement.mode=expand` spreads the parts as rigid groups.
  - Pin 1 of each group snaps to the 2.54 mm grid.
  - Connectors that belong together are locked into one group: same orientation, close together,
    offsets on a 10 mil lattice. That covers the Arduino Uno's 160 mil header gap.
- `placement.keep_outline=auto` keeps the original board outline while the parts fit inside it.
  Shields always keep theirs, and their connectors never move.
- Small leaded parts finer than 2.54 mm (TO-92 at 1.27 mm) are spread to 2.54 mm, and the report
  says to bend the legs.

## Settings

Nothing in the geometry or the router is hard-coded. Every value is a setting with a unit, limits
and a description. They come in sections:

| section | what |
|---|---|
| `printer` | nozzle, layer height, bed size, smallest gap, hole compensation |
| `process` | one or two plates, plate and ridge heights, lead length, edges, dowels |
| `copper` | trace width, tape thickness and tolerance, clearance, pad sizes, bridge and jumper holes |
| `electrical` | temperature rise, ambient, plastic softening point, expected net currents, max voltage, warning patterns |
| `placement` | spreading, snapping, rigid groups, outline policy |
| `route` | mode, grid, costs of bridges/jumpers/joints, rip-up, per-part overrides |
| `text` | engraved guide: height, stroke, depth |
| `output` | which files to write |
| `gui` | the app only (upload size, kept runs, timeouts); never changes an output |

Set them with `--set section.key=value` (repeatable), or `-c profile.toml` (or `.json`) with the
same sections. The app shows them all. `tapetrace schema` prints the full JSON Schema.

Physical defaults worth knowing:
- **Thickness:** each plate is 1.0 mm base + 0.8 mm ridge, so the glued board is 3.6 mm at the
  pads (`process.max_thickness` 8 mm is the limit). One plate: 1.2 + 0.8 = 2.0 mm.
- **Holes:** drill + 0.2 mm, at least 0.9 mm, octagonal so they print without support.
- **Alignment:** three dowel holes for 1.75 mm filament, placed so the plates only fit together one
  way round.
- **Bridges:** 0.8 mm holes (for a lead offcut) with 2.2 mm pads on both plates, never under a part
  body.
- **Mirroring:** the top plate is printed as KiCad shows it; the bottom plate is mirrored because it
  is seen from the back.
- **Electrical estimate:**
  - Tape: 35 µm foil (1 oz, the PCB standard) with ±10 % tolerance; the estimate uses the thinnest
    case.
  - A 1.7 mm trace carries about 2.4 A for a 10 K rise, and about 4 A heats it to 55 °C, where PLA
    starts to soften (`electrical.substrate_max_temp`). It has about 0.34 mΩ per mm.
  - This is IPC-2221 times 0.75 for the plastic, a rough figure until someone measures it on a
    real board.
  - List expected currents with `electrical.net_currents = {"+5V" = 1.5}` to get warnings, and set
    `electrical.max_voltage` to have the gaps checked against IPC-2221B.

## How it works

1. `ingest/kicad.py` parses the board with a lossless S-expression parser: pads, nets, courtyards,
   body outlines, tracks, vias, zones and the Edge.Cuts outline.
2. `adapt/` finds the rigid groups (connectors locked together), then spreads and snaps them.
3. `route/reuse.py` picks the original tracks to keep; the rest become hints.
4. `route/` routes with Dijkstra on a lattice, one layer per copper side.
   - Pads join the lattice through exact exit rays, so off-grid parts still route.
   - Bridges are edges between the layers; jumpers are fixed-span edges.
   - Several passes run, each putting the nets that failed first. Targeted rip-up frees pads that
     other nets have walled in.
5. `drc.py` is an independent rule checker; it shares no code with the router. `electrical.py`
   then estimates current capacity, resistance and clearances, and flags what a tape board can't do.
6. `solid.py` builds each plate with [manifold3d](https://github.com/elalish/manifold).
   `export/` writes the STLs, SVGs, reports and the 3D preview.
7. `gui/` serves the app. It runs the CLI as a subprocess and reads its output files, so the app
   always does exactly what `tapetrace convert` does.

## Project layout

```
src/tapetrace/
  cli.py            command line: convert, coupon, gui, schema
  config.py         every setting (pydantic), the source of `tapetrace schema`
  ingest/           KiCad reader
  adapt/            rigid groups, spreading, snapping
  route/            router: lattice search, passes, rip-up, track reuse
  drc.py            independent rule checker
  electrical.py     current/resistance estimate and PCB-expectation warnings
  plates.py         two-plate frames, dowels, labels
  solid.py          3D geometry (manifold3d)
  export/           SVG, reports, 3D preview, "as designed" drawing
  pipeline.py       ties it together
  progress.py       progress events for front ends
  gui/              the local app (server, window, offline page, static HTML/CSS/JS)
tests/              pytest suite and synthetic test boards
tools/              gallery (all examples side by side) and a router debug view
docs/               STATUS (where work stands), DECISIONS (why), PLAN (original design)
install.sh          Linux installer
```

## Development and tests

```sh
uv sync
tests/fetch_test_data.sh       # KiCad 6–10 demo boards (parser tests skip without them)
uv run pytest -m "not slow"    # fast suite
uv run pytest                  # plus the dense real board
uv run python tools/gallery.py # every example board next to its output: out/gallery/index.html
```

Outputs are deterministic: the same input gives byte-identical STL and report files, and a test
checks this.

## Contributing

Issues and pull requests are welcome, especially reports from actually printing and taping a board:
what worked, which defaults needed changing.
- Read [AGENTS.md](AGENTS.md) first. It lists the rules that are easy to break: no hard-coded
  numbers, deterministic output, the rule checker staying independent of the router, and others.
- Run the tests before and after a change.
- Changes to the router should include the before/after numbers from the gallery.

## License

**GPL-3.0-or-later**: see [LICENSE](LICENSE).

tapetrace is free software: you may use, study, change and share it. The GPL is a *copyleft*
license.
- If you distribute tapetrace, or anything built from or including it, you must release that work
  under the same license, with its complete source code.
- It may not be made part of closed-source (proprietary) software.

## Acknowledgements

- The copper-tape-on-3D-print method comes from makers who did it by hand, documented on Hackaday
  in 2026 (QZW Labs; Raccoon Lab).
- [KiCad](https://www.kicad.org/): its file format, and its demo boards, which are used as test
  input. They are downloaded by `tests/fetch_test_data.sh` and not included in this repository.
- Built on numpy, scipy, shapely, manifold3d, trimesh and pydantic.
- Written mostly with [Claude Code](https://claude.com/claude-code) (see the disclaimer at the
  top).
