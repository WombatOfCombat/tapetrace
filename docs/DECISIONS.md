# Decisions

Settled choices and why, so later sessions don't undo them by accident. Newest at the bottom.
To change one, add a new entry that says it replaces the old one.

## 2026-11-21

1. **Input: KiCad `.kicad_pcb` first, with our own S-expression parser.** KiCad isn't installed
   here, and kiutils is stale. Other CAD formats go through KiCad 10's importers. Gerber comes
   later and only in as-is mode, because it has no netlist or footprints. (User's choice.)
2. **Process:** the ridges are the solder side, and THT parts go in from the flat side
   (`component_side=flat`). The print is mirrored in X so the flat side matches KiCad's top view.
3. **Widths:** trace 1.7 mm (the user asked for 1.5–2). A hard minimum gap of 0.6 mm, which is
   what FDM and a knife can do, and a soft preferred clearance of 0.8 mm. On a 2.54 mm grid,
   1.7 mm traces leave 0.84 mm.
4. **Heights:** plate 1.2 + ridge 0.8 = 2.0 mm at the pads. This is limited by lead length:
   header and DIP tails are about 3 mm and must stick through.
5. **One copper layer.** Crossings become insulated jumper wires on the component side, through
   their own holes and pads (pad 2.2 mm), at jumper-kit lengths. Spreading the parts can't
   remove crossings the circuit forces.
6. **Only pads, holes and traces block routing.** Part courtyards block only jumper pads and
   wires, because running traces under a part's body is fine on one layer.
7. **Rigid groups:**
   - Every footprint keeps its exact pad geometry.
   - Connectors are locked together on a 10 mil lattice, which covers the Uno's 160 mil gap.
   - Shields, where locked headers span at least half the board, keep their outline and their
     headers never move.
8. **Outline policy `auto`:** keep the original outline while every pad fits inside it, and only
   grow the board after that. This preserves spacing and enclosure fit where possible.
9. **Tight leaded parts** (≤ 4 pins, not connectors, finer than 2.54 mm, e.g. TO-92 at 1.27 mm)
   are spread to 2.54 mm, and the report says to bend the legs.
10. **Pads the router can't reach** are listed as hand wires in the report (pad to pad, shortest
    joins). They are never dropped silently. The user accepted (2026-11-21) that large projects
    may need some wire; the goal is to minimise hand wires, not to guarantee zero.
11. **Nothing tunable is hard-coded.** Settings are a pydantic tree with units and limits, and
    `tapetrace schema` is the contract for the future front end.
12. **Visual pages** (3D preview, gallery) are offline HTML opened locally, never published.

## 2026-11-22

13. **Two plates by default (replaces 2, 4 and 5 for the default).** The user asked for a two-sided
    board. Ridges on both faces of one print would need supports that can't be removed, so the
    board is two plates, each printed ridges up:
    - Each plate has a 1 mm base, the user's figure. They are glued flat face to flat face.
    - The total is 3.6 mm, under the user's 8 mm limit (`process.max_thickness`).
    - Top plate = F.Cu (component side), bottom plate = B.Cu (solder side).
    - `process.sides=1` keeps the old single plate.
    - 3.6 mm is thicker than 3 mm header tails. This is accepted, and the report warns about it.
14. **Component-side joints only on exposed pins.** There are no plated holes, so a top-side trace
    only connects where the pin is soldered on the top plate. The user chose:
    - Allow that where it's easy to tell the pin is exposed: outside the part's closed Fab outline.
    - Covered pins, and parts without a Fab outline, change sides through a bridge instead.
    - Bridges cost work, so they are only used where needed (`route.via_cost` 30 mm,
      `route.top_join_cost` 5 mm).
15. **Bridges replace jumpers on two plates.** A bridge is a wire through a hole, soldered on both
    plates. Bridges are never placed under a part, because the top side couldn't be soldered.
    Jumpers are off by default for two plates (`route.allow_jumpers` empty = derive).
16. **The design's own tracks first** (user request). The order is:
    1. as-is if the whole design meets the rules;
    2. else keep each widened track piece that passes the rules, re-route the rest along the
       original paths (`route.hint_factor`);
    3. if keeping leaves pads unconnected, also route with nothing kept, and take the better result.

    Placement tries the original positions first and keeps them if everything connects.
