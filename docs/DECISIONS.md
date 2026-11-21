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
