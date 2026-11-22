"""Router for tape ridges on one or two copper sides.

Each net grows a tree: a multi-source Dijkstra from everything already connected to the nearest
unconnected pad of the net. The search runs on a lattice stacked once per copper side (layer 0 =
solder side / bottom plate, layer 1 = component side / top plate). Pads join it through exact
"exit rays" from their true centres, so off-grid parts (metric pitches, 10 mil offsets) route as
well as aligned ones. A pad only joins the layers it may be soldered on (component-side joints
only on exposed pins). Bridges (a wire through a hole, soldered on both plates) are edges between
the layers; jumper wires (one side) are straight edges that hop over other nets' copper. Both
cost a configurable length of trace, so the search only uses one when going round is worse.
Paths are pulled taut afterwards with exact geometry checks.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import shapely
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import dijkstra
from shapely import prepared
from shapely.geometry import LineString, Point, box
from shapely.ops import unary_union
from shapely.strtree import STRtree

from ..config import Config
from ..geom import disk, polyhole
from ..layout import Bridge, Hole, Jumper
from .lattice import Lattice, Occupancy

SAFETY = 0.05     # extra keep-out so straight moves between two free nodes never graze an obstacle
DIRS8 = [(math.cos(math.radians(a)), math.sin(math.radians(a))) for a in range(0, 360, 45)]


@dataclass
class RPad:
    label: str
    net: str
    x: float
    y: float
    copper: object            # shapely polygon (KiCad frame)
    join: dict = field(default_factory=lambda: {0: 0.0})   # layer -> extra cost of joining there
    body: int | None = None   # side the part body sits on (a joint there is an extra solder joint)


@dataclass
class Piece:
    net: str
    geom: object
    hard: object
    soft: object
    routed: bool = False      # traces / jumper pads / bridges (can be ripped up); pads and keep-outs stay
    ids: tuple = ()           # layered lattice nodes under (hard, soft, jump) keep-outs
    escape: str = ""          # pad label, for a pre-placed escape (ripped up together with its net)
    layers: tuple = (0,)


@dataclass
class NetResult:
    net: str
    traces: list = field(default_factory=list)       # polylines [(x, y), ...]
    trace_layers: list = field(default_factory=list)  # layer of each polyline
    jumpers: list = field(default_factory=list)      # Jumper
    bridges: list = field(default_factory=list)      # Bridge added by the router
    kept_bridges: list = field(default_factory=list)  # Bridge from the design's own vias
    unconnected: list = field(default_factory=list)  # pad labels left over
    trapped: list = field(default_factory=list)      # pads walled in by other nets
    length: float = 0.0
    kept: bool = False                                # started from the design's own tracks


class Router:
    def __init__(self, cfg: Config, outline, pads: list[RPad], keepouts: list[tuple[str, object]],
                 courtyards, holes, anchor: tuple[float, float], trap_pads: set[str] | None = None,
                 escapes: set[str] | None = None, layers: int = 1,
                 layer_keepouts: list[tuple[str, object, tuple]] | None = None,
                 kept: dict | None = None, hints: dict | None = None):
        self.cfg = cfg
        c, rc = cfg.copper, cfg.route
        self.NL = layers
        self.all_layers = tuple(range(layers))
        self.w = c.trace_width
        self.gap = cfg.printer.min_gap
        self.soft_gap = max(c.clearance, self.gap)
        self.jp = c.jumper_pad
        self.vp = c.via_pad
        self.land_d = self.jp if layers == 1 else max(self.jp, self.vp)   # jumper end or bridge pad
        self.r_hard = self.gap + self.w / 2 + SAFETY
        self.r_soft = self.soft_gap + self.w / 2
        self.r_jump = self.gap + self.land_d / 2 + SAFETY
        self.outline = outline
        self.lat = L = Lattice(outline.bounds, rc.grid, anchor)
        self.Ln = L.n
        edge = cfg.process.edge_clearance
        self.inside = np.zeros(L.n, bool)
        self.inside[L.nodes_in(outline.buffer(-(edge + self.w / 2 + SAFETY)))] = True
        self.board_in = prepared.prep(outline.buffer(-(edge + self.w / 2)))
        jump_area = outline.buffer(-(edge + self.land_d / 2))
        if courtyards is not None and not courtyards.is_empty:
            jump_area = jump_area.difference(courtyards.buffer(0.2))
        if holes is not None and not holes.is_empty:
            jump_area = jump_area.difference(holes.buffer(self.land_d / 2 + 0.6))
        self.jump_static = np.zeros(L.n, bool)
        self.jump_static[L.nodes_in(jump_area)] = True
        self.court = np.zeros(L.n, bool)
        if courtyards is not None and not courtyards.is_empty and not rc.jumper_over_parts:
            self.court[L.nodes_in(courtyards)] = True
        n_all = L.n * layers
        self.occ_hard, self.occ_soft, self.occ_jump = Occupancy(n_all), Occupancy(n_all), Occupancy(n_all)
        self.pieces: list[Piece] = []
        self._tree = None
        self.pads = pads
        self.pads_by_net: dict[str, list[RPad]] = {}
        for p in pads:
            self.pads_by_net.setdefault(p.net, []).append(p)
            self.add_piece(p.net, p.copper, layers=self._pad_layers(p))
        self.own_pad_nodes = {}
        for net, ps in self.pads_by_net.items():
            parts = [self._lift(L.nodes_in(p.copper), self._pad_layers(p)) for p in ps]
            self.own_pad_nodes[net] = np.unique(np.concatenate(parts))
        for net, g in keepouts:
            self.add_piece(net, g)
        for net, g, lays in layer_keepouts or ():
            self.add_piece(net, g, layers=lays)
        self.routed_by_net: dict[str, list] = {}         # net -> [(layer, geom)]
        self.holes_added: list[Hole] = []
        self.spans = sorted({int(round(s / L.g)) for s in rc.jumper_spans if s >= L.g})
        # escape zones round pads of nets not routed yet; bigger "trap" zones learnt from earlier passes
        self.occ_esc, self.occ_trap = Occupancy(L.n), Occupancy(L.n)
        self.zones: list[tuple[str, object, float]] = []     # (net, disk, cost per mm)
        trap_pads = trap_pads or set()
        self._esc_ids: dict[str, list] = {}
        self._trap_ids: dict[str, list] = {}
        for p in pads:
            if len(self.pads_by_net[p.net]) < 2:
                continue
            if rc.escape_radius > 0 and rc.escape_cost > 0:
                d = Point(p.x, p.y).buffer(rc.escape_radius, quad_segs=6)
                ids = L.nodes_in(d)
                self.occ_esc.add(p.net, ids)
                self._esc_ids.setdefault(p.net, []).append(ids)
                self.zones.append((p.net, d, rc.escape_cost))
            if p.label in trap_pads and rc.trap_radius > 0:
                d = Point(p.x, p.y).buffer(rc.trap_radius, quad_segs=6)
                ids = L.nodes_in(d)
                self.occ_trap.add(p.net, ids)
                self._trap_ids.setdefault(p.net, []).append(ids)
                self.zones.append((p.net, d, rc.trap_cost))
        self.done: set[str] = set()
        self.ext: dict[str, object] = {}                 # pad label -> pre-placed escape (stub + landing pad)
        self.landing = np.zeros(L.n, bool)
        self._landing_at: dict[str, tuple[float, float]] = {}
        self.jump_used = np.zeros(L.n, bool)             # too close to an existing jumper / bridge hole
        # the design's own tracks kept as they are: net -> {"geoms": [(layer, g)], "bridges": [(x, y)]}
        self.kept = kept or {}
        self.kept_active: set[str] = set()
        for net in sorted(self.kept):
            self._add_kept(net)
        # original track corridors of re-routed nets: net -> layered node ids that cost less for it
        self.hints: dict[str, np.ndarray] = {}
        for net, lines in sorted((hints or {}).items()):
            ids = [self._lift(L.nodes_in(g.buffer(self.w / 2)), (lay,)) for lay, g in lines if lay < layers]
            if ids:
                self.hints[net] = np.unique(np.concatenate(ids))
        for lab in sorted(escapes or ()):
            p = next((q for q in pads if q.label == lab), None)
            if p is not None:
                self._plan_escape(p)

    # ---- layers --------------------------------------------------------------------------------------
    def _pad_layers(self, p: RPad) -> tuple:
        return tuple(sorted(k for k in p.join if k < self.NL))

    def _lift(self, ids2: np.ndarray, layers) -> np.ndarray:
        """2D lattice ids -> layered ids on the given layers."""
        layers = tuple(layers)
        if layers == (0,):
            return ids2
        return np.concatenate([ids2 + lay * self.Ln for lay in layers]) if layers else ids2[:0]

    # ---- occupancy -----------------------------------------------------------------------------------
    def add_piece(self, net: str, geom, routed: bool = False, escape: str = "", layers=None) -> None:
        layers = self.all_layers if layers is None else tuple(layers)
        hard = geom.buffer(self.r_hard, quad_segs=6)
        soft = geom.buffer(self.r_soft, quad_segs=6)
        jump = geom.buffer(self.r_jump, quad_segs=6)
        ids = tuple(self._lift(self.lat.nodes_in(g), layers) for g in (hard, soft, jump))
        for occ, i in zip((self.occ_hard, self.occ_soft, self.occ_jump), ids):
            occ.add(net, i)
        self.pieces.append(Piece(net, geom, hard, soft, routed, ids, escape, layers))
        self._tree = None

    def _add_routed(self, net: str, geom, layers) -> None:
        self.add_piece(net, geom, routed=True, layers=layers)
        for lay in layers:
            self.routed_by_net.setdefault(net, []).append((lay, geom))

    def _add_hole(self, net: str, kind: str, xy) -> None:
        hd = self.cfg.hole_d(self.cfg.copper.jumper_drill if kind == "jumper" else self.cfg.copper.via_drill)
        self.jump_used[self.lat.nodes_in(Point(xy).buffer(self.land_d + self.gap))] = True
        self.holes_added.append(Hole(xy[0], xy[1], polyhole(xy[0], xy[1], hd, self.cfg.printer.hole_sides),
                                     f"{kind}:{net}"))

    def _add_kept(self, net: str) -> None:
        k = self.kept[net]
        for lay, g in k.get("geoms", []):
            if lay < self.NL:
                self._add_routed(net, g, (lay,))
        for xy in k.get("bridges", []):
            self._add_routed(net, disk(xy[0], xy[1], self.vp / 2, 0.01), self.all_layers)
            self._add_hole(net, "bridge", xy)
        self.kept_active.add(net)

    # ---- rip-up support ------------------------------------------------------------------------------
    def _occs(self):
        return (self.occ_hard, self.occ_soft, self.occ_jump, self.occ_esc, self.occ_trap)

    def snapshot(self) -> dict:
        """Everything routing changes, so a rip-up attempt that makes things worse can be undone."""
        return {"occ": [(o.count.copy(), dict(o.own)) for o in self._occs()],
                "pieces": list(self.pieces), "routed": {k: list(v) for k, v in self.routed_by_net.items()},
                "holes": list(self.holes_added), "done": set(self.done), "ext": dict(self.ext),
                "landing": self.landing.copy(), "jump_used": self.jump_used.copy(),
                "kept": set(self.kept_active)}

    def restore(self, snap: dict) -> None:
        for o, (count, own) in zip(self._occs(), snap["occ"]):
            o.count, o.own = count.copy(), dict(own)
        self.pieces = list(snap["pieces"])
        self.routed_by_net = {k: list(v) for k, v in snap["routed"].items()}
        self.holes_added = list(snap["holes"])
        self.done = set(snap["done"])
        self.ext = dict(snap["ext"])
        self.landing = snap["landing"].copy()
        self.jump_used = snap["jump_used"].copy()
        self.kept_active = set(snap["kept"])
        self._tree = None

    def rip(self, net: str) -> None:
        """Take a net's traces, jumpers, bridges and pre-placed escapes out again (its pads stay)."""
        for p in self.pieces:
            if p.net == net and p.escape:
                self.ext.pop(p.escape, None)
        self.pieces = [p for p in self.pieces if not (p.net == net and (p.routed or p.escape))]
        for k, occ in enumerate((self.occ_hard, self.occ_soft, self.occ_jump)):
            occ.remove(net)
            for p in self.pieces:
                if p.net == net:
                    occ.add(net, p.ids[k])
        self._tree = None
        self.routed_by_net.pop(net, None)
        self.kept_active.discard(net)
        self.landing[:] = False
        for g in self.ext.values():
            self._mark_landing(g)
        self.holes_added = [h for h in self.holes_added if h.label not in (f"jumper:{net}", f"bridge:{net}")]
        self.jump_used[:] = False
        for h in self.holes_added:
            if h.label.startswith(("jumper:", "bridge:")):
                self.jump_used[self.lat.nodes_in(Point(h.x, h.y).buffer(self.land_d + self.gap))] = True
        self.done.discard(net)
        for ids in self._esc_ids.get(net, []):
            self.occ_esc.add(net, ids)
        for ids in self._trap_ids.get(net, []):
            self.occ_trap.add(net, ids)

    def _pockets(self, net: str, layer: int):
        from scipy import ndimage
        L = self.lat
        ids = np.arange(L.n)
        own = np.isin(ids + layer * L.n, self.own_pad_nodes.get(net, np.empty(0, np.int64)))
        free = ((self.inside & ~self.occ_hard.blocked_for(net, ids + layer * L.n)) | own).reshape(L.ny, L.nx)
        lab, _ = ndimage.label(free, structure=np.ones((3, 3), int))
        return lab

    def blockers(self, net: str, labels: list[str], radius: float) -> list[str]:
        """Other nets whose traces wall in the given pads of `net` (within `radius` of each pad)."""
        from scipy import ndimage
        L = self.lat
        k = int(math.ceil((self.r_hard + self.w / 2) / L.g)) + 1
        by_label = {p.label: p for p in self.pads_by_net.get(net, [])}
        ring_ids = []
        for layer in self.all_layers:
            lab = None
            for lbl in labels:
                p = by_label.get(lbl)
                if p is None or layer not in self._pad_layers(p):
                    continue
                if lab is None:
                    lab = self._pockets(net, layer)
                c = lab.ravel()[L.nearest(p.x, p.y)]
                if c == 0:
                    continue
                pocket = lab == c
                ring = np.flatnonzero((ndimage.binary_dilation(pocket, iterations=k) & ~pocket).ravel())
                near = np.hypot(L.X[ring] - p.x, L.Y[ring] - p.y) <= radius
                ring_ids.append(ring[near] + layer * L.n)
        if not ring_ids:
            return []
        ring = np.unique(np.concatenate(ring_ids))
        found = set()
        for pc in self.pieces:
            if ((pc.routed or pc.escape) and pc.net != net and pc.net not in found
                    and np.isin(pc.ids[0], ring).any()):
                found.add(pc.net)
        return sorted(found)

    def _near(self, net: str, bounds, layer: int | None = None):
        if self._tree is None:
            self._tree = STRtree([p.hard for p in self.pieces])
        return [self.pieces[i] for i in self._tree.query(box(*bounds))
                if self.pieces[i].net != net and (layer is None or layer in self.pieces[i].layers)]

    def _hard_near(self, net: str, bounds, layer: int = 0):
        ps = self._near(net, bounds, layer)
        return unary_union([p.hard for p in ps]) if ps else None

    def _zones_near(self, net: str, bounds, layer: int = 0):
        """Hard keep-out, plus (zone, extra cost per mm) for soft clearance and escape/trap zones."""
        rc = self.cfg.route
        ps = self._near(net, bounds, layer)
        hard = unary_union([p.hard for p in ps]) if ps else None
        zones = []
        if ps and rc.soft_clearance_cost > 0:
            zones.append((unary_union([p.soft for p in ps]), rc.soft_clearance_cost))
        bb = box(*bounds)
        by_cost: dict[float, list] = {}
        for n, d, c in self.zones:
            if n != net and n not in self.done and d.intersects(bb):
                by_cost.setdefault(c, []).append(d)
        for c, ds in by_cost.items():
            zones.append((unary_union(ds), c))
        return hard, zones

    # ---- search graph --------------------------------------------------------------------------------
    def _graph(self, net: str, blk, jumpers: bool = True, layers=None):
        """Layered search graph of one block. Local node = layer slot * W*H + cell."""
        L = self.lat
        rc = self.cfg.route
        layers = self.all_layers if layers is None else tuple(layers)
        i0, i1, j0, j1 = blk
        W, H = i1 - i0, j1 - j0
        WH = W * H
        ids2 = L.block_ids(blk)
        own_all = self.own_pad_nodes.get(net, np.empty(0, np.int64))
        hint = self.hints.get(net)
        frees = []
        rows, cols, wts = [], [], []
        g = L.g
        lid = np.arange(WH).reshape(H, W)
        for s, lay in enumerate(layers):
            gl = ids2 + lay * L.n
            own = np.isin(gl, own_all)
            free = self.inside[ids2] & ~self.occ_hard.blocked_for(net, gl)
            soft = self.occ_soft.blocked_for(net, gl) & ~own
            esc = self.occ_esc.blocked_for(net, ids2) & ~own
            trap = self.occ_trap.blocked_for(net, ids2) & ~own
            cost = 1.0 + rc.soft_clearance_cost * soft + rc.escape_cost * esc + rc.trap_cost * trap
            if hint is not None:
                cost = np.where(np.isin(gl, hint), cost * rc.hint_factor, cost)
            frees.append(free)
            F = free.reshape(H, W)
            C = cost.reshape(H, W)
            off = s * WH
            for di, dj in ([(1, 0), (0, 1), (1, 1), (1, -1)] if rc.diagonal else [(1, 0), (0, 1)]):
                a_j = slice(max(0, -dj), H - max(0, dj))
                b_j = slice(max(0, -dj) + dj, H - max(0, dj) + dj)
                a_i, b_i = slice(0, W - di), slice(di, W)
                ok = F[a_j, a_i] & F[b_j, b_i]
                if di and dj:   # diagonal: both corner nodes must be free too
                    ok &= F[a_j, b_i] & F[b_j, a_i]
                length = g * (math.sqrt(2) if di and dj else 1.0)
                wv = length * (C[a_j, a_i] + C[b_j, b_i]) / 2
                a, b, wv = lid[a_j, a_i][ok] + off, lid[b_j, b_i][ok] + off, wv[ok]
                rows += [a, b]
                cols += [b, a]
                wts += [wv, wv]
        land = self.landing[ids2]
        # a jumper end / bridge pad fits here on every copper side
        pad_ok = self.jump_static[ids2] & ~self.jump_used[ids2]
        for lay, free in zip(layers, frees):
            gl = ids2 + lay * L.n
            pad_ok &= free & (~self.occ_jump.blocked_for(net, gl) | land) & ~np.isin(gl, own_all)
        if len(layers) > 1:   # bridges between the plates
            k = np.flatnonzero(pad_ok)
            for s in range(len(layers) - 1):
                a, b = k + s * WH, k + (s + 1) * WH
                wv = np.full(a.shape, rc.via_cost + g)
                rows += [a, b]
                cols += [b, a]
                wts += [wv, wv]
        if jumpers and self.cfg.jumpers_on and self.spans and 0 in layers:
            s0 = layers.index(0) * WH
            J = pad_ok.reshape(H, W)
            CM = self.court[ids2].reshape(H, W).astype(np.int32)
            csx, csy = np.cumsum(CM, axis=1), np.cumsum(CM, axis=0)
            for k in self.spans:
                for di, dj in ((k, 0), (0, k)):
                    if di >= W or dj >= H:
                        continue
                    ok = J[0:H - dj, 0:W - di] & J[dj:H, di:W]
                    if di:   # no part body between the two ends
                        ok &= (csx[:, k - 1:W - 1] - csx[:, 0:W - k]) == 0
                    else:
                        ok &= (csy[k - 1:H - 1, :] - csy[0:H - k, :]) == 0
                    a, b = lid[0:H - dj, 0:W - di][ok] + s0, lid[dj:H, di:W][ok] + s0
                    wv = np.full(a.shape, rc.jumper_cost + k * g)
                    rows += [a, b]
                    cols += [b, a]
                    wts += [wv, wv]
        return ids2, layers, frees, rows, cols, wts

    def _exits(self, net: str, p: RPad, blk, free, layer: int = 0) -> list[tuple[int, float, list]]:
        """Straight rays from the pad's true centre to the first free lattice node, checked exactly."""
        L = self.lat
        i0, i1, j0, j1 = blk
        W = i1 - i0
        n0 = L.nearest(p.x, p.y)

        def local(n):
            ii, jj = L.ij(n)
            return (jj - j0) * W + (ii - i0) if (i0 <= ii < i1 and j0 <= jj < j1) else None

        c = (p.x, p.y)
        loc0 = local(n0)
        if loc0 is not None and free[loc0] and math.dist(c, L.xy(n0)) < 1e-6:
            return [(loc0, 1e-3, [c])]
        reach = self.cfg.route.exit_length
        hard = self._hard_near(net, (p.x - reach - 3, p.y - reach - 3, p.x + reach + 3, p.y + reach + 3), layer)
        hard_p = prepared.prep(hard) if hard is not None else None
        out, seen = [], set()
        step = L.g / 2
        for dx, dy in DIRS8:
            t = 0.0
            while t <= reach:
                q = (p.x + dx * t, p.y + dy * t)
                if t > 0:
                    seg = LineString([c, q])
                    if (hard_p is not None and hard_p.intersects(seg)) or not self.board_in.contains(Point(q)):
                        break
                n = L.nearest(*q)
                loc = local(n)
                if loc is not None and free[loc]:
                    nq = L.xy(n)
                    if math.dist(q, nq) < 1e-6 or hard_p is None or not hard_p.intersects(LineString([q, nq])):
                        if loc not in seen:
                            poly = [c] + ([q] if t > 0 else []) + [nq]
                            poly = [pt for k, pt in enumerate(poly) if k == 0 or math.dist(pt, poly[k - 1]) > 1e-6]
                            out.append((loc, max(LineString(poly).length if len(poly) > 1 else 0, 1e-3), poly))
                            seen.add(loc)
                        break
                t += step
        return out

    def _search(self, net: str, src_geom, src_pads: list[RPad], targets: list, blk, jumpers: bool = True,
                layers=None, tgt_extra: dict | None = None):
        """targets: [(key, RPad or geometry on layer 0)]. Returns (segments, key) or None.

        src_geom: {layer: geometry} (or None). tgt_extra: pad label -> [(layer, geometry)] that also
        counts as reaching that pad. Segments: ("trace", layer, [pts]), ("jump", a, b), ("via", xy).
        """
        L = self.lat
        ids2, layers, frees, rows, cols, wts = self._graph(net, blk, jumpers, layers)
        WH = ids2.size
        N = WH * len(layers)
        slot = {lay: s for s, lay in enumerate(layers)}
        V = 0
        vpolys: dict[tuple[int, int], list] = {}
        src: list[int] = []
        for lay, gm in sorted((src_geom or {}).items()):
            if lay in slot and gm is not None and not gm.is_empty:
                hit = shapely.intersects_xy(gm, L.X[ids2], L.Y[ids2]) & frees[slot[lay]]
                src += list(np.nonzero(hit)[0] + slot[lay] * WH)

        def add_virtual(p: RPad) -> int | None:
            nonlocal V
            ex = []
            for lay in self._pad_layers(p):
                if lay not in slot:
                    continue
                s = slot[lay]
                extra = p.join.get(lay, 0.0)
                ex += [(loc + s * WH, wgt + extra, poly) for loc, wgt, poly in
                       self._exits(net, p, blk, frees[s], lay)]
            if not ex:
                return None
            v = N + V
            V += 1
            for loc, wgt, poly in ex:
                rows.append(np.array([v, loc]))
                cols.append(np.array([loc, v]))
                wts.append(np.array([wgt, wgt]))
                vpolys[(v, loc)] = poly
            return v

        for p in src_pads:
            v = add_virtual(p)
            if v is not None:
                src.append(v)
        tgt_of: dict[int, int] = {}

        def add_geom_targets(lay, gm, k):
            if lay not in slot:
                return
            s = slot[lay]
            for t in np.nonzero(shapely.intersects_xy(gm, L.X[ids2], L.Y[ids2]) & frees[s])[0]:
                tgt_of.setdefault(int(t) + s * WH, k)

        for k, (_, obj) in enumerate(targets):
            if isinstance(obj, RPad):
                v = add_virtual(obj)
                if v is not None:
                    tgt_of[v] = k
                e = self.ext.get(obj.label)
                if e is not None:
                    add_geom_targets(0, e, k)
                for lay, gm in (tgt_extra or {}).get(obj.label, ()):
                    add_geom_targets(lay, gm, k)
            else:
                add_geom_targets(0, obj, k)
        if not src or not tgt_of:
            return None
        r = np.concatenate(rows) if rows else np.empty(0, np.int64)
        c_ = np.concatenate(cols) if cols else np.empty(0, np.int64)
        w_ = np.concatenate(wts) if wts else np.empty(0)
        G = coo_matrix((w_, (r, c_)), shape=(N + V, N + V)).tocsr()
        dist, pred, _ = dijkstra(G, directed=True, indices=np.array(sorted(set(src))), min_only=True,
                                 return_predecessors=True)
        tl = np.array(sorted(tgt_of), dtype=np.int64)
        dt = dist[tl]
        best = int(np.argmin(dt))
        if not np.isfinite(dt[best]):
            return None
        t = int(tl[best])
        path = [t]
        while pred[path[-1]] >= 0:
            path.append(int(pred[path[-1]]))
        path.reverse()
        return self._decode(path, N, WH, ids2, layers, vpolys), targets[tgt_of[t]][0]

    def _decode(self, path, N, WH, ids2, layers, vpolys) -> list:
        """Node path -> trace runs per layer, bridges (layer changes) and jumpers (long hops)."""
        L = self.lat
        segs: list = []
        cur: list = []
        cur_lay = layers[0]
        for k, n in enumerate(path):
            if n >= N:                                  # virtual pad node
                if k > 0:                               # arriving: run into the pad centre
                    cur = cur + list(reversed(vpolys[(n, path[k - 1])]))[1:]
                    if k < len(path) - 1:
                        segs.append(("trace", cur_lay, cur))
                        cur = []
                if k < len(path) - 1:                   # leaving: exit ray to the lattice
                    nxt = path[k + 1]
                    cur, cur_lay = list(vpolys[(n, nxt)]), layers[nxt // WH]
                continue
            s, cell = divmod(n, WH)
            lay = layers[s]
            xy = L.xy(int(ids2[cell]))
            prev = path[k - 1] if k > 0 else None
            if prev is None or prev >= N:
                if not cur:
                    cur, cur_lay = [xy], lay
                elif math.dist(cur[-1], xy) > 1e-9:
                    cur.append(xy)
                continue
            ps, pcell = divmod(prev, WH)
            if ps != s:                                 # bridge between the plates
                segs.append(("trace", cur_lay, cur))
                segs.append(("via", xy))
                cur, cur_lay = [xy], lay
                continue
            pi, pj = L.ij(int(ids2[pcell]))
            ni, nj = L.ij(int(ids2[cell]))
            if max(abs(pi - ni), abs(pj - nj)) > 1:     # jumper
                segs.append(("trace", cur_lay, cur))
                segs.append(("jump", cur[-1], xy))
                cur = [xy]
                continue
            if math.dist(cur[-1], xy) > 1e-9:
                cur.append(xy)
        segs.append(("trace", cur_lay, cur))
        return segs

    def _connect(self, net: str, src_geom, src_pads: list[RPad], targets: list[RPad], tgt_extra=None):
        L = self.lat
        tg = [(p, p) for p in targets]
        pts = [Point(p.x, p.y) for p in src_pads]
        sg = unary_union([g for _, g in sorted((src_geom or {}).items()) if g is not None] + pts)
        tc = sg.centroid
        near = sorted(targets, key=lambda p: (p.x - tc.x) ** 2 + (p.y - tc.y) ** 2)[:3]
        geo = unary_union([sg] + [Point(p.x, p.y) for p in near])
        m = self.cfg.route.search_margin
        found = self._search(net, src_geom, src_pads, tg, L.block(geo.bounds, m), tgt_extra=tgt_extra)
        if found is None:
            found = self._search(net, src_geom, src_pads, tg, (0, L.nx, 0, L.ny), tgt_extra=tgt_extra)
        return found

    # ---- trapped pads --------------------------------------------------------------------------------
    def _trapped(self, net: str, pads: list[RPad]) -> list[str]:
        """Pads of `net` sitting in a pocket of free space smaller than the net's largest one."""
        L = self.lat
        best: dict[str, int] = {}
        for layer in self.all_layers:
            mine = [p for p in pads if layer in self._pad_layers(p)]
            if not mine:
                continue
            lab = self._pockets(net, layer)
            sizes = np.bincount(lab.ravel())
            for p in mine:
                best[p.label] = max(best.get(p.label, 0), int(sizes[lab.ravel()[L.nearest(p.x, p.y)]]))
        if not best:
            return []
        big = max(best.values())
        return [k for k, s in best.items() if s < 0.5 * big]

    def _plan_escape(self, p: RPad) -> None:
        """Pre-place a short stub (solder side) from a trapped pad to the nearest spot a jumper end or
        a bridge can land on."""
        L = self.lat
        blk = L.block(Point(p.x, p.y).buffer(self.cfg.route.trap_radius * 2).bounds)
        ids = L.block_ids(blk)
        ok = self.jump_static[ids].copy()
        for lay in self.all_layers:
            ok &= ~self.occ_jump.blocked_for(p.net, ids + lay * L.n)
        others = [q for q in self.pads if q.net != p.net]
        if others and self.cfg.route.escape_radius > 0:   # keep clear of other pads' escape zones if possible
            far = unary_union([Point(q.x, q.y).buffer(self.cfg.route.escape_radius + self.land_d / 2, quad_segs=4)
                               for q in others])
            clear = ok & ~shapely.intersects_xy(far, L.X[ids], L.Y[ids])
            if clear.any():
                ok = clear
        cand = ids[ok]
        if cand.size == 0:
            return
        targets = [(int(i), Point(L.xy(int(i))).buffer(0.1)) for i in cand]
        found = self._search(p.net, None, [p], targets, blk, jumpers=False, layers=(0,))
        if found is None:
            return
        segs, land = found
        pts = [pt for kind, *rest in segs if kind == "trace" for pt in rest[1]]
        lx, ly = L.xy(land)
        geo = disk(lx, ly, self.land_d / 2, 0.01)
        if len(pts) > 1:
            geo = geo.union(LineString(_collapse(pts)).buffer(self.w / 2, quad_segs=8))
        self.add_piece(p.net, geo, escape=p.label, layers=(0,))
        self.routed_by_net.setdefault(p.net, []).append((0, geo))
        self.ext[p.label] = geo
        self._landing_at[p.label] = (lx, ly)
        self._mark_landing(geo)

    def _mark_landing(self, geo) -> None:
        lab = next((k for k, g in self.ext.items() if g is geo), None)
        if lab is not None and lab in self._landing_at:
            lx, ly = self._landing_at[lab]
            self.landing[self.lat.nodes_in(Point(lx, ly).buffer(0.3))] = True

    # ---- geometry ------------------------------------------------------------------------------------
    def _taut(self, net: str, pts: list[tuple[float, float]], layer: int = 0) -> list[tuple[float, float]]:
        """Shortcut corners when the straight segment is clear and costs no more than the detour."""
        pts = _collapse(pts)
        if len(pts) < 3:
            return pts
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        m = self.cfg.route.trap_radius + 1
        hard, zones = self._zones_near(net, (min(xs) - m, min(ys) - m, max(xs) + m, max(ys) + m), layer)
        hard_p = prepared.prep(hard) if hard is not None else None

        def cost(line) -> float:
            c = line.length
            for z, k in zones:
                if z.intersects(line):
                    c += k * z.intersection(line).length
            return c

        out = [pts[0]]
        i = 0
        while i < len(pts) - 1:
            j_best = i + 1
            for j in range(len(pts) - 1, i + 1, -1):
                sub = LineString(pts[i:j + 1])
                if hard_p is not None and hard_p.intersects(sub):
                    continue        # leave escapes from tight spots alone
                seg = LineString([pts[i], pts[j]])
                if not self.board_in.contains(seg) or (hard_p is not None and hard_p.intersects(seg)):
                    continue
                if cost(seg) <= cost(sub) + 1e-6:
                    j_best = j
                    break
            out.append(pts[j_best])
            i = j_best
        return out

    # ---- nets ----------------------------------------------------------------------------------------
    def _kept_clusters(self, net: str, pads: list[RPad]) -> list[tuple[list, list]]:
        """Group the net's kept copper with the pads it touches: [(pad labels, [(layer, geom)])]."""
        k = self.kept.get(net)
        if not k or net not in self.kept_active:
            return []
        items = [(lay, g) for lay, g in k.get("geoms", []) if lay < self.NL]
        groups = []                                     # item indices that are one bridge
        for x, y in k.get("bridges", []):
            d = disk(x, y, self.vp / 2, 0.01)
            groups.append([len(items) + i for i in range(self.NL)])
            items += [(lay, d) for lay in self.all_layers]
        n_it = len(items)
        parent = list(range(n_it + len(pads)))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i
        for js in groups:
            for j in js[1:]:
                parent[find(j)] = find(js[0])
        for i, (la, ga) in enumerate(items):
            for j in range(i + 1, n_it):
                lb, gb = items[j]
                if la == lb and ga.intersects(gb):
                    parent[find(i)] = find(j)
            for q, p in enumerate(pads):
                if la in self._pad_layers(p) and ga.intersects(p.copper):
                    parent[find(i)] = find(n_it + q)
        out: dict[int, tuple[list, list]] = {}
        for i, it in enumerate(items):
            out.setdefault(find(i), ([], []))[1].append(it)
        for q, p in enumerate(pads):
            r = find(n_it + q)
            if r in out:
                out[r][0].append(p.label)
        return [v for _, v in sorted(out.items()) if v[0]]

    def route_net(self, net: str) -> NetResult:
        res = NetResult(net)
        pads = list(self.pads_by_net.get(net, []))
        if len(pads) < 2:
            self.done.add(net)
            return res
        cx = sum(p.x for p in pads) / len(pads)
        cy = sum(p.y for p in pads) / len(pads)
        pads.sort(key=lambda p: ((p.x - cx) ** 2 + (p.y - cy) ** 2, p.label))
        by_label = {p.label: p for p in pads}
        clusters = self._kept_clusters(net, pads)
        if net in self.kept_active:
            res.kept = True
            res.kept_bridges = [Bridge(net, x, y) for x, y in self.kept[net].get("bridges", [])]
        cl_of = {lab: i for i, (labs, _) in enumerate(clusters) for lab in labs}
        absorbed: set[int] = set()
        if clusters:   # start from the kept cluster with the most pads
            first = max(range(len(clusters)), key=lambda i: (len(clusters[i][0]), -i))
            start = min((by_label[lab] for lab in clusters[first][0]), key=pads.index)
        else:
            start = pads[0]
        src_pads: list[RPad] = []
        src_geo: dict[int, list] = {}
        cu: dict[int, list] = {}

        def connect_pad(p: RPad, first: bool = False):
            stack = [p]
            while stack:
                q = stack.pop()
                if q in src_pads:
                    continue
                src_pads.append(q)
                for lay in self._pad_layers(q):
                    cu.setdefault(lay, []).append(q.copper)
                if q.label in self.ext:
                    src_geo.setdefault(0, []).append(self.ext[q.label])
                    if first:
                        cu.setdefault(0, []).append(self.ext[q.label])
                ci = cl_of.get(q.label)
                if ci is not None and ci not in absorbed:
                    absorbed.add(ci)
                    for lay, g in clusters[ci][1]:
                        src_geo.setdefault(lay, []).append(g)
                        cu.setdefault(lay, []).append(g)
                    stack += [by_label[lab] for lab in reversed(clusters[ci][0])]

        connect_pad(start, first=True)
        remaining = [p for p in pads if p not in src_pads]
        while remaining:
            extra = {}
            for p in remaining:
                ci = cl_of.get(p.label)
                if ci is not None and ci not in absorbed:
                    extra[p.label] = clusters[ci][1]
            sg = {lay: unary_union(gs) for lay, gs in sorted(src_geo.items()) if gs} or None
            found = self._connect(net, sg, src_pads, remaining, extra)
            if found is None:
                res.unconnected += [p.label for p in remaining]
                res.trapped = self._trapped(net, pads)
                break
            segs, target = found
            segs = _merge_jumps(segs, self.land_d + self.gap + 0.5)
            new_geoms = []                                   # (layers, geom)
            for seg in segs:
                if seg[0] == "jump":
                    j = Jumper(net, seg[1], seg[2])
                    res.jumpers.append(j)
                    for xy in (j.a, j.b):
                        self._add_hole(net, "jumper", xy)
                        new_geoms.append(((0,), disk(xy[0], xy[1], self.jp / 2, 0.01)))
                        if self.NL > 1:                      # the hole also goes through the top plate
                            new_geoms.append(((1,), self.holes_added[-1].poly))
                    continue
                if seg[0] == "via":
                    xy = seg[1]
                    res.bridges.append(Bridge(net, xy[0], xy[1]))
                    self._add_hole(net, "bridge", xy)
                    new_geoms.append((self.all_layers, disk(xy[0], xy[1], self.vp / 2, 0.01)))
                    continue
                lay, pts = seg[1], seg[2]
                if len(pts) < 2:
                    continue
                pts = self._taut(net, pts, lay)
                res.traces.append(pts)
                res.trace_layers.append(lay)
                res.length += LineString(pts).length
                new_geoms.append(((lay,), LineString(pts).buffer(self.w / 2, quad_segs=8)))
            for lays, g in new_geoms:
                self._add_routed(net, g, lays)
                for lay in lays:
                    cu.setdefault(lay, []).append(g)
                    src_geo.setdefault(lay, []).append(g)
            grown = {lay: unary_union(gs) for lay, gs in cu.items()}
            done_now = [p for p in remaining if p is target or
                        any(lay in grown and grown[lay].intersects(p.copper) for lay in self._pad_layers(p))]
            for p in done_now:
                connect_pad(p)
            remaining = [p for p in remaining if p not in src_pads]
        self.done.add(net)
        self.occ_esc.remove(net)
        self.occ_trap.remove(net)
        return res


def _merge_jumps(segs: list, min_between: float) -> list:
    """jump(a,b) + short trace + jump(c,d) -> one jumper a..d (holes would otherwise crowd)."""
    out: list = []
    for seg in segs:
        out.append(seg)
        while len(out) >= 3 and out[-1][0] == "jump" and out[-2][0] == "trace" and out[-3][0] == "jump":
            pts = out[-2][2]
            if len(pts) > 1 and LineString(pts).length >= min_between:
                break
            a_, d_ = out[-3][1], out[-1][2]
            del out[-3:]
            out.append(("jump", a_, d_))
    return out


def _collapse(pts):
    """Drop repeated points and points in the middle of straight runs."""
    q = [pts[0]] + [b for a, b in zip(pts, pts[1:]) if math.dist(a, b) > 1e-9] if pts else []
    if len(q) < 3:
        return q
    out = [q[0]]
    for a, b, c in zip(q, q[1:], q[2:]):
        d1 = (b[0] - a[0], b[1] - a[1])
        d2 = (c[0] - b[0], c[1] - b[1])
        if abs(d1[0] * d2[1] - d1[1] * d2[0]) > 1e-9 or (d1[0] * d2[0] + d1[1] * d2[1]) < 0:
            out.append(b)
    out.append(q[-1])
    return out
