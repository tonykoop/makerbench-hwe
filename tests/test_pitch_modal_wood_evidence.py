"""scripts/pitch_modal_wood_evidence.py: the recessed designs behind the G sensitivity rows (#1208)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "pitch_modal_wood_evidence.py"


@pytest.fixture(scope="module")
def evidence():
    spec = importlib.util.spec_from_file_location("pitch_modal_wood_evidence", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_second_recess_keeps_the_first(evidence):
    """#1209 review: on a 12 mm uniform profile with a 3 mm floor, both recess centers must sit
    at the floor (the old helper re-read the original profile and restored the first one)."""
    p = {"length_mm": 400.0, "min_thickness_mm": 3.0}
    x = np.linspace(0.0, 400.0, 41)
    h = np.full_like(x, 12.0)
    X, H = evidence._recesses(p, x, h)
    assert np.all(np.diff(X) >= 2.0 - 1e-9)
    for c in (80.0, 320.0):
        assert np.interp(c, X, H) == pytest.approx(3.0)
        # recess floor spans c +/- 1 mm; the walls rise back to the 12 mm blank by c +/- 3 mm
        assert [np.interp(c + d, X, H) for d in (-3.0, -1.0, 1.0, 3.0)] == pytest.approx(
            [12.0, 3.0, 3.0, 12.0])
    # everything outside the two recess windows is untouched
    outside = [(xv, hv) for xv, hv in zip(X, H) if abs(xv - 80.0) > 3.0 and abs(xv - 320.0) > 3.0]
    assert outside and all(hv == pytest.approx(12.0) for _, hv in outside)
    assert sum(1 for hv in H if hv == pytest.approx(3.0)) == 4
