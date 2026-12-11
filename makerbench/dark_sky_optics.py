"""Measured stock lamp geometry and direct photometry in SI units."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

import numpy as np

from .dark_sky_referee import ROUTES, Scene, Schedule, SkySpec


@dataclass(frozen=True)
class Lamp:
    pivot_mm: np.ndarray
    axis: np.ndarray
    exponent: int
    usd: float


def _box(vertices, triangles, stock):
    """Fit an orthogonal stock frame, then certify all 8 corners and 6 outward faces."""
    if vertices.shape != (8, 3) or triangles.shape != (12, 3):
        raise ValueError("Each head needs 8 corners and 12 triangles")
    center = vertices.mean(axis=0)
    edges = vertices - vertices[0]
    lengths = np.linalg.norm(edges, axis=1)

    def edge(length):
        hits = edges[abs(lengths - length) < 0.03]
        if len(hits) != 1:
            raise ValueError("Expected 20 x 40 x stock length in mm")
        return hits[0]

    matches = [item for item in stock if np.any(abs(lengths - item.length_mm) < 0.03)]
    if len(matches) != 1:
        raise ValueError("Unknown or ambiguous stock length")
    item = matches[0]
    a, b = edge(20), edge(40)
    axis = a / np.linalg.norm(a)
    third = np.cross(axis, b)
    if np.linalg.norm(third) < 39.9:
        raise ValueError("Skewed stock")
    third /= np.linalg.norm(third)
    frame = np.stack([axis, np.cross(third, axis), third])
    local = (vertices - center) @ frame.T
    half = np.array([10, 20, item.length_mm / 2])
    if np.max(abs(abs(local) - half)) > 0.03 or len(np.unique(np.sign(local), axis=0)) != 8:
        raise ValueError("Corners must match a rectangular stock head within 0.03 mm")

    # Require one oppositely oriented pair per mesh edge and two triangles per
    # stock face. In particular a closed but dented or inverted shell is invalid.
    sides = np.sign(local[triangles])
    constant = np.all(sides == sides[:, :1], axis=1)
    if not np.all(constant.sum(axis=1) == 1):
        raise ValueError("Triangle crosses a stock face")
    normals = constant * sides[:, 0]
    _, counts = np.unique(normals, axis=0, return_counts=True)
    u, v, w = sides.transpose(1, 0, 2)
    if (
        len(counts) != 6
        or np.any(counts != 2)
        or np.any((np.cross(v - u, w - u) * normals).sum(axis=1) <= 0)
    ):
        raise ValueError("Expected six complete outward faces")
    if axis[2] > 0:
        axis = -axis
    if -axis[2] < np.cos(np.deg2rad(35)):
        raise ValueError("Head tilt exceeds 35 degrees")
    if abs(center[0]) > 6100.01 or abs(abs(center[1]) - 800) > 0.01 or abs(center[2]) > 0.01:
        raise ValueError("Pivot must be on a rail within 0.01 mm")
    return Lamp(center, axis, item.exponent, item.usd)


def measure(path: Path, spec: SkySpec) -> list[Lamp]:
    """Read bounded binary STL without mesh repair, welding tolerances or discarded faces."""
    if (
        path.suffix.lower() != ".stl"
        or not path.is_file()
        or not 684 <= path.stat().st_size <= 9684
    ):
        raise ValueError("Supply binary candidate.stl with 1 to 16 stock heads")
    data = path.read_bytes()
    count = int.from_bytes(data[80:84], "little")
    if count % 12 or 84 + 50 * count != len(data):
        raise ValueError("Invalid STL facet count or trailing data")
    facets = np.frombuffer(data, dtype=[("xyz", "<f4", (4, 3)), ("attribute", "<u2")], offset=84)
    xyz = facets["xyz"]
    if not np.isfinite(xyz).all() or np.any(abs(xyz[:, 1:]) > 6200):
        raise ValueError("Nonfinite or out-of-range STL")
    pts, indices = np.unique(xyz[:, 1:].reshape(-1, 3), axis=0, return_inverse=True)
    faces = indices.reshape(-1, 3)
    edges = set()
    adjacent = [set() for _ in pts]
    for face in faces:
        for i, j in zip(face, np.roll(face, 1)):
            if i == j or (i, j) in edges:
                raise ValueError("Duplicate or degenerate edge")
            edges.add((i, j))
            adjacent[i].add(j)
    if any((j, i) not in edges for i, j in edges):
        raise ValueError("Open or inconsistently oriented STL")
    unused = set(range(len(pts)))
    lamps = []
    while unused:
        component = {unused.pop()}
        todo = list(component)
        while todo:
            new = adjacent[todo.pop()] & unused
            unused -= new
            component.update(new)
            todo.extend(new)
        group = faces[np.isin(faces[:, 0], list(component))]
        ids, local = np.unique(group, return_inverse=True)
        lamps.append(
            _box(pts[ids].astype(float), local.reshape(-1, 3), spec.materials["sealed_aluminium"])
        )
    lamps.sort(key=lambda lamp: lamp.pivot_mm[0])
    if any(b.pivot_mm[0] - a.pivot_mm[0] < 140 - 0.001 for a, b in pairwise(lamps)):
        raise ValueError("Each head requires a distinct 140 mm service bay along x")
    return lamps


def _irradiance(lamp: Lamp, height, x, y, z, *, window=False, radius=0.0):
    """Lux at floor or window. Positive radius bounds the whole window tile."""
    sx, sy, sz = lamp.pivot_mm / 1000
    dx, dy, dz = x - sx, y - sy, z - height - sz
    r = np.sqrt(dx * dx + dy * dy + dz * dz)
    a, b, c = lamp.axis
    mu = np.clip((a * dx + b * dy + c * dz) / r, -1, 1)
    if radius:
        # A ball around the tile subtends at most this half-angle.
        mu = np.cos(np.maximum(0, np.arccos(mu) - np.arcsin(radius / r)))
        r = r - radius
    mu = np.maximum(0, mu)
    n = lamp.exponent
    cd = 75 * (0.96 * (n + 1) * mu**n + 0.08 * mu) / (2 * np.pi)
    return cd * (abs(dy) if window else -dz) / r**3


def upward_fraction(lamp: Lamp) -> float:
    """Integrate the tilted cosine lobes above horizontal and audit both hemispheres."""
    from scipy.special import betainc

    c = -lamp.axis[2]
    s = np.sqrt(max(0.0, 1 - c * c))
    n = lamp.exponent
    # The marginal angle in the tilt plane has density proportional to cos^n.
    upward = 0.48 * betainc((n + 1) / 2, 0.5, s * s) + 0.02 * (1 - c)
    # Independent integration in lamp coordinates. For mu > sin(tilt), no
    # azimuth points up. Substitute mu=s*sin(t) to smooth the boundary.
    nodes, weights = np.polynomial.legendre.leggauss(40)

    def density(mu):
        return 0.96 * (n + 1) * mu**n + 0.08 * mu

    total = weights @ density((nodes + 1) / 2) / 2
    t = (nodes + 1) * np.pi / 4
    portion = np.arccos(c * np.sin(t) / np.sqrt(1 - (s * np.sin(t)) ** 2)) / np.pi
    check = weights @ (density(s * np.sin(t)) * portion * s * np.cos(t)) * np.pi / 4
    if not (abs(total - 1) < 1e-10 and abs(check - upward) < 1e-10):
        raise ArithmeticError("Emission integral mismatch")
    return float(upward)


def _paths(scene: Scene, lamps, drive, order):
    # 10 cm longitudinal cells, each split into 16 equal shares of local width.
    # Quadrature includes the Jacobian of the tapered walkway.
    nodes, weights = np.polynomial.legendre.leggauss(order)
    x = -6 + (np.arange(120)[:, None, None, None] + (nodes[None, None, :, None] + 1) / 2) * 0.1
    f = (np.arange(16)[None, :, None, None] + (nodes + 1) / 2) / 16 - 0.5
    width = np.interp(x, scene.x_m, scene.width_m)
    da = width * weights[:, None] * weights[None, :] * 0.1 / 64
    area = da.sum(axis=(2, 3)) * np.ones((1, 16))
    xc = x.mean(axis=(2, 3))
    wc = np.interp(xc, scene.x_m, scene.width_m)
    for i, name in enumerate(ROUTES):
        row = getattr(scene, name)
        y = np.interp(x, scene.x_m, row) + width * f
        yc = np.interp(xc, scene.x_m, row) + wc * ((np.arange(16) + 0.5) / 16 - 0.5)
        responses = np.stack(
            [(_irradiance(lamp, scene.height_m, x, y, 0.0) * da).sum(axis=(2, 3)) for lamp in lamps]
        )
        # All drive states on this same path, including its closed portions.
        flux = (drive @ responses.reshape(len(lamps), -1)).reshape(3, 120, 16)
        field = flux[i] / area
        worst = np.unravel_index(field.argmin(), field.shape)
        closed = {}
        for j, other in enumerate(ROUTES):
            if j != i:
                mask = abs(yc - np.interp(xc, scene.x_m, getattr(scene, other))) >= wc / 2 + 0.4
                if not mask.any():
                    raise ArithmeticError("No closed cells")
                closed[other] = float(flux[j][mask].sum() / area[mask].sum())
        yield field, area, closed, [float(xc[worst[0], 0]), float(yc[worst])]


def _windows(scene, lamps, drive, refine):
    nx, nz = 60 * refine, 32 * refine
    dx, dz = 2.4 / nx, 1.3 / nz
    x0, side, u, v = np.meshgrid(
        [-4.5, -1.5, 1.5, 4.5], [-1, 1], np.arange(nx), np.arange(nz), indexing="ij"
    )
    x = (x0 - 1.2 + (u + 0.5) * dx).ravel()
    y = side.ravel() * scene.facade_offset_m
    z = (0.75 + (v + 0.5) * dz).ravel()

    def field(radius):
        return drive @ np.stack(
            [
                _irradiance(lamp, scene.height_m, x, y, z, window=True, radius=radius)
                for lamp in lamps
            ]
        )

    sampled = field(0.0)
    bound = field(np.hypot(dx, dz) / 2)
    return sampled.sum(axis=1) * dx * dz, sampled.max(axis=1), bound.max(axis=1)


def simulate(spec: SkySpec, lamps: list[Lamp], schedule: Schedule, *, order=3, refine=1):
    drive = np.array([getattr(schedule, key) for key in ROUTES])
    with np.errstate(divide="raise", invalid="raise", over="raise"):
        sky = 75 * drive @ np.array([upward_fraction(lamp) for lamp in lamps])
        windows, peak, bound = _windows(spec.scene, lamps, drive, refine)
        rows = {}
        for i, (field, area, closed, xy) in enumerate(_paths(spec.scene, lamps, drive, order)):
            flux = float((field * area).sum())
            emitted = float(75 * drive[i].sum())
            rows[ROUTES[i]] = dict(
                emitted_lm=emitted,
                power_w=emitted / 100,
                path_lm=flux,
                capture_fraction=flux / emitted if emitted else 0.0,
                mean_lx=flux / float(area.sum()),
                minimum_lx=float(field.min()),
                darkest_xy_m=xy,
                coverage_fraction=float(area[field >= spec.limits.coverage_lx].sum() / area.sum()),
                closed_lx=closed,
                windows_lm=float(windows[i]),
                peak_sample_lx=float(peak[i]),
                peak_bound_lx=float(bound[i]),
                upward_lm=float(sky[i]),
            )
        return rows
