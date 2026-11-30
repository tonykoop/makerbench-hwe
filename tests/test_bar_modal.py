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


def _rippled_bar(length, width, thick, n_intervals, notch_interval=None, keep_mm=0.5):
    """A bar whose underside has a 0.02 mm ripple at ``n_intervals + 1`` evenly
    spaced x-positions, so it has that many vertex intervals. ``notch_interval``
    cuts one of those intervals down from the top to ``keep_mm`` of metal."""
    from shapely.geometry import Polygon

    xs = np.linspace(0.0, length, n_intervals + 1)
    bottom = [(x, 0.02 * (i % 2)) for i, x in enumerate(xs)]
    if notch_interval is None:
        top = [(length, thick), (0.0, thick)]
    else:
        a, b = xs[notch_interval], xs[notch_interval + 1]
        top = [(length, thick), (b, thick), (b, keep_mm), (a, keep_mm), (a, thick), (0.0, thick)]
    m = trimesh.creation.extrude_polygon(Polygon(bottom + top), width)
    # profile drawn in (x, z), extruded along local z -> world y
    m.apply_transform(np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, 1, 0, 0], [0, 0, 0, 1.0]]))
    m.fix_normals()
    return m, xs


def _interval_missed_by_a_uniform_fallback(xs, length):
    """A vertex interval near mid-span that a uniform MAX_BREAKPOINTS grid (the
    pre-#1203-review fallback) plus the taper grid leaves with no section station."""
    n_grid = min(int(length / bar_modal.SAMPLE_MM), bar_modal.MAX_GRID)
    edges = np.unique(np.concatenate([
        [0.0], np.linspace(0.0, length, bar_modal.MAX_BREAKPOINTS + 2)[1:-1],
        np.linspace(0.0, length, n_grid + 2)[1:-1], [length]]))
    mids = (edges[:-1] + edges[1:]) / 2.0
    missed = [i for i in range(len(xs) - 1)
              if not ((mids > xs[i] - 0.01) & (mids < xs[i + 1] + 0.01)).any()]
    assert len(missed) > 100  # the review's 240 mm case left ~335 such intervals
    return min(missed, key=lambda i: abs(xs[i] - length / 2))


def test_over_budget_profile_is_refused_before_any_section(monkeypatch):
    """#1203 review: 240 mm, 1,402 vertex intervals, a notch to 0.5 mm inside an
    interval a uniform fallback grid never samples. Coarse sampling graded this
    bar as solid (ratio ~1); it must be refused, and before any section is cut."""
    _, xs = _rippled_bar(240.0, 25.0, 6.0, 1402)
    notched, _ = _rippled_bar(240.0, 25.0, 6.0, 1402, _interval_missed_by_a_uniform_fallback(xs, 240.0))
    assert len(np.unique(np.round(notched.vertices[:, 0], 3))) - 1 == 1402
    calls = []
    monkeypatch.setattr(bar_modal, "section_properties", lambda *a: calls.append(a) or (0.0, 0.0))
    with pytest.raises(bar_modal.SectionBudgetExceeded) as exc:
        bar_modal.section_pitch_ratio(notched, 25.0, 6.0)
    assert exc.value.breakpoints > bar_modal.MAX_BREAKPOINTS
    assert calls == []

