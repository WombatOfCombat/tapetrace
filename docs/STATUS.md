# Status

Living handoff file: what works, what's broken, what's next. Update it at the end of every session.

## Milestones (plan in PLAN.md)
| | milestone | state |
|---|---|---|
| M0 | calibration coupon | done (not printed yet) |
| M1 | as-is mode (board's own copper, one layer) | done |
| M2 | routing at original placement, jumpers, rule check, continuity list | done: exit rays, rip-up with removable escapes |
| M3 | placement: rigid groups, spread, snap, bed fit | done. Outline kept while parts fit; shields never move their headers |
| M4 | negotiated congestion + bend cost, preview, KiCad write-back | preview done; the other two pending |
| M5 | Gerber/Excellon as-is, SMD parts | pending |

## Results with default settings (`tools/gallery.py`, 2026-11-21)
| board | output | jumpers | hand wires | rules | time |
|---|---|---|---|---|---|
| ecc83-pp (KiCad demo, 52 × 46 mm) | 64.7 × 62.0 mm | 2 | 0 | OK | 2 s |
| Nano carrier (fixture) | 100 × 70 mm | 6 | 0 | OK | 3 s |
| Uno shield (fixture) | 80 × 55 mm, headers fixed | 3 | 0 | OK | 2 s |
| forced crossing (fixture) | 30 × 25 mm | 1 (the minimum possible) | 0 | OK | <1 s |
| header fan-out (fixture) | 80 × 60 mm | 0 | 0 | OK | <1 s |
| pic_programmer (KiCad demo, dense, 2 layers) | 208 × 122 mm | 47 | 2 (GND at U2) | NOT OK | 106 s |

## Known issues
- **ecc83 grows from 52 × 46 to 65 × 62 mm.** Its mounting-hole pads (P5–P8) sit closer to the edge
  than tape pads may. So `_inside()` (adapt/place.py) and the outline check in `route/router.py:setup`
  reject the original outline.
- **pic_programmer** leaves 2 GND pins of U2 (a DIP-14) walled in. Rip-up only shuffles which net
  loses. It also takes 106 s, mostly in the adapt loop plus rip-up.
- **Many gaps between 0.6 and 0.8 mm** (the soft clearance) on every board. Legal, but a bit harder
  to cut.
- **Guide labels** sometimes sit on pads in small footprints (D1, C1 on the Nano carrier).
- **Lint:** `ruff check` with the extended rule set reports 38 style findings. They were reviewed
  2026-11-21: no bugs among them.

## Next (in order)
1. **Mechanical pads** (no net, or mounting holes): print just the hole, no ridge, and leave them
   out of the outline-fit and edge-clearance checks. Expected: ecc83 keeps 52 × 46 mm.
2. **Negotiated-congestion routing** (PathFinder-style present and history costs) plus bend
   cost. Goals: 0 hand wires on pic_programmer, fewer jumpers, under 60 s.
3. **Original tracks as routing hints:** when re-routing a board that already has tracks, make
   the original track corridors cheaper, so the result keeps the designer's layout where widths allow.
4. **KiCad write-back:** save the routed result as `.kicad_pcb` (wide tracks, jumpers as 2-pad
   footprints). The user can then fix it by hand in KiCad and re-run in as-is mode.
5. **Physical tests:** print `out/coupon/coupon.stl` and tune the defaults. Then print the Nano
   carrier, fit a Nano and a DIP socket, apply tape and run the continuity checklist.
6. **M5:** Gerber/Excellon as-is through gerbonara; SMD parts (pads on F flipped to the ridge side).

## Ideas (not scheduled)
- A printed "overpass" instead of a jumper: a short raised bridge with a tunnel for the lower
  trace. That trace would have to be taped before the bridge goes on, so the bridge would be
  a separate glued part. Probably not worth it.
- Rank jumpers by how easy they are to fit (kit lengths, no crossings on the component side).

## Session log
- **2026-11-21.** Plan approved (KiCad first). Built M0–M3 and the 3D preview. Added
  `tools/gallery.py` (designed-vs-output page) and `tools/debug_render.py`.
  - Verified: 29 tests pass; the gallery numbers above.
  - The user accepts hand wires on large projects. Users will know the limits and avoid edge
    cases, so the aim is to keep hand wires to a minimum, not to guarantee zero.
  - Set the repo up for continuation: AGENTS.md, docs/, first commit.
