"""Tabletop panel metrology, continuous deployment and daylight geometry (mm)."""

from __future__ import annotations

import math
import struct
from collections import defaultdict, deque
from dataclasses import dataclass
from itertools import combinations, pairwise
from pathlib import Path

Point = tuple[float, float]
Segment = tuple[Point, Point]
STL_FACE = struct.Struct("<12fH")
MAX_VISITS = 8192
EPS = 1e-9


@dataclass(frozen=True)
class Leaf:
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def width(self):
        return self.x1 - self.x0

    @property
    def depth(self):
        return self.y1 - self.y0


def _cuboid(triangles, thickness):
    """Prove each of six faces consists of two outward triangles on one diagonal."""
    vertices = set(p for tri in triangles for p in tri)
    planes = [sorted(set(axis)) for axis in zip(*vertices)]
    if len(vertices) != 8 or any(len(axis) != 2 for axis in planes):
        raise ValueError("Each leaf needs eight axis-aligned box corners")
    if planes[2] != [-thickness / 2, thickness / 2]:
        raise ValueError("Wrong film gauge or Z placement")
    faces = defaultdict(list)
    for a, b, c in triangles:
        axes = [i for i in range(3) if a[i] == b[i] == c[i]]
        if len(axes) != 1 or len({a, b, c}) != 3:
            raise ValueError("Degenerate or non-facial triangle")
        i = axes[0]
        j, k = (i + 1) % 3, (i + 2) % 3
        cross = (b[j] - a[j]) * (c[k] - a[k]) - (b[k] - a[k]) * (c[j] - a[j])
        if (cross > 0) != (a[i] == planes[i][1]):
            raise ValueError("Inverted triangle winding")
        faces[i, a[i]].append({a, b, c})
    if len(faces) != 6 or any(len(pair) != 2 for pair in faces.values()):
        raise ValueError("Need exactly two triangles on each box face")
    for first, second in faces.values():
        shared = first & second
        if len(shared) != 2 or sum(u != v for u, v in zip(*shared)) != 2:
            raise ValueError("Face must share a diagonal without holes or overlaps")
    (x0, x1), (y0, y1), _ = planes
    leaf = Leaf(x0, y0, x1, y1)
    if not 20 <= leaf.width <= 60 or leaf.depth < 90 or not y0 < 0 < y1:
        raise ValueError("Check leaf width, depth and Y=0 crossing")
    return leaf


