"""Routing lattice and per-node occupancy counters."""
from __future__ import annotations

import math

import numpy as np
import shapely


class Lattice:
    """Nodes on a square grid of pitch g, aligned so that `anchor` is a node."""

    def __init__(self, bounds, g: float, anchor: tuple[float, float]):
        x0, y0, x1, y1 = bounds
        ax, ay = anchor
        self.g = g
        self.x0 = ax - g * math.ceil((ax - x0) / g - 1e-9)
        self.y0 = ay - g * math.ceil((ay - y0) / g - 1e-9)
        self.nx = int(math.floor((x1 - self.x0) / g + 1e-9)) + 1
        self.ny = int(math.floor((y1 - self.y0) / g + 1e-9)) + 1
        self.n = self.nx * self.ny
        ii, jj = np.meshgrid(np.arange(self.nx), np.arange(self.ny))
        self.X = (self.x0 + g * ii).ravel()
        self.Y = (self.y0 + g * jj).ravel()

    def ij(self, idx):
        return idx % self.nx, idx // self.nx

    def xy(self, idx) -> tuple[float, float]:
        return float(self.X[idx]), float(self.Y[idx])

    def nearest(self, x: float, y: float) -> int:
        i = min(max(int(round((x - self.x0) / self.g)), 0), self.nx - 1)
        j = min(max(int(round((y - self.y0) / self.g)), 0), self.ny - 1)
        return j * self.nx + i

    def block(self, bounds, pad: float = 0.0) -> tuple[int, int, int, int]:
        """Index range (i0, i1, j0, j1), inclusive-exclusive, covering bounds + pad."""
        x0, y0, x1, y1 = bounds
        i0 = max(0, int(math.floor((x0 - pad - self.x0) / self.g)))
        j0 = max(0, int(math.floor((y0 - pad - self.y0) / self.g)))
        i1 = min(self.nx, int(math.ceil((x1 + pad - self.x0) / self.g)) + 1)
        j1 = min(self.ny, int(math.ceil((y1 + pad - self.y0) / self.g)) + 1)
        return i0, i1, j0, j1

    def block_ids(self, blk) -> np.ndarray:
        i0, i1, j0, j1 = blk
        ii, jj = np.meshgrid(np.arange(i0, i1), np.arange(j0, j1))
        return (jj * self.nx + ii).ravel()

    def nodes_in(self, geom) -> np.ndarray:
        """Flat indices of nodes inside geom (boundary counts as inside)."""
        if geom is None or geom.is_empty:
            return np.empty(0, dtype=np.int64)
        ids = self.block_ids(self.block(geom.bounds))
        if ids.size == 0:
            return ids
        inside = shapely.intersects_xy(geom, self.X[ids], self.Y[ids])
        return ids[inside]


class Occupancy:
    """count[node] = number of nets whose keep-out covers the node."""

    def __init__(self, n: int):
        self.count = np.zeros(n, dtype=np.int32)
        self.own: dict[str, np.ndarray] = {}

    def add(self, net: str, idx: np.ndarray) -> None:
        if idx.size == 0:
            return
        cur = self.own.get(net)
        if cur is None:
            new = np.unique(idx)
            self.own[net] = new
        else:
            new = np.setdiff1d(idx, cur)
            self.own[net] = np.union1d(cur, new)
        self.count[new] += 1

    def remove(self, net: str) -> None:
        idx = self.own.pop(net, None)
        if idx is not None and idx.size:
            self.count[idx] -= 1

    def blocked_for(self, net: str, ids: np.ndarray) -> np.ndarray:
        c = self.count[ids]
        own = self.own.get(net)
        if own is None or own.size == 0:
            return c > 0
        return (c - np.isin(ids, own, assume_unique=False).astype(np.int32)) > 0
