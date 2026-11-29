"""Offline tests for the #1129 acoustic tolerance & uncertainty study."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from makerbench.acoustic_tolerance_study import (
    AUTHORIZED_WORKBOOK_SHA256,
    NAF_WORKBOOK_KEYS,
    SCHEMA,
    build_tolerance_study_report,
    hankinson_modulus_pa,
    levine_schwinger_k1_mm,
    run_naf_workbook_split_study,
    run_tongue_drum_uncertainty_study,
    signed_cents,
    speed_of_sound_mm_s,
    tsh_chimney_basis_mm,
)
from makerbench.canary import CANARY

REPO = Path(__file__).resolve().parents[1]


def test_open_pipe_physics_primitives_and_guards():
    # Speed of sound at 72 F (22.2222 C) ~ 344.52 m/s
    c = speed_of_sound_mm_s(22.2222)
    assert 344000.0 < c < 345000.0
    # Levine-Schwinger K1 = 0.6133 * (D/2)
    assert levine_schwinger_k1_mm(20.0) == pytest.approx(6.133)
    assert tsh_chimney_basis_mm(15.875, 4.7625, 7.9375, 5.715) > 0
    assert signed_cents(440.0, 440.0) == pytest.approx(0.0)
    assert signed_cents(880.0, 440.0) == pytest.approx(1200.0)
    # Hankinson at 0 deg = E_par, at 90 deg = E_perp
    assert hankinson_modulus_pa(10e9, 0.0, e_perp_ratio=0.08) == pytest.approx(10e9)
    assert hankinson_modulus_pa(10e9, 90.0, e_perp_ratio=0.08) == pytest.approx(0.8e9)
    assert hankinson_modulus_pa(10e9, 10.0) < hankinson_modulus_pa(10e9, 5.0) < 10e9

    with pytest.raises(ValueError):
        speed_of_sound_mm_s(-300.0)
    with pytest.raises(ValueError):
        levine_schwinger_k1_mm(0.0)
    with pytest.raises(ValueError):
        hankinson_modulus_pa(10e9, 120.0)


def test_naf_calibration_validation_split_holds_out_b4_and_stays_honest():
    study = run_naf_workbook_split_study(NAF_WORKBOOK_KEYS)
    assert study["workbook_sha256"] == AUTHORIZED_WORKBOOK_SHA256
    assert study["physical_validation_status"] == "physical_measurements_required"
    assert "B4" not in study["calibration"]["keys"]
    assert "B4" in study["validation"]["keys"]
    assert set(study["calibration"]["keys"]).isdisjoint(study["validation"]["keys"])
    assert study["calibration"]["n_keys"] + study["validation"]["n_keys"] == len(NAF_WORKBOOK_KEYS)

    b4_row = next(r for r in study["validation"]["rows"] if r["key"] == "B4")
    assert abs(b4_row["error_cents"]) < 10.0  # held-out B4 predicted within +3.32 cents
    assert study["validation"]["rms_cents"] < 30.0

    # First 3 open holes on B4 match within 15 cents with zero per-hole tuning
    holes = study["b4_six_hole_design_table_comparison"]["holes"]
    assert len(holes) == 6
    assert all(abs(h["error_cents"]) < 15.0 for h in holes[:3])
    assert study["b4_six_hole_design_table_comparison"]["status"] == "workbook_design_table_comparison_only"


def test_tongue_drum_uncertainty_proves_relative_interval_invariance():
    td = run_tongue_drum_uncertainty_study()
    assert td["physical_validation_status"] == "physical_measurements_required"
    assert td["candidate_tolerance_cents"]["absolute_uncalibrated"] is None
    assert td["rss_uncalibrated_absolute_cents"] > 200.0

    by_factor = {row["factor"]: row for row in td["sensitivities"]}
    # Exact analytical scaling: MOE -20% -> 1200 * log2(sqrt(0.8)) = -193.16 cents
    assert by_factor["moe_minus_20pct"]["short_tongue_shift_cents"] == pytest.approx(
        1200.0 * math.log2(math.sqrt(0.8)), abs=0.05
    )
    # Uniform material, species, thickness, and grain-angle shifts cancel out in relative intervals!
    for invariant_factor in (
        "moe_minus_20pct",
        "moe_plus_20pct",
        "density_minus_10pct",
        "density_plus_10pct",
        "species_swap_padauk",
        "species_swap_sapele",
        "thickness_minus_0_25mm",
        "thickness_plus_0_25mm",
        "grain_runout_5deg",
        "grain_runout_10deg",
    ):
        assert abs(by_factor[invariant_factor]["relative_interval_shift_cents"]) < 0.01

    # Clamp compliance DOES affect short vs long tongues asymmetrically
    assert abs(by_factor["clamp_shift_plus_2mm"]["relative_interval_shift_cents"]) > 10.0
    assert abs(by_factor["clamp_shift_plus_5mm"]["relative_interval_shift_cents"]) > 30.0


def test_report_envelope_separation_and_doc_sync():
    report = build_tolerance_study_report()
    assert report["schema"] == SCHEMA
    assert report["canary"] == CANARY
    assert report["included_in_base_checks"] is False
    assert report["included_in_published_rates"] is False
    serialized = json.dumps(report, allow_nan=False)
    # Zero host filesystem paths or private PII strings
    assert "/mnt/c/" not in serialized
    assert "C:\\Users" not in serialized

    doc_path = REPO / "docs" / "acoustics" / "tolerance-study-1129.md"
    doc = doc_path.read_text(encoding="utf-8")
    assert "physical_measurements_required" in doc
    assert f"{report['naf_open_pipe_flute']['fitted_tsh_beta']:.5f}" in doc
    assert f"{report['naf_open_pipe_flute']['validation']['rms_cents']:.2f}" in doc
    assert f"{report['wood_tongue_drum']['rss_uncalibrated_absolute_cents']:.1f}" in doc
