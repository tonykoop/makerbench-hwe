"""Pins the numbers of the partial literature consistency check (#1188).

``docs/pitch-modal-literature-check.json`` is written by
``scripts/pitch_modal_literature_check.py``. Rerunning the optimiser takes minutes,
so this test instead re-simulates every stored design (and the uncut blanks) with the
production solver and checks the stored frequencies, residuals, feasibility flags and
bounds. A solver change that moves these numbers fails here. This is a report, not a
grading gate.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from makerbench import beam_modal as bm

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import pitch_modal_literature_check as lit  # noqa: E402

DOC = json.loads((REPO / "docs" / "pitch-modal-literature-check.json").read_text())
A = DOC["case_a_beaton_scavone_2022_prototype2"]
B = DOC["case_b_beaton_scavone_2021_rosewood_f3"]
#: Stored frequencies are rounded to 0.001 Hz, and stored profiles to 1e-4 mm; the profile
#: rounding alone moves a mode by up to ~5e-6 relative (about 0.01 cent).
HZ_REL = 1e-5


def _designs():
    for key, d in A["designs"].items():
        for name in ("to_measured_modes", "to_nominal_c4_1_4_10"):
            yield (f"A/{key}/{name}", A["envelope"]["length_mm"], A["envelope"]["width_mm"],
                   A["envelope"]["end_thickness_mm"], d["t_min_mm"], A["material"], d[name])
    for key, d in B["by_shear"].items():
        env = B["envelope"]
        yield (f"B/{key}", env["length_mm"], env["width_mm"], env["max_thickness_mm"],
               env["min_thickness_mm"], dict(lit.ROSEWOOD_2021, shear_pa=d["shear_pa"]), d["design"])


DESIGNS = list(_designs())


def test_report_is_not_a_gate_and_pins_the_solver():
    assert DOC["schema"] == lit.SCHEMA and DOC["gate"] is False
    assert DOC["solver"].startswith(bm.SOLVER_ID)


@pytest.mark.parametrize("label,length,width,blank,t_min,mat,design", DESIGNS,
                         ids=[d[0] for d in DESIGNS])
def test_stored_design_resimulates_to_its_numbers(label, length, width, blank, t_min, mat, design):
    xs, hs = design["x_mm"], design["thickness_mm"]
    assert xs[0] == 0.0 and xs[-1] == pytest.approx(length)
    assert all(b > a for a, b in zip(xs, xs[1:]))
    assert min(hs) >= t_min - 1e-3 and max(hs) <= blank + 1e-9
    assert hs == hs[::-1]  # symmetric
    f = lit.simulate(length, width, xs, hs, mat)
    assert f == pytest.approx(design["simulated_hz"], rel=HZ_REL)
    t = design["targets"]
    res = [bm.cents(f[0], t["f1_hz"]), bm.cents(f[1] / f[0], t["f2_over_f1"]),
           bm.cents(f[2] / f[0], t["f3_over_f1"])]
    assert res == pytest.approx(design["residual_cents"], abs=0.01)
    assert design["feasible"] == (max(abs(r) for r in res) <= DOC["feasible_if_all_residuals_within_cents"])


def test_uncut_blanks():
    env = A["envelope"]
    T = env["end_thickness_mm"]
    f = lit.simulate(env["length_mm"], env["width_mm"], [0.0, env["length_mm"]], [T, T], A["material"])
    assert f == pytest.approx(A["uncut_blank_hz"], rel=HZ_REL)
    env = B["envelope"]
    T = env["max_thickness_mm"]
    for d in B["by_shear"].values():
        mat = dict(lit.ROSEWOOD_2021, shear_pa=d["shear_pa"])
        f = lit.simulate(env["length_mm"], env["width_mm"], [0.0, env["length_mm"]], [T, T], mat)
        assert f == pytest.approx(d["uncut_blank_hz"], rel=HZ_REL)


def test_published_values_and_derived_cents():
    assert A["envelope"]["measured_hz"] == [261.1, 1047.2, 2632.5]
    assert A["envelope"]["modelled_hz"] == [261.7, 1046.8, 2616.3]
    meas, model = A["envelope"]["measured_hz"], A["envelope"]["modelled_hz"]
    assert A["paper_measured_minus_modelled_cents"] == [round(bm.cents(m, p), 2) for m, p in zip(meas, model)]
    for d in A["designs"].values():
        nominal = d["to_nominal_c4_1_4_10"]
        assert nominal["measured_minus_design_cents"] == pytest.approx(
            [bm.cents(m, s) for m, s in zip(meas, nominal["simulated_hz"])], abs=0.01)


# --- canonical-write guard: partial runs never overwrite the published evidence ------

import copy  # noqa: E402
import subprocess  # noqa: E402

CANONICAL_BYTES = (REPO / "docs" / "pitch-modal-literature-check.json").read_bytes()
CCX_KEY = "case_a_ccx_extrusion"
SENTINEL = '{"sentinel": "published evidence"}\n'


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """Point the script's canonical path at a tmp file and stub the slow solves."""
    canonical = tmp_path / "docs" / "pitch-modal-literature-check.json"
    canonical.parent.mkdir()
    canonical.write_text(SENTINEL)
    monkeypatch.setattr(lit, "OUT", canonical)
    monkeypatch.setattr(lit, "case_a", lambda: copy.deepcopy(A))
    monkeypatch.setattr(lit, "case_b", lambda: copy.deepcopy(B))
    monkeypatch.setattr(lit, "ccx_extrusion", lambda a: copy.deepcopy(DOC[CCX_KEY]))
    monkeypatch.setattr(lit.shutil, "which", lambda name: f"/stub/bin/{name}")
    return canonical


