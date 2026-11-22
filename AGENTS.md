# tapetrace: notes for coding agents

KiCad `.kicad_pcb` → 3D-printable plates with raised ridges for copper tape.
- By default it makes two plates glued back to back: a two-sided board with bridges between the plates.
- `process.sides=1` makes one plate with jumper wires.
- The design's own tracks are kept where they still work; the rest is re-routed, and parts are
  spread if needed.
- The result is STLs plus reports.
Read `README.md` for what it does, `docs/STATUS.md` for where work stands, `docs/DECISIONS.md`
for what is settled and why. The original design is in `docs/PLAN.md`.

## Start of a session
1. Read `docs/STATUS.md` (the "Next" list and the latest session log entry).
2. `git log --oneline -15` and `git status`.
3. `uv run pytest -m "not slow"` must pass before you change anything.

## End of a session
- Update `docs/STATUS.md`: the results table if numbers moved, Known issues, Next, and one
  session-log entry (date, what changed, what was verified).
- If a choice was made that a later session might be tempted to undo, add it to `docs/DECISIONS.md`.
- Commit only when the user has said so; never push without asking.

## Commands
```sh
uv sync
uv run pytest -m "not slow"                    # ~15 s; run after every change
uv run pytest                                  # + dense real board, ~45 s
tests/fetch_test_data.sh                       # KiCad 6–10 demo boards (parser tests skip without)
uv run tapetrace convert BOARD.kicad_pcb -o out/NAME [--set section.key=value]
uv run tapetrace coupon -o out/coupon
uv run python tools/gallery.py                 # side-by-side page of all examples, ~2 min
uv run python tools/debug_render.py BOARD out.svg   # router debug view (ADAPT=1, CROP=U2.9)
uv run tapetrace gui [BOARD] [--no-browser]    # the local app (prints its URL with the token)
uv run tapetrace gui --export-static FILE      # the offline page
./install.sh [--uninstall]                     # user install: uv tool or venv, .desktop, icon
```

## Map
- `ingest/` reads KiCad (`sexpr.py` is the lossless parser).
- `adapt/` contains rigid groups (`groups.py`) and spreading and snapping (`place.py`).
- `route/core.py` is the search: layered lattice (layer 0 = bottom / solder side, 1 = top) and
  Dijkstra, exit rays, bridges, jumpers, escapes, kept copper, hints, rip-up support.
- `route/router.py` is the board-level layer: pad join sides (`pad_join`), passes, the rip-up loop,
  the reuse fallback and final copper per side.
- `route/reuse.py` decides which original tracks and vias to keep; the rest become hints.
- `plates.py` covers the two-plate frames, dowels and plate labels.
- `drc.py` is the independent rule checker.
- `electrical.py` estimates current capacity (IPC-2221, derated for plastic), resistance and IPC-2221B
  clearances from the finished layout plus the rule-check result, and warns about what a tape board
  can't do (reflow, hot parts, fast nets, tombstoning). It changes no geometry; the IPC constants
  are reference data, and the tunables are `copper.tape_*` and `electrical.*`.
- `solid.py` does the manifold3d geometry (one plate per call).
- `export/` holds the SVG writer, report.md/json and the 3D preview.
- `pipeline.py` ties it together: `layout_for()` picks the mode, `export()` writes the files.
- `progress.py` emits coarse progress events (JSON lines on stderr, only with `convert --progress`).
- `gui/` is the local app:
  - `server.py`: stdlib HTTP on 127.0.0.1, with a token and Host check; runs = CLI subprocesses.
  - `launch.py`: the window.
  - `static_export.py`: the offline page.
  - `static/`: `app.html`, `app.css`, `app.js` (vanilla JS, no build step).
  - The 3D view reuses `export/preview.VIEWER_CORE` (`tapetraceViewer(canvas, data)`).
  - `export/designed.py` draws the board as designed (also used by the gallery).
- `tests/fixtures/boards.py` generates the synthetic boards (Nano carrier, Uno shield, …).

## Rules that are easy to break
- **No hard-coded numbers.** Every tunable goes into `config.py` as `mm(default, description,
  limits)`. A front end will be built from `tapetrace schema`.
- **2D work stays in KiCad's frame** (y down). Only `export()` converts to the print frame:
  - `kicad_to_print` for one plate;
  - `plates.to_plate` for two (the top plate is unmirrored, the bottom one mirrored).

  Back-side footprints are stored already flipped, so never mirror twice.
- **`Layout.copper` is always the solder side** (bottom plate); `copper_top` is the component side.
- **`process.sides=1` must keep giving the old results.** Before changing the router, compare the
  fixtures with `--set process.sides=1 route.reuse_tracks=false placement.try_original_first=false`
  against the previous commit; they should be byte-identical unless the change is meant to alter them.
- **`drc.py` must not import from `route/`.** It is the independent check on the router.
- **Outputs must be deterministic.** Identical input gives byte-identical STL and report; a test
  checks this. Sort before iterating any set or dict that feeds output.
- **Rigid groups keep their pad geometry exactly** (hypothesis test). Connectors are grouped on
  a 10 mil lattice, not 2.54 mm, because of the Uno's 160 mil gap.
- **Router changes:** check every fixture plus the gallery, then record the new numbers in
  `docs/STATUS.md`. Unreachable pads are reported as hand wires, never silently dropped.
- **Visual pages** (previews, galleries, diagrams) are offline local HTML. Never publish them.
- **`gui/` must not import `route/`, `adapt/` or `pipeline`.** It runs the CLI and reads its output
  files, so the app can't drift from what `tapetrace convert` does.
- **Progress events go to stderr only,** and only with `--progress`. Outputs must stay
  byte-identical with and without it (a test checks this).
- **The `gui` settings section never changes an output.** It is left out of report.json.
- **App look (DECISIONS 18, 20):**
  - Black background; text and outlines only, all from the palette in `app.css`.
  - **White is the default** for text and outlines. The colours are for highlights and
    organization: green = hover/OK/top plate, magenta = warnings/bottom plate, mint =
    active/changed/holes, red = errors (DECISIONS 20).
  - Pressable = white at rest, green on hover; grey = not pressable (use `aria-disabled`, not
    `disabled`, so the hover help still shows).
  - Boxes have 45-degree snipped corners: `border-radius: var(--cut); corner-shape: bevel` inside
    `@supports`. Browsers without `corner-shape` get square corners, never round ones.
  - Every control and setting has hover help. Use ASCII (`[x]`, `( )`, `[+]`) rather than icons.
  - The 3D canvas keeps its own shading.
- **The page's CSP forbids inline scripts and style attributes.** Set styles through CSSOM
  (`el.style…`), and pass data in the `#boot` JSON block.
