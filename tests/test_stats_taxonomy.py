"""Tests for bootstrap confidence intervals, seed-count policy, and failure taxonomy (#1186)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from makerbench.stats_taxonomy import (
    FAILURE_TAXONOMY_CATEGORIES,
    MIN_SEEDS_CONFIRMATORY,
    MIN_SEEDS_NON_EXPLORATORY,
    bootstrap_mean_ci,
    build_failure_profile,
    classify_failed_check,
    classify_grade_levels,
    classify_runner_error,
    seed_count_policy_metadata,
    seed_count_tier,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_seed_count_policy_thresholds():
    assert MIN_SEEDS_NON_EXPLORATORY == 5
    assert MIN_SEEDS_CONFIRMATORY == 10
    for n in (0, 1, 3, 4):
        meta = seed_count_policy_metadata(n)
        assert seed_count_tier(n) == "exploratory"
        assert meta["exploratory"] is True
        assert meta["comparison_claim"] == "exploratory_only"
    for n in (5, 7, 9):
        meta = seed_count_policy_metadata(n)
        assert seed_count_tier(n) == "provisional"
        assert meta["exploratory"] is False
        assert meta["comparison_claim"] == "comparable"
    meta10 = seed_count_policy_metadata(10)
    assert meta10["tier"] == "confirmatory"
    assert meta10["exploratory"] is False


def test_bootstrap_mean_ci_edge_cases_and_determinism():
    assert bootstrap_mean_ci([]) is None

    single = bootstrap_mean_ci([0.8])
    assert single is not None
    assert single["status"] == "insufficient_samples"
    assert single["low"] is None and single["high"] is None
    assert single["mean"] == pytest.approx(0.8)

    constant = bootstrap_mean_ci([1.0, 1.0, 1.0])
    assert constant is not None
    assert constant["status"] == "estimated"
    assert constant["low"] == 1.0 and constant["high"] == 1.0

    # Deterministic bit-for-bit reproducibility across repeated calls
    ci_a = bootstrap_mean_ci([0.0, 0.833333, 1.0], bounds=(0.0, 1.0))
    ci_b = bootstrap_mean_ci([0.0, 0.833333, 1.0], bounds=(0.0, 1.0))
    assert ci_a == ci_b
    assert ci_a is not None
    assert 0.0 <= ci_a["low"] <= ci_a["mean"] <= ci_a["high"] <= 1.0

    with pytest.raises(ValueError):
        bootstrap_mean_ci([0.5, 0.6], confidence=1.0)
    with pytest.raises(ValueError):
        bootstrap_mean_ci([0.5, 0.6], n_resamples=0)


@pytest.mark.parametrize(
    ("record", "expected"),
    [
        ({"check": "renders", "detail": "OpenSCAD exited nonzero"}, "non_compiling"),
        ({"check": "renders", "detail": "Recursion detected calling function 'cos'"}, "tool_or_api_misuse"),
        ({"check": "watertight", "measured": 1, "threshold": 0}, "topology"),
        ({"check": "body_count", "measured": 1, "threshold": 3}, "topology"),
        ({"check": "nonzero_volume", "measured": 720.0, "threshold": 1000.0}, "tolerance_miss"),
        ({"check": "nonzero_volume", "measured": 12.0, "threshold": 1000.0}, "unit_or_scale"),
        ({"check": "nonzero_volume", "measured": 0.0, "threshold": 1000.0}, "topology"),
        ({"check": "fits_envelope", "measured": 125.0, "threshold": 100.0}, "spatial_reasoning"),
        ({"check": "fits_envelope", "measured": 1200.0, "threshold": 100.0}, "unit_or_scale"),
        ({"check": "interfaces", "detail": "clearance collision"}, "spatial_reasoning"),
        ({"check": "wall_thickness", "measured": 0.4, "threshold": 1.0}, "manufacturability"),
        ({"check": "pitch_cents", "measured": 62.0, "threshold": 35.0}, "tolerance_miss"),
    ],
)
def test_classify_failed_check(record, expected):
    assert classify_failed_check(record) == expected


@pytest.mark.parametrize(
    ("error", "stage", "expected"),
    [
        ("Codex app-server client init failed", "gen", "infra_error"),
        ("entrant offset operation raised RuntimeError", "openscad_render", "tool_or_api_misuse"),
        ("compile/render timeout", "openscad_render", "non_compiling"),
        ("OpenSCAD exited nonzero", "openscad_render", "non_compiling"),
        ("mesh has non-manifold edges", "grade", "topology"),
        ("assembly keepout interference detected", "grade", "spatial_reasoning"),
        ("unrecognized failure xyz", None, "other"),
    ],
)
def test_classify_runner_error(error, stage, expected):
    assert classify_runner_error(error, stage=stage) == expected


def test_classify_grade_levels_and_build_failure_profile():
    infra_grade = {"score": 0, "notes": "agent_error", "levels": []}
    assert classify_grade_levels(infra_grade) == ["infra_error"]

    dfm_grade = {
        "score": 2,
        "levels": [
            {"level": 1, "passed": True},
            {"level": 2, "passed": True},
            {"level": 3, "passed": False, "detail": "bbox tolerance exceeded", "checks": {"bbox_ok": False}},
            {"level": 4, "passed": False, "detail": "overhang angle exceeded", "checks": {"overhang_ok": False}},
        ],
    }
    cats = classify_grade_levels(dfm_grade)
    assert "spatial_reasoning" in cats or "tolerance_miss" in cats
    assert "manufacturability" in cats

    profile = build_failure_profile(["topology", "topology", "non_compiling"], n_trials=4)
    assert profile["n_trials"] == 4
    assert profile["n_failures"] == 3
    assert profile["counts"] == {"non_compiling": 1, "topology": 2}
    assert profile["rates"] == {"non_compiling": 0.25, "topology": 0.5}
    assert profile["dominant_category"] == "topology"
    assert set(profile["counts"]).issubset(set(FAILURE_TAXONOMY_CATEGORIES))

    clean = build_failure_profile([], n_trials=5)
    assert clean["n_failures"] == 0
    assert clean["counts"] == {}
    assert clean["dominant_category"] is None


def test_regenerated_freecad_showcase_has_ci_seed_policy_and_failure_profiles():
    showcase_dir = REPO_ROOT / "docs" / "showcase" / "freecad-matchup"
    scorelines = sorted(showcase_dir.glob("scoreline-*.json"))
    assert len(scorelines) == 8
    for path in scorelines:
        doc = json.loads(path.read_text(encoding="utf-8"))
        agg = doc["rows"][0]
        assert agg["objective_pass_rate_ci"]["status"] == "estimated"
        assert agg["seed_policy"]["tier"] == "exploratory"
        assert agg["seed_policy"]["min_seeds_non_exploratory"] == 5
        assert "counts" in agg["failure_profile"]
        assert "rates" in agg["failure_profile"]
