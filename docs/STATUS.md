# Status

Living handoff file: what works, what's broken, what's next. Update it at the end of every session.

## Milestones (plan in PLAN.md)
| | milestone | state |
|---|---|---|
| M0 | calibration coupon | done (not printed yet) |
| M1 | as-is mode (board's own copper) | done, one or two plates |
| M2 | routing at original placement, jumpers, rule check, continuity list | done: exit rays, rip-up with removable escapes |
| M3 | placement: rigid groups, spread, snap, bed fit | done. Original placement tried first; outline kept while parts fit |
| M4 | negotiated congestion + bend cost, preview, KiCad write-back | preview done; the other two pending |
| M5 | Gerber/Excellon as-is, SMD parts | pending (SMD on F now lands on the top plate for free) |
| 2S | two plates: bridges, component-side joints on exposed pins, dowels, design tracks reused | done 2026-11-22 |
| FE | front end: `tapetrace gui` local app, offline page, `install.sh`, GPL-3.0 | done 2026-11-22 (v1: settings, run, results) |

## Results with default settings: two plates (`tools/gallery.py`, 2026-11-22)
| board | output | bridges | top joints | nets kept as designed | hand wires | rules | time |
|---|---|---|---|---|---|---|---|
| ecc83-pp (KiCad demo, 52 × 46 mm, 1 layer) | 52.1 × 46.4 mm, parts not moved | 1 | 4 | 7 of 9 | 0 | OK | 1 s |
| Nano carrier (fixture) | 100 × 70 mm | 3 | 8 | – | 0 | OK | 3 s |
| Uno shield (fixture) | 80 × 55 mm, headers fixed | 4 | 2 | – | 0 | OK | 1 s |
| forced crossing (fixture, covered header pins) | 30 × 25 mm | 2 | 0 | – | 0 | OK | <1 s |
| header fan-out (fixture) | 80 × 60 mm | 0 | 0 | – | 0 | OK | 1 s |
| pic_programmer (KiCad demo, dense, 2 layers) | 208 × 122 mm | 24 | 41 | 0 (9 partly at original placement) | 1 (VPP/MCLR U6.4–U5.4) | NOT OK (that wire) | 268 s |
| tracked board (fixture, 2 layers, one clash) | 60 × 40 mm | 1 (the design's via) | 1 | 3 of 4 | 0 | OK | <1 s |

One plate (`process.sides=1`) with `route.reuse_tracks=false placement.try_original_first=false`
gives byte-identical results to commit 58be4f3 (checked 2026-11-22). The old one-plate numbers:
ecc83 2 jumpers; Nano 6; Uno 3; crossing 1; fan-out 0; pic 47 jumpers + 2 hand wires in 106 s.

## Known issues
- **pic_programmer** still needs 1 hand wire, and takes 268 s.
  - It is slower than one plate (106 s): the lattice is twice the size, and the original placement
    plus the reuse fallback add routing runs.
  - Its quick candidates: as designed 7 unrouted; spread x1.0: 2; x1.08: 5.
- **Header and DIP-socket tails (3 mm) don't stick through the 3.6 mm glued plates.**
  - The report warns. Long-tail headers or machined sockets are needed, or a lower
    `process.raise_height`.
  - Physics, not a bug; the user hasn't been asked whether to change the default yet.
- **Covered-pin detection depends on the Fab outline.** Parts without a closed Fab outline count as
  covered: TO-92 in pic, mounting holes and the fixture caps. That costs bridges where a joint would
  have worked. Override with `route.top_joint_parts`.
- **Kept tracks can block other nets.** At pic's original placement, keeping tracks left 17 pads
  unconnected against 10 without. A fallback compares and keeps the better, but a finer choice
  (drop only the kept pieces in the way) would do better.
- **Many gaps between 0.6 and 0.8 mm** (the soft clearance) on every board. Legal, but a bit harder
  to cut.
- **Guide labels** sometimes sit on pads in small footprints. On the top plate they are cut back
  from the copper, so some get clipped.
- **Lint:** `ruff check .` reports 62 style findings (63 before the front-end session). Among them
  are B023 in the union-find closures in `drc.py` and `route/reuse.py` (false positives: the
  closure is used only inside its loop) and string-concatenation style. `src/tapetrace/gui`,
  `progress.py` and `tests/test_gui.py` are clean.
- **App, browser limits:**
  - The 3D tab needs WebGL2.
  - On the offline page, `[copy command]` may not reach the clipboard from a `file://` page; the
    command is then shown in the status line to copy by hand.
  - `[open results folder]` uses the directory picker (`webkitdirectory`). Chromium and Firefox
    have it; old Safari may not.
- **The electrical estimate is rough.**
  - IPC-2221 was fitted on FR-4 boards; the 0.75 plastic derating is a guess.
  - Net resistance is an upper bound (all copper counted as one line).
  - Power and fast nets are recognised by name patterns only.
- **The app was checked only in headless Chromium** (screenshots plus a scripted run, cancel,
  validation, tooltips and the offline folder view). The user hasn't tried it in a real window
  yet. Firefox fallback: untested.

## Next (in order)
1. **Negotiated-congestion routing** (PathFinder-style present and history costs) plus bend
   cost. Goals: 0 hand wires on pic_programmer, fewer bridges, under 60 s. With two layers this
   matters more than it did with one.
2. **Smarter reuse:** when kept pieces block a net, drop only those pieces (rip-up knows the
   blockers) instead of choosing between all-kept and nothing-kept.
3. **Physical tests:**
   - Measure a taped trace's temperature rise at a known current (thermocouple or IR) to calibrate
     `electrical.plastic_derating` (now a 0.75 guess on IPC-2221).
   - Print `out/coupon/coupon.stl` and tune the defaults.
   - Print the two plates of the Nano carrier, glue them with dowels, and check alignment and lead
     length.
   - Apply tape and run the continuity checklist.
4. **KiCad write-back:** save the routed result as `.kicad_pcb`, with F.Cu/B.Cu tracks, bridges as
   vias and jumpers as 2-pad footprints.
5. **Mechanical pads** (no net, or mounting holes): print just the hole with no ridge. ecc83
   already keeps its outline now, because the original placement is tried first.
6. **M5:** Gerber/Excellon as-is through gerbonara; SMD parts beyond 2-pad.
7. **Front end, next steps** (scoped out of v1 by the user):
   - Compare runs: history with settings and numbers side by side.
   - Click parts on the board to set per-part options (rigid groups, `top_joint_parts`,
     `no_group`). The settings form already autocompletes references.
   - Overall progress fraction for runs (today: the stage text, plus a bar only for routing passes,
     rip-up and spacing).

## Ideas (not scheduled)
- A printed "overpass" instead of a jumper: superseded by the two plates.
- Top pads only where a top joint is used, not on every exposed pin. This would mean less tape to
  cut and more room on top.
- Rank jumpers by how easy they are to fit (kit lengths, no crossings on the component side).

## Session log
- **2026-11-21.** Plan approved (KiCad first). Built M0–M3 and the 3D preview. Added
  `tools/gallery.py` (designed-vs-output page) and `tools/debug_render.py`.
  - Verified: 29 tests pass; the gallery numbers above.
  - The user accepts hand wires on large projects. Users will know the limits and avoid edge
    cases, so the aim is to keep hand wires to a minimum, not to guarantee zero.
  - Set the repo up for continuation: AGENTS.md, docs/, first commit.
- **2026-11-22.** Two plates and design tracks first (user requests). See DECISIONS 13–16.
  - **Added:**
    - `process.sides` (default 2) and a layered router with bridges.
    - Covered/exposed pins from the Fab outline (`Pad.covered`).
    - `route/reuse.py` for kept tracks and hints, with a fallback.
    - Original placement first, and tracks moving with their groups.
    - `plates.py` for dowels, labels and frames.
    - Two-plate export: STLs, SVGs and an assembled 3D preview with "plates apart".
    - Per-plate rule check: covered joints, bridges under parts, thickness.
    - Fixtures got Fab outlines; new `tracked_board` / `tracked_clean_board`.
  - **Verified:**
    - 44 tests pass (slow included).
    - The gallery numbers above.
    - One-plate output byte-identical with the new features off.
    - Previews checked in headless Chromium.
  - Committed as a3f3d5f.

- **2026-11-22 (later).** Front end v1, as planned with the user. See DECISIONS 17–19.
  - **Added:**
    - `tapetrace gui`: a stdlib server on 127.0.0.1 with a token cookie for GETs, an
      X-Tapetrace-Token header for POSTs, a Host check and a CSP.
      - Runs are `tapetrace convert --progress` subprocesses.
      - Board upload; cancel (killpg); zip and file downloads; idle exit.
      - The window is a Chromium-family `--app` window, else the default browser.
    - The UI (`gui/static`) follows the user's design rules.
      - The settings form is built from the schema: units, limits, defaults, `[auto]` for
        nullable fields, reference autocomplete.
      - Profiles in TOML (JS writer, plus a reader for the subset), and `[copy command]`.
      - Tabs: board as designed, plates (outlines, palette), 3D, report with downloads, log.
    - `tapetrace gui --export-static` writes the offline page: settings, profile and command
      export, and opening a results folder (3D included).
    - `install.sh`: uv tool or venv, `.desktop`, icon, offline page, manifest-based `--uninstall`.
    - LICENSE (GPL-3.0-or-later).
    - Small supporting changes:
      - `progress.py` and `convert --progress`;
      - `-c` accepts `.json`;
      - the `gui` settings section, left out of report.json;
      - SVG `data-layer` attributes;
      - `export/designed.py`, moved out of the gallery;
      - the viewer split into `VIEWER_CORE`, with `viewer.html` unchanged in behaviour.
  - **Verified:**
    - 53 tests pass (9 new in `test_gui.py`).
    - STL, report.json and report.md are byte-identical to before the session for every fixture
      and ecc83, one and two plates.
    - The gallery rebuilds.
    - Headless Chromium: a scripted run, tooltips, hover swap, field errors, cancel on pic (the
      process is gone), and the offline page viewing a results folder.
    - `install.sh` and `--uninstall` tested in a temporary HOME, both the uv and the venv path;
      `desktop-file-validate` passes; the installed app serves its page and exits when idle.
  - Committed at the user's request.
- **2026-11-22 (restyle).** User requests: white is the default colour, the other colours are for
  highlights and organization; rectangles get 45-degree snipped corners. See DECISIONS 20.
  - **Changed:** `app.css` (palette roles; pressable is white, green on hover; `corner-shape: bevel`
    with square corners as the fallback) and `icon.svg` / `assets/tapetrace.svg`.
  - **Note:** `out/examples/*.kicad_pcb` were stale (written before the fixtures got Fab outlines),
    so the Nano carrier came out as 9 bridges + 0 top joints instead of 3 + 8. They were
    regenerated from `tests/fixtures/boards.py` (`out/` is not versioned).
  - **Verified:** headless Chromium 155 screenshots: bevels on every box, white rest, green hover,
    mint selection. `pytest -m "not slow"` passes.
- **2026-11-22 (publishing).** Prepared for a public repository (github.com/WombatOfCombat/tapetrace).
  - **Security scan:** no API keys, tokens, private keys or passwords in the tracked files or the
    git history. The only hit was the word "password" in the GPL text. No home paths, hostnames
    or IP addresses.
  - **Changed:**
    - `.gitignore` covers caches, build output, editors and secret files (`.env*`, `*.pem`,
      `*.key`).
    - `CLAUDE.md` and `docs/PLAN.md` no longer refer to the author's local tooling or folders.
    - README rewritten: outline, installation (Linux script, manual, offline page), project status,
      workflow, layout, contributing, license, and a "mostly vibecoded" disclaimer.
    - pyproject URLs.
  - **License:** GPL-3.0-or-later stays (copyleft: it may not go into closed-source software).
- **2026-11-22 (electrical).** User request: estimate what the tape traces can carry from the tape
  thickness and its tolerance (settings next to the trace width), and warn where a PCB expectation
  can't be met. See DECISIONS 21.
  - **Added:**
    - `electrical.py`;
    - `copper.tape_thickness`, `tape_thickness_tolerance` and `tape_resistivity`;
    - an `electrical` settings section;
    - an "Electrical estimate" section in report.md and an `electrical` key in report.json;
    - a summary line in the app, plus an over-capacity line;
    - a `net=amps` field kind in the app, with net-name suggestions from the board;
    - inline-table read and write in the app's TOML code.
  - **Defaults** give 2.4 A per 1.7 mm trace within +10 K, about 4 A to reach PLA's 55 C, and
    0.34 mOhm/mm.
  - **Verified:**
    - 58 tests pass (5 new in `test_electrical.py`: the IPC formula against a hand calculation, the
      clearance table, tombstone/hot-part/fast-net/SMD warnings, impossible settings, the
      pipeline).
    - STLs are byte-identical to the previous commit (20 files, one and two plates); only the
      reports gained the new section.
    - Headless Chromium: the new fields, net suggestions, a run with an overloaded net, and the
      offline page loading a TOML profile with an inline table.