def measure(path: Path, thickness: float) -> list[Leaf]:
    """Strict bounded binary STL. Every X plane belongs to exactly one leaf."""
    if path.suffix.lower() != ".stl" or path.is_symlink() or not path.is_file():
        raise ValueError("Supply one regular binary STL")
    limit = 84 + 12 * 12 * STL_FACE.size
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if not 84 <= len(data) <= limit:
        raise ValueError("Invalid STL length")
    count = struct.unpack_from("<I", data, 80)[0]
    if count % 12 or count < 24 or len(data) != 84 + count * STL_FACE.size:
        raise ValueError("Expected 2 to 12 boxes with 12 triangles each")
    triangles = []
    for values in STL_FACE.iter_unpack(data[84:]):
        if not all(map(math.isfinite, values)) or values[-1]:
            raise ValueError("Nonfinite STL or nonzero attribute")
        tri = [values[i : i + 3] for i in (3, 6, 9)]
        for x, y, z in tri:
            if not (
                x.is_integer()
                and y.is_integer()
                and abs(x) <= 220
                and abs(y) <= 120
                and abs(z) == thickness / 2
            ):
                raise ValueError("Check integer XY coordinates, limits and Z gauge")
        triangles.append(tri)
    xs = sorted({p[0] for tri in triangles for p in tri})
    if len(xs) != 2 * (count // 12):
        raise ValueError("Expected two distinct X planes per leaf")
    groups = [[] for _ in range(count // 12)]
    for tri in triangles:
        indices = {xs.index(p[0]) // 2 for p in tri}
        if len(indices) != 1:
            raise ValueError("Overlapping X extents or triangle spanning leaves")
        groups[indices.pop()].append(tri)
    return [_cuboid(group, thickness) for group in groups]


@dataclass(frozen=True)
class Link:
    root: float
    direction: int
    pitch: float
    label: str


def linkage(leaves, mount, fixture):
    links = []
    for side, name in [(-1, "L"), (1, "R")]:
        arm = [leaf for leaf in leaves if side * leaf.x0 > 0 and side * leaf.x1 > 0]
        if not arm:
            raise ValueError("Need leaves on both sides of X=0")
        root = 0 if mount == "center" else side * fixture.edge_mm
        direction = side if mount == "center" else -side
        pivot = root
        for index, leaf in enumerate(sorted(arm, key=lambda p: direction * p.x0)):
            near = leaf.x0 if direction == 1 else leaf.x1
            label = f"{name}{index + 1}"
            if near != pivot + direction * fixture.trim_mm:
                raise ValueError(
                    f"{label} needs a {fixture.trim_mm} mm setback from pivot X={pivot}"
                )
            pitch = leaf.width + 2 * fixture.trim_mm
            links.append(Link(root, direction, pitch, label))
            pivot += direction * pitch
            if side * pivot < 0:
                raise ValueError("Edge chains cannot reach past the center")
    if len(links) != len(leaves):
        raise ValueError("No leaf may straddle X=0")
    return links


def pose(links, angles, trim):
    segments, pivots = [], []
    for i, (link, angle) in enumerate(zip(links, angles, strict=True)):
        if not i or link.direction != links[i - 1].direction:
            x, z = link.root, 0.0
        dx = link.direction * math.cos(math.radians(angle))
        dz = math.sin(math.radians(angle))
        start = x + trim * dx, z + trim * dz
        x += link.pitch * dx
        z += link.pitch * dz
        segments.append((start, (x - trim * dx, z - trim * dz)))
        pivots.append(((x - link.root) * link.direction, z))
    return segments, pivots


def packing(links, angles, fixture, radius):
    _, pivots = pose(links, angles, fixture.trim_mm)
    u, z = zip((0, 0), *pivots)
    floor, ceiling = fixture.pocket_z_mm
    margin = min(
        min(u[1:]),
        fixture.pocket_reach_mm - max(u) - radius,
        min(z) - radius - floor,
        ceiling - max(z) - radius,
    )
    return {
        "nearest_pivot_mm": min(u[1:]),
        "reach_mm": max(u) + radius,
        "z_min_mm": min(z) - radius,
        "z_max_mm": max(z) + radius,
        "margin_mm": margin,
    }


def _point_distance(p, a, b):
    dx, dz = b[0] - a[0], b[1] - a[1]
    x, z = p[0] - a[0], p[1] - a[1]
    t = max(0, min(1, (x * dx + z * dz) / (dx * dx + dz * dz)))
    return math.hypot(x - t * dx, z - t * dz)


def _cross(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def distance(first: Segment, second: Segment) -> float:
    a, b = first
    c, d = second
    if _cross(a, b, c) * _cross(a, b, d) < 0 and _cross(c, d, a) * _cross(c, d, b) < 0:
        return 0.0
    return min(
        _point_distance(a, c, d),
        _point_distance(b, c, d),
        _point_distance(c, a, b),
        _point_distance(d, a, b),
    )


def _box_distance(segment, box):
    x, z, u, v = box
    if any(x <= a <= u and z <= b <= v for a, b in segment):
        return 0.0
    return min(
        distance(segment, edge) for edge in pairwise(((x, z), (u, z), (u, v), (x, v), (x, z)))
    )


def _gaps(segments, links, f, radius, speeds):
    x0, z0, x1, z1 = f.room_xz_mm
    for i, seg in enumerate(segments):
        label = links[i].label
        gap = min(min(x - x0, x1 - x, z - z0, z1 - z) for x, z in seg)
        yield gap - radius, speeds[i], label, "room"
        for k, box in enumerate(f.signs_xz_mm):
            yield _box_distance(seg, box) - radius, speeds[i], label, f"sign{k + 1}"
    for i, j in combinations(range(len(segments)), 2):
        same_arm = links[i].direction == links[j].direction
        # Common upstream translation cancels exactly. On one arm only
        # the pitches from i to j can change the relative position.
        speed = speeds[i] + speeds[j]
        if same_arm:
            speed = speeds[j]
            if i and links[i - 1].direction == links[i].direction:
                speed -= speeds[i - 1]
        yield distance(segments[i], segments[j]) - 2 * radius, speed, links[i].label, links[j].label


def deployment(links, frames, f, radius):
    """Certify closed time intervals by Lipschitz bounds or find a contact witness."""
    dt = f.duration_s / (len(frames) - 1)
    work = deque()
    worst = math.inf
    lower = math.inf
    peak = 0.0
    for k, (a, b) in enumerate(pairwise(frames)):
        speeds = []
        for i, link in enumerate(links):
            if not i or links[i - 1].direction != link.direction:
                speed = 0.0
            delta = abs(b[i] - a[i])
            peak = max(peak, delta / dt)
            speed += link.pitch * math.radians(delta)
            speeds.append(speed)
        work.append((k, 0.0, 1.0, speeds))
    if peak > f.max_deg_s + EPS:
        return {"state": "rate", "peak_deg_s": peak}
    visits = 0
    while work:
        k, lo, hi, speeds = work.popleft()
        if visits >= MAX_VISITS:
            return {
                "state": "unresolved",
                "interval_s": [(k + lo) * dt, (k + hi) * dt],
                "visits": visits,
            }
        mid = (lo + hi) / 2
        angles = [a + mid * (b - a) for a, b in zip(frames[k], frames[k + 1])]
        segments, _ = pose(links, angles, f.trim_mm)
        bound = math.inf
        visits += 1
        for gap, speed, first, second in _gaps(segments, links, f, radius, speeds):
            if not math.isfinite(gap):
                raise ArithmeticError("Nonfinite clearance")
            worst = min(worst, gap)
            if gap <= f.clearance_mm:
                return {
                    "state": "contact",
                    "pair": [first, second],
                    "at_s": (k + mid) * dt,
                    "gap_mm": gap,
                    "visits": visits,
                }
            # Every point travels at most half the interval times its speed
            # bound. Minimum set distance cannot drop by more than that.
            bound = min(bound, gap - speed * (hi - lo) / 2)
        if bound > f.clearance_mm + EPS:
            lower = min(lower, bound)
        elif hi - lo <= 2**-24:
            return {
                "state": "unresolved",
                "interval_s": [(k + lo) * dt, (k + hi) * dt],
                "visits": visits,
            }
        else:
            work.extend([(k, lo, mid, speeds), (k, mid, hi, speeds)])
    return {
        "state": "clear",
        "bound_mm": lower,
        "sample_min_mm": worst,
        "peak_deg_s": peak,
        "visits": visits,
    }


def shade(leaves, mat, path, height):
    """Extrema and integral of translated rectangles, disjoint by construction."""
    x0, y0, x1, y1 = mat
    area = (x1 - x0) * (y1 - y0)
    events = [(0, edge - x) for p in leaves for x in (p.x0, p.x1) for edge in (x0, x1)]
    events += [(1, edge - y) for p in leaves for y in (p.y0, p.y1) for edge in (y0, y1)]
    low = (math.inf, 0.0)
    mean = 0.0
    for (ta, sx, sy), (tb, ex, ey) in pairwise(path):
        origin = (sx * height, sy * height)
        shift = ((ex - sx) * height, (ey - sy) * height)
        cuts = {0.0, 1.0}
        for axis, offset in events:
            if shift[axis]:
                r = (offset - origin[axis]) / shift[axis]
                if 0 < r < 1:
                    cuts.add(r)

        def coverage(r):
            x = origin[0] + r * shift[0]
            y = origin[1] + r * shift[1]
            return (
                sum(
                    max(0, min(x1, p.x1 + x) - max(x0, p.x0 + x))
                    * max(0, min(y1, p.y1 + y) - max(y0, p.y0 + y))
                    for p in leaves
                )
                / area
            )

        for a, b in pairwise(sorted(cuts)):
            # Between edge crossings each clipped dimension is affine.
            # Simpson integrates their quadratic product exactly.
            start, mid, end = coverage(a), coverage((a + b) / 2), coverage(b)
            mean += (tb - ta) * (b - a) * (start + 4 * mid + end) / 6
            low = min(low, (start, ta + a * (tb - ta)), (end, ta + b * (tb - ta)))
            quadratic = 2 * (start + end - 2 * mid)
            if quadratic > 1e-14:
                vertex = (start + quadratic - end) / (2 * quadratic)
                if 0 < vertex < 1:
                    r = a + vertex * (b - a)
                    low = min(low, (coverage(r), ta + r * (tb - ta)))
    return {"minimum": low[0], "at_day": low[1], "mean": mean}
