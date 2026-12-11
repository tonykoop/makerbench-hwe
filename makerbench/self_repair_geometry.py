"""Exact integer plate reconstruction and elastic pickup-film load cases."""

from __future__ import annotations

import math
import struct
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np

Cell = tuple[int, int]  # lower left corner of a square millimetre
Rect = list[int]


def cells(rect: Rect) -> set[Cell]:
    x, y, u, v = rect
    return {(i, j) for i in range(x, u) for j in range(y, v)}


def measure(path: Path) -> set[Cell]:
    """Validate a closed extrusion, including the walls around any through holes.

    The oriented boundary of each cap gives its winding on every open unit
    square. All facets in that cap have the same sign, so winding also counts
    coverage. The least possible wall area then excludes folded/extra walls.
    """
    if path.suffix.lower() != ".stl" or path.is_symlink() or not path.is_file():
        raise ValueError("Supply a regular binary STL")
    if not 84 <= path.stat().st_size <= 84 + 50 * 5000:
        raise ValueError("STL size outside 1 to 5000 facets")
    data = path.read_bytes()
    count = struct.unpack_from("<I", data, 80)[0]
    if not count or len(data) != 84 + 50 * count:
        raise ValueError("Invalid binary STL facet count")
    edges = set()
    spans = {0: Counter(), 3: Counter()}
    wall_area2 = 0
    for *values, attr in struct.iter_unpack("<12fH", data[84:]):
        if attr or not all(map(math.isfinite, values)):
            raise ValueError("Nonfinite STL data or nonzero attributes")
        if any(not v.is_integer() or abs(v) > 16 for v in values[3:]):
            raise ValueError("Use integer vertices in the shoe envelope")
        tri = [tuple(map(int, values[i : i + 3])) for i in (3, 6, 9)]
        if any(z not in (0, 3) for _, _, z in tri):
            raise ValueError("Only z=0 and z=3 vertices allowed")
        a, b, c = tri
        x, y, z = (b[i] - a[i] for i in range(3))
        u, v, w = (c[i] - a[i] for i in range(3))
        normal = (y * w - z * v, z * u - x * w, x * v - y * u)
        if sum(n != 0 for n in normal) != 1:
            raise ValueError("Degenerate or non-axis-aligned facet")
        if normal[2]:
            if (normal[2] > 0) != (a[2] == 3):
                raise ValueError("Cap winding must face outwards")
        else:
            wall_area2 += abs(normal[0]) + abs(normal[1])
        for p, q in ((a, b), (b, c), (c, a)):
            if (p, q) in edges:
                raise ValueError("Duplicate or inconsistently wound edge")
            edges.add((p, q))
            if not normal[2] and p[2] == q[2] and p[0] == q[0]:
                # Traverse the opposing cap edge, reversing the bottom.
                sign = (1 if p[1] > q[1] else -1) * (1 if p[2] else -1)
                for j in range(min(p[1], q[1]), max(p[1], q[1])):
                    spans[p[2]][p[0], j] += sign
    if any((q, p) not in edges for p, q in edges):
        raise ValueError("Open mesh or nonconforming triangulation")
    if dict(spans[0]) != dict(spans[3]):
        raise ValueError("Top and bottom profiles disagree")
    plate = set()
    for y in range(-16, 16):
        winding = 0
        for x in range(16, -17, -1):
            winding += spans[3][x, y]
            if winding not in (0, 1) or (x == -16 and winding):
                raise ValueError("Overlapping or malformed cap")
            if winding:
                plate.add((x - 1, y))
    if not cells([-2, -2, 2, 2]) <= plate:
        raise ValueError("Missing material under 4 mm wrist mount")
    seen = {(0, 0)}
    todo = list(seen)
    perimeter = 0
    while todo:
        x, y = todo.pop()
        for dx, dy in ((1, 0), (0, 1), (-1, 0), (0, -1)):
            n = x + dx, y + dy
            if n not in plate:
                perimeter += 1
                if (x + dx - dy, y + dy + dx) in plate and (x - dy, y + dx) not in plate:
                    raise ValueError("Pinched plate boundary")
            elif n not in seen:
                seen.add(n)
                todo.append(n)
    if seen != plate or wall_area2 != 6 * perimeter:
        raise ValueError("Need one connected plate with straight through walls")
    return plate


def locate(plate: set[Cell], pose: list[int]) -> set[Cell]:
    turns, dx, dy = pose
    for _ in range(turns):
        plate = {(-y - 1, x) for x, y in plate}
    return {(x + dx, y + dy) for x, y in plate}


def clearance(foot: set[Cell], pins: list[Rect]) -> int:
    """Minimum signed axis gap to the well or any projecting registration pin."""
    gap = 14
    for x, y in foot:
        gap = min(gap, x + 14, y + 14, 13 - x, 13 - y)
        for a, b, c, d in pins:
            gap = min(gap, max(a - x - 1, b - y - 1, x - c, y - d))
    return gap


@dataclass(frozen=True)
class Load:
    active_mm2: int
    peak_kpa: float | None
    lift_n: float


def loads(
    contact: set[Cell],
    com: list[float],
    mass_kg: float,
    shoe_kg: float,
    pull_n: float,
    accel: float,
    friction: float,
) -> Load:
    """Rigid load on equal independent bilateral springs. SI except moments in N mm."""
    lift = (mass_kg + shoe_kg) * (9.81 + accel) + pull_n
    if len(contact) < 3:
        return Load(len(contact), None, lift)
    xy = np.array(sorted(contact), dtype=float) + 0.5
    basis = np.column_stack((np.ones(len(xy)), xy))
    if np.linalg.matrix_rank(basis) < 3:
        return Load(len(contact), None, lift)
    peak = 0.0
    weight = mass_kg * 9.81
    for ax, ay, force in (
        (0, 0, weight + mass_kg * accel + pull_n),
        (accel, 0, weight),
        (-accel, 0, weight),
        (0, accel, weight),
        (0, -accel, weight),
    ):
        rhs = [force, force * com[0] + 8 * mass_kg * ax, force * com[1] + 8 * mass_kg * ay]
        tension = basis @ np.linalg.solve(basis.T @ basis, rhs)
        shear = mass_kg * math.hypot(ax, ay) / len(xy)
        demand = float(np.max(np.abs(tension))) + shear / friction
        if not math.isfinite(demand):
            raise ArithmeticError("Nonfinite contact solve")
        peak = max(peak, demand)
    return Load(len(contact), 1000 * peak, lift)