def test_explicit_ccx_without_executable_fails_and_leaves_canonical(sandbox, monkeypatch, capsys):
    monkeypatch.setattr(lit.shutil, "which", lambda name: None)
    assert lit.main(["--ccx"]) != 0
    assert "ccx is not on PATH" in capsys.readouterr().err
    assert sandbox.read_text() == SENTINEL
    assert sorted(p.name for p in sandbox.parent.iterdir()) == [sandbox.name]


def test_explicit_ccx_failing_run_fails_and_leaves_canonical(sandbox, monkeypatch, capsys):
    def boom(a):
        raise subprocess.CalledProcessError(1, ["ccx", "bar"])

    monkeypatch.setattr(lit, "ccx_extrusion", boom)
    assert lit.main(["--ccx"]) != 0
    assert "CalculiX extrusion failed" in capsys.readouterr().err
    assert sandbox.read_text() == SENTINEL
    assert sorted(p.name for p in sandbox.parent.iterdir()) == [sandbox.name]


def test_no_flag_run_writes_flagged_partial_not_canonical(sandbox):
    assert lit.main([]) == 0
    assert sandbox.read_text() == SENTINEL
    partial = lit.partial_path(sandbox)
    assert partial.name == "pitch-modal-literature-check.partial.json"
    doc = json.loads(partial.read_text())
    assert doc["partial"] is True and doc["missing_evidence"] == [CCX_KEY]
    assert CCX_KEY not in doc


def test_no_flag_run_refuses_explicit_canonical_out(sandbox):
    assert lit.main(["--out", str(sandbox)]) != 0
    assert sandbox.read_text() == SENTINEL


def test_canonical_write_refuses_incomplete_payload(sandbox):
    incomplete = {k: v for k, v in DOC.items() if k != CCX_KEY}
    with pytest.raises(lit.IncompleteEvidence, match=CCX_KEY):
        lit.write_report(incomplete, sandbox)
    flagged = dict(DOC, partial=True)
    with pytest.raises(lit.IncompleteEvidence, match="partial"):
        lit.write_report(flagged, sandbox)
    drifted = copy.deepcopy(DOC)
    drifted[CCX_KEY]["solid_minus_beam_cents"][0] = 1.23  # docs cite +9.76
    with pytest.raises(lit.IncompleteEvidence, match="docs say"):
        lit.write_report(drifted, sandbox)
    assert sandbox.read_text() == SENTINEL


def test_complete_ccx_run_writes_canonical_byte_identical(sandbox):
    assert lit.main(["--ccx"]) == 0
    assert sandbox.read_bytes() == CANONICAL_BYTES
    assert sorted(p.name for p in sandbox.parent.iterdir()) == [sandbox.name]
