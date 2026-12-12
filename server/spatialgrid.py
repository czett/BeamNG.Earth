"""A uniform bucket grid over 2D boxes (xy metres): index a tile's long things once, then ask only the buckets a box
or a short reach touches.

Two loops added with 23ca8d3e9 (Dortmund-Aplerbeck) scanned every thing against every other thing on a road tile: the
capped ends of every sidewalk run against every curbless road (roads._side_street_end_cuts, W x R) and every paved
parking lot against every curbed road, per ring sample (parking._lot_curb_cut_segments_from_polys, L x R x S). On a
city centre's tile (Dortmund 51.4988,7.5531: hundreds of runs, roads and lots) that is millions of small numpy calls
in one Python thread, the near tiles did not finish, and the plans that waited on them stalled
(grading._plan_missing's "plans" threads, 2026-12-12). The grid makes both linear in the things near each other.

Buckets are squares of `cell` metres; an item is filed under every bucket its box touches, so a query is a superset of
what a plain scan would keep and the callers' exact tests decide (their answers do not change). Below `grain` items a
plain scan is cheaper than the index: near() returns everything then, in insertion order.
"""
import math

GRAIN = 24          # items below which a scan beats the index (a rural tile's few roads)


class BoxGrid:
    """Items (tuples, lists, or any object) filed under the cells of a uniform grid: add them by box or polyline,
    ask near() for the ones whose buckets a box touches."""

    def __init__(self, cell=32.0, grain=GRAIN):
        self.cell = max(1.0, float(cell))
        self.grain = int(grain)
        self._items = []
        self._buckets = {}
        self.x0 = self.y0 = math.inf
        self.x1 = self.y1 = -math.inf

    def __len__(self):
        return len(self._items)

    def __iter__(self):
        return iter(self._items)

    def add_box(self, x0, y0, x1, y1, item):
        """File item under the buckets box (x0, y0, x1, y1) touches."""
        x0, y0, x1, y1 = float(x0), float(y0), float(x1), float(y1)
        i = len(self._items)
        self._items.append(item)
        c = self.cell
        for ix in range(int(math.floor(x0 / c)), int(math.floor(x1 / c)) + 1):
            for iy in range(int(math.floor(y0 / c)), int(math.floor(y1 / c)) + 1):
                self._buckets.setdefault((ix, iy), []).append(i)
        self.x0, self.y0 = min(self.x0, x0), min(self.y0, y0)
        self.x1, self.y1 = max(self.x1, x1), max(self.y1, y1)
        return i

    def add_line(self, xy, item):
        """File item under the buckets its polyline's segments cross (a voxel walk per segment: a long road crossing a
        cell with no vertex in it is filed there too, and only the cells it crosses are visited)."""
        n = len(xy)
        if n == 0:
            return None
        if n == 1:
            return self.add_box(xy[0][0], xy[0][1], xy[0][0], xy[0][1], item)
        i = len(self._items)
        self._items.append(item)
        c = self.cell
        bx0 = by0 = math.inf
        bx1 = by1 = -math.inf
        for j in range(n - 1):
            ax, ay = float(xy[j][0]), float(xy[j][1])
            ex, ey = float(xy[j + 1][0]), float(xy[j + 1][1])
            bx0, by0 = min(bx0, ax, ex), min(by0, ay, ey)
            bx1, by1 = max(bx1, ax, ex), max(by1, ay, ey)
            if max(abs(ex - ax), abs(ey - ay)) < 1e-9:
                self._buckets.setdefault((int(math.floor(ax / c)), int(math.floor(ay / c))), []).append(i)
                continue
            self._cross(ax, ay, ex, ey, i)
        self.x0, self.y0 = min(self.x0, bx0), min(self.y0, by0)
        self.x1, self.y1 = max(self.x1, bx1), max(self.y1, by1)
        return i

    def _cross(self, ax, ay, ex, ey, i):
        """Append item i to every bucket the segment (ax, ay) -> (ex, ey) passes through (Amanatides-Woo)."""
        c = self.cell
        dx, dy = ex - ax, ey - ay
        ix, iy = int(math.floor(ax / c)), int(math.floor(ay / c))
        stepx = 1 if dx > 0 else (-1 if dx < 0 else 0)
        stepy = 1 if dy > 0 else (-1 if dy < 0 else 0)
        tdx = c / abs(dx) if dx else math.inf
        tdy = c / abs(dy) if dy else math.inf
        tx = (((ix + 1) * c - ax) / dx if dx > 0 else (ix * c - ax) / dx) if dx else math.inf
        ty = (((iy + 1) * c - ay) / dy if dy > 0 else (iy * c - ay) / dy) if dy else math.inf
        self._buckets.setdefault((ix, iy), []).append(i)
        seen = {(ix, iy)}
        while True:
            if tx <= ty:
                if tx > 1.0:
                    break
                ix += stepx
                tx += tdx
            else:
                if ty > 1.0:
                    break
                iy += stepy
                ty += tdy
            if (ix, iy) not in seen:
                seen.add((ix, iy))
                self._buckets.setdefault((ix, iy), []).append(i)

    def near(self, x0, y0, x1, y1):
        """Every item whose buckets the box (x0, y0, x1, y1) touches, once, in the order they were added (a superset
        of the items whose own boxes a caller's exact test accepts)."""
        if len(self._items) < self.grain:
            return list(self._items)
        x0, y0, x1, y1 = float(x0), float(y0), float(x1), float(y1)
        if x1 < self.x0 or x0 > self.x1 or y1 < self.y0 or y0 > self.y1:
            return []           # (outside every item's box: nothing to ask)
        c = self.cell
        seen = set()
        for ix in range(int(math.floor(x0 / c)), int(math.floor(x1 / c)) + 1):
            for iy in range(int(math.floor(y0 / c)), int(math.floor(y1 / c)) + 1):
                got = self._buckets.get((ix, iy))
                if got:
                    seen.update(got)
        return [self._items[i] for i in sorted(seen)]

    def near_point(self, x, y, reach=0.0):
        """Every item whose buckets the point's box grown by reach touches."""
        return self.near(float(x) - reach, float(y) - reach, float(x) + reach, float(y) + reach)
