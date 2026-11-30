"""makerbench.bar_modal: free-free pitch from the measured bar section (#1193)."""

from __future__ import annotations

import math

import numpy as np
import pytest
import trimesh

from makerbench import bar_modal


def _box(sx, sy, sz, at=(0.0, 0.0, 0.0)):
    b = trimesh.creation.box(extents=[sx, sy, sz])
    b.apply_translation([at[0] + sx / 2, at[1] + sy / 2, at[2] + sz / 2])
    return b


def test_free_free_solver_matches_the_analytic_first_mode():
    length, width, thick, n = 200.0, 25.0, 6.0, 200
    f = bar_modal._free_free_hz(np.full(n, length / n), np.full(n, width * thick**3 / 12),
                                np.full(n, width * thick))
    analytic = 4.7300407**2 / (2 * math.pi * length**2) * math.sqrt(thick**2 / 12)
    assert f == pytest.approx(analytic, rel=1e-6)


def test_section_properties_of_a_rectangle():
    area, inertia = bar_modal.section_properties(_box(100, 20, 5), 50.0)
    assert area == pytest.approx(100.0)
    assert inertia == pytest.approx(20 * 5**3 / 12)


def test_section_inertia_is_about_the_sections_own_centroid():
    # A bar lifted off z=0 must give the same I: the axis is the centroid, not z=0.
    _, lifted = bar_modal.section_properties(_box(100, 20, 5, at=(0, 0, 40)), 50.0)
    assert lifted == pytest.approx(20 * 5**3 / 12)


def test_solid_bar_ratio_is_one():
    assert bar_modal.section_pitch_ratio(_box(200, 25, 6), 25, 6) == pytest.approx(1.0, abs=1e-6)


def test_drilled_holes_are_taken_out_of_the_reference():
    bar = _box(200, 25, 6)
    for x in (44.8, 155.2):
        hole = trimesh.creation.cylinder(radius=2.4, height=10, sections=96)
        hole.apply_translation([x, 12.5, 3])
        bar = bar.difference(hole)
    assert bar_modal.section_pitch_ratio(bar, 25, 6, [(44.8, 4.8), (155.2, 4.8)]) == \
        pytest.approx(1.0, abs=5e-4)


def test_mid_span_thinning_lowers_the_ratio():
    bar = _box(200, 25, 6).difference(_box(80, 27, 3, at=(60, -1, -0.01)))
    assert bar_modal.section_pitch_ratio(bar, 25, 6) < 0.75


def test_narrow_slit_is_measured_not_skipped():
    # A 0.3 mm slit leaving 0.5 mm of metal falls between any coarse sampling grid.
    bar = _box(200, 25, 6).difference(_box(0.3, 27, 6, at=(99.85, -1, 0.5)))
    assert bar_modal.section_pitch_ratio(bar, 25, 6) < 0.5


def test_cut_through_bar_has_no_flexural_mode():
    two = trimesh.util.concatenate([_box(99, 25, 6), _box(100, 25, 6, at=(100, 0, 0))])
    assert bar_modal.section_pitch_ratio(two, 25, 6) == 0.0


def test_work_is_bounded_for_a_very_long_bar(monkeypatch):
    """#1203 review: sections and elements stay within fixed budgets however long the bar."""
    calls = []
    real = bar_modal.section_properties
    monkeypatch.setattr(bar_modal, "section_properties",
                        lambda mesh, x: calls.append(x) or real(mesh, x))
    sizes = []
    real_solve = bar_modal._free_free_hz
    monkeypatch.setattr(bar_modal, "_free_free_hz",
                        lambda le, ei, ra: sizes.append(len(le)) or real_solve(le, ei, ra))
    ratio = bar_modal.section_pitch_ratio(_box(20000, 25, 6), 25, 6)  # a 20 m bar
    assert ratio == pytest.approx(1.0, abs=1e-6)
    assert len(calls) <= bar_modal.MAX_SECTIONS
    assert sizes and max(sizes) <= bar_modal.MAX_ELEMENTS
