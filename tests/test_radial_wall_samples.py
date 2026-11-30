"""geometry.radial_wall_samples / sampling_heights (#1194)."""

from __future__ import annotations

import numpy as np
import pytest
import trimesh

from makerbench import geometry as geo


def _tube(r_out=30.0, r_in=25.0, h=100.0, sections=128):
    outer = trimesh.creation.cylinder(radius=r_out, height=h, sections=sections)
    inner = trimesh.creation.cylinder(radius=r_in, height=h + 2, sections=sections)
    tube = outer.difference(inner)
    tube.apply_translation([0, 0, h / 2])
    return tube


def test_tube_wall_is_measured_everywhere():
    s = geo.radial_wall_samples(_tube(), np.linspace(10, 90, 9), azimuths=16)
    assert s["expected"] == 9 * 16
    assert len(s["walls"]) == s["expected"]
    assert s["missing"] == 0 and s["ambiguous"] == 0
    assert np.allclose(s["walls"], 5.0, atol=0.01)


def test_solid_rod_rays_are_counted_not_dropped():
    rod = trimesh.creation.cylinder(radius=30, height=100, sections=128)
    rod.apply_translation([0, 0, 50])
    s = geo.radial_wall_samples(rod, [50.0], azimuths=8)
    # one crossing per ray: never a valid inner/outer pair
    assert len(s["walls"]) == 0 and s["ambiguous"] == 8


def test_heights_outside_the_body_are_missing():
    s = geo.radial_wall_samples(_tube(), [150.0], azimuths=8)
    assert s["missing"] == 8 and len(s["walls"]) == 0


def test_sampling_heights_catch_a_band_thinner_than_the_grid():
    # a 0.6 mm tall band of 0.1 mm wall between z=40 and 40.6
    tube = _tube()
    band = trimesh.creation.annulus(r_min=25.0, r_max=29.9, height=0.6, sections=128)
    band.apply_translation([0, 0, 40.3])
    thin = tube.difference(band)
    heights = geo.sampling_heights(thin, 1.0, 99.0, grid_mm=5.0)
    s = geo.radial_wall_samples(thin, heights, azimuths=16)
    assert s["walls"].min() == pytest.approx(0.1, abs=0.02)


def test_sampling_heights_empty_range():
    assert len(geo.sampling_heights(_tube(), 50.0, 40.0)) == 0


def _wedge(a0_deg, a1_deg, z0, z1, r=200.0):
    """A prism over the angular sector [a0, a1] from the axis outward."""
    a = np.radians(np.linspace(a0_deg, a1_deg, 8))
    pts = [(0.0, 0.0)] + [(r * np.cos(t), r * np.sin(t)) for t in a]
    from shapely.geometry import Polygon

    prism = trimesh.creation.extrude_polygon(Polygon(pts), height=z1 - z0)
    prism.apply_translation([0, 0, z0])
    return prism


def test_full_coverage_tube_passes_all_three_floors():
    s = geo.radial_wall_samples(_tube(), np.linspace(10, 90, 9), azimuths=32)
    cov = geo.wall_coverage(s)
    assert cov["ok"] and cov["azimuths_covered"] == 32 and cov["heights_covered"] == 9


def test_one_sided_gap_at_every_height_fails_azimuth_coverage():
    """#1204 review: 3 of 32 rays pass through a full-height slot on one side.
    Every height still has 29/32 valid (>= 75%) and the total is 90.6% (>= 90%),
    so only the per-azimuth floor catches the unmeasured sector."""
    slotted = _tube().difference(_wedge(0.0, 33.75, -1.0, 101.0))
    s = geo.radial_wall_samples(slotted, np.linspace(10, 90, 9), azimuths=32)
    assert all(c == 29 for c in s["valid_per_height"])
    cov = geo.wall_coverage(s)
    assert cov["total"] >= geo.WALL_MIN_TOTAL_COVERAGE
    assert cov["heights_covered"] == cov["heights"]
    assert cov["azimuths_covered"] == 29
    assert cov["ok"] is False
