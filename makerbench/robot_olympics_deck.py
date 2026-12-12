"""Measure a gridded deck and solve the foam token's distributed lift envelope."""

from __future__ import annotations

import struct
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

Deck = frozenset[tuple[int, int]]  # tile centres, mm
G = 9.81


def measure(path: Path) -> Deck:
    """Match all oriented faces, including cut walls, to one connected extrusion."""
    from shapely import Point, Polygon, box, union_all

    if path.name != "candidate.stl" or path.is_symlink():
        raise ValueError("Supply a regular file named candidate.stl")
    if not path.is_file() or path.stat().st_size > 200084:
        raise ValueError("Supply a binary STL with at most 4000 triangles")
    data = path.read_bytes()
    if len(data) < 84 or len(data) != 84 + 50 * struct.unpack_from("<I", data, 80)[0]:
        raise ValueError("Invalid binary STL length")
    planes = defaultdict(list)
    edges = Counter()
    for *values, _ in struct.iter_unpack("<12fH", data[84:]):
        if not np.isfinite(values).all():
            raise ValueError("Nonfinite STL data")
        xyz = np.array(values[3:]).reshape(3, 3)
        snapped = np.rint(xyz / [10, 10, 8]) * [10, 10, 8]
        if (
            (np.abs(xyz - snapped) > 1e-5).any()
            or (snapped < [-100, -70, 0]).any()
            or (snapped > [100, 70, 8]).any()
        ):
            raise ValueError("Vertices must lie on the deck lattice and inside its envelope")
        a, b, c = snapped.astype(int)
        normal = np.cross(b - a, c - a)
        if np.count_nonzero(normal) != 1:
            raise ValueError("Degenerate or oblique facet")
        axis = int(np.flatnonzero(normal)[0])
        key = (axis, a[axis], np.sign(normal[axis]))
        planes[key].append(Polygon(np.delete(snapped, axis, axis=1)))
        for u, v in ((a, b), (b, c), (c, a)):
            edges[tuple(u), tuple(v)] += 1
    if not edges or any(n != 1 or edges[v, u] != 1 for (u, v), n in edges.items()):
        raise ValueError("Need a closed, consistently wound manifold")
    top = union_all(planes.get((2, 8, 1), []))
    if top.geom_type != "Polygon" or top.is_empty:
        raise ValueError("Need one connected deck with outward winding")
    deck = frozenset(
        (x, y) for x in range(-95, 100, 10) for y in range(-65, 70, 10) if top.contains(Point(x, y))
    )
    # Matching the union alone would allow doubled material. Compare summed
    # triangle areas too. Integer coordinates make areas exact half-integers.
    expected = defaultdict(list)
    for x, y in deck:
        for sign in (-1, 1):
            expected[2, 4 + 4 * sign, sign].append(box(x - 5, y - 5, x + 5, y + 5))
            if (x + 10 * sign, y) not in deck:
                expected[0, x + 5 * sign, sign].append(box(y - 5, 0, y + 5, 8))
            if (x, y + 10 * sign) not in deck:
                expected[1, y + 5 * sign, sign].append(box(x - 5, 0, x + 5, 8))
    if planes.keys() != expected.keys():
        raise ValueError("Unexpected deck surface or missing wall")
    for key, triangles in planes.items():
        face = union_all(expected[key])
        if sum(t.area for t in triangles) != face.area or not union_all(triangles).equals(face):
            raise ValueError("Facets must cover each exposed tile face exactly once")
    for x in (-80, 80):
        for y in (-50, 50):
            if any((x + i, y + j) not in deck for i in (-5, 5) for j in (-5, 5)):
                raise ValueError(f"Missing 20 mm square mount at ({x},{y})")
    return deck


def lift_interval(deck: Deck, pressure_pa: float, offset_mm: tuple[int, int], foam_kg: float):
    """Exact acceleration interval for bounded forces at fixed tile centres.

    The force and two moments are a sum of segments [0, cap]*(1,x,y).
    This 3D zonotope has facet normals perpendicular to pairs of generators.
    Intersect every support slab with the line (mg, -36*m*a, 0). Restrict
    shear to |a| <= 0.6g, and require a 2D array for attitude control.
    """
    active = [(x, y) for x, y in sorted(deck) if max(abs(x), abs(y)) < 50]
    centres = [(x - offset_mm[0], y - offset_mm[1]) for x, y in active]
    rows = np.array([(1, x, y) for x, y in centres if max(abs(x), abs(y)) < 40])
    cap = 1e-4 * pressure_pa / (1 + (len(active) / 36) ** 2)
    if len(rows) < 3:
        return None
    i, j = np.triu_indices(len(rows), k=1)
    normals = np.cross(rows[i], rows[j])
    dots = normals @ rows.T
    if not dots.any():
        return None
    base = normals[:, 0] * foam_kg * G
    lower = cap * np.minimum(0, dots).sum(axis=1) - base
    upper = cap * np.maximum(0, dots).sum(axis=1) - base
    if (lower > 1e-10).any() or (upper < -1e-10).any():
        return None  # cannot even hover at rest
    slope = -36 * foam_kg * normals[:, 1]
    mask = slope != 0
    left, right = lower[mask] / slope[mask], upper[mask] / slope[mask]
    return max(-0.6 * G, float(np.minimum(left, right).max())), min(
        0.6 * G, float(np.maximum(left, right).min())
    )
