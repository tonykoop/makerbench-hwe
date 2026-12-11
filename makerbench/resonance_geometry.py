"""Recover wooden spans, boundary conditions and playable contacts from binary STL."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

import numpy as np
import trimesh
from pydantic import BaseModel, ConfigDict, Field

from .geometry import split_bodies


class PlayingPoint(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    material: str
    mellow_mm: float
    bright_mm: float


class Schedule(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    voices: list[PlayingPoint] = Field(min_length=4, max_length=4)
    entrant_id: str = Field(default="anonymous", max_length=128)
    model_id: str = Field(default="unknown", max_length=128)


@dataclass(frozen=True)
class Span:
    length_mm: float
    width_mm: float
    thickness_mm: float
    stock_litres: float
    # Positions below are fractions of the active length, from the clamp if present.
    saddles: tuple[float, ...]
    hits: tuple[float, float]
    felt: float
    shoe: int


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _boxes(path: Path) -> list[np.ndarray]:
    # Decode a bounded set of binary facets. No mesh repair, normal overrides,
    # vertex rounding, scene transforms or external asset references.
    _require(
        path.suffix.lower() == ".stl" and not path.is_symlink() and path.is_file(),
        "Expected a regular binary STL",
    )
    with path.open("rb") as stream:
        data = stream.read(84 + 16 * 12 * 50 + 1)
    count = int.from_bytes(data[80:84], "little")
    _require(
        108 <= count <= 192 and count % 12 == 0 and len(data) == 84 + 50 * count,
        "Expected 9..16 boxes, 12 triangles per box",
    )
    records = np.frombuffer(data, dtype=[("values", "<f4", 12), ("attr", "<u2")], offset=84)
    values = records["values"]
    _require(np.isfinite(values).all(), "Non-finite STL data")
    xyz = values[:, 3:].reshape(-1, 3).astype(float)
    _require(((xyz >= [0, 0, -21]) & (xyz <= [560, 460, 34])).all(), "Outside kit envelope")
    vertices, indices = np.unique(xyz, axis=0, return_inverse=True)
    mesh = trimesh.Trimesh(vertices, indices.reshape(-1, 3), process=False)
    _require(mesh.is_volume, "Open, inverted or inconsistently wound mesh")
    bodies = split_bodies(mesh)
    _require(len(bodies) * 12 == count, "Unexpected component or facet count")
    boxes = []
    for body in bodies:
        lo, hi = body.bounds
        # All triangles must lie on the six bounding planes. AABB dimensions or
        # signed volume alone could admit cutaways or overlapping surfaces.
        _require(
            len(body.faces) == 12
            and len(body.vertices) == 8
            and body.is_volume
            and ((body.vertices == lo) | (body.vertices == hi)).all()
            and (np.ptp(body.triangles, axis=1) == 0).any(axis=1).all()
            and np.isclose(body.volume, np.prod(hi - lo), rtol=1e-7, atol=0),
            "Each part must be one outward solid rectangular box",
        )
        boxes.append(body.bounds)
    return sorted(boxes, key=lambda b: (b[0, 1], b[0, 0]))


def _gap(a, b):
    """Largest separating gap along either bed axis, negative for overlap."""
    return max(np.max(a[0, :2] - b[1, :2]), np.max(b[0, :2] - a[1, :2]))


def measure(path: Path, schedule: Schedule) -> list[Span]:
    boxes = _boxes(path)
    blanks = [b for b in boxes if b[0, 2] == 0]
    mounts = [b for b in boxes if tuple(b[:, 2]) == (-21, -1)]
    shoes = [b for b in boxes if b[0, 2] > 0]
    _require(
        len(blanks) == 4 and 1 <= len(shoes) <= 4 and 4 + len(mounts) + len(shoes) == len(boxes),
        "Check blank, mount and shoe layers",
    )
    for parts, clearance in ((blanks, 8), (shoes, 3)):
        _require(
            all(_gap(a, b) >= clearance for a, b in combinations(parts, 2)),
            f"Need {clearance} mm part separation",
        )
    spans = []
    strikes = []
    used_mounts = 0
    for i, (blank, row) in enumerate(zip(blanks, schedule.voices), 1):
        axis = int(np.argmax(blank[1, :2] - blank[0, :2]))
        across = 1 - axis
        lo, hi = blank[:, axis]
        width = blank[1, across] - blank[0, across]
        mid = blank[:, across].mean()
        height = blank[1, 2]
        _require(22 <= width <= 48 and 8 <= height <= 21, f"Voice {i} stock section")
        feet = [m for m in mounts if _gap(m, blank) < 0]
        used_mounts += len(feet)
        for foot in feet:
            _require(
                np.array_equal(foot[:, across], blank[:, across])
                and lo <= foot[0, axis] < foot[1, axis] <= hi,
                f"Voice {i} mount footprint",
            )
        start, end = lo, hi
        saddles = ()
        reverse = False
        if len(feet) == 1:
            a, b = feet[0][:, axis]
            _require(20 <= b - a <= 36 and (a == lo or b == hi), f"Voice {i} end clamp")
            reverse = b == hi
            start, end = (lo, a) if reverse else (b, hi)
        else:
            _require(
                len(feet) == 2 and all(6 <= m[1, axis] - m[0, axis] <= 12 for m in feet),
                f"Voice {i} needs a clamp or a pair of saddles",
            )
            saddles = tuple(sorted((m[:, axis].mean() - lo) / (hi - lo) for m in feet))
            _require(saddles[0] <= 1 / 3 and saddles[1] >= 2 / 3, f"Voice {i} saddle spacing")
        length = end - start
        _require(max(120, 12 * height) <= length <= 540, f"Voice {i} active slenderness or length")

        contacts = [j for j, s in enumerate(shoes) if _gap(s, blank) <= 0]
        _require(len(contacts) == 1, f"Voice {i} needs exactly one clear stop")
        shoe = shoes[contacts[0]]
        a, b = shoe[:, axis]
        _require(
            np.allclose(shoe[:, 2], [height + 5, height + 13], atol=0.0001, rtol=0)
            and shoe[0, across] <= mid - 7
            and shoe[1, across] >= mid + 7
            and start <= a < b <= end
            and 10 <= b - a <= 26,
            f"Voice {i} stop travel or footprint",
        )

        def fraction(x):
            return (end - x if reverse else x - start) / length

        points = []
        hits = []
        for offset in (row.mellow_mm, row.bright_mm):
            x = lo + offset
            _require(start + 8 <= x <= end - 8, f"Voice {i} strike outside usable length")
            point = np.array([x, mid] if axis == 0 else [mid, x])
            for s in shoes:
                nearest = np.clip(point, s[0, :2], s[1, :2])
                _require(np.linalg.norm(nearest - point) >= 10, f"Voice {i} strike blocked by shoe")
            points.append(point)
            hits.append(fraction(x))
        strikes.append(points)
        spans.append(
            Span(
                length,
                width,
                height,
                (hi - lo) * width * height / 1e6,
                saddles,
                tuple(hits),
                fraction((a + b) / 2),
                contacts[0],
            )
        )
    _require(
        used_mounts == len(mounts) and len({s.shoe for s in spans}) == len(shoes),
        "Idle hardware outside any blank",
    )
    for chord in zip(*strikes):
        _require(
            all(36 <= np.linalg.norm(a - b) <= 440 for a, b in combinations(chord, 2)),
            "Mallet clearance or chord span",
        )
    return spans
