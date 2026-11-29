"""#1042: Blender freeform matchup eligibility, confinement, determinism, and claims checks."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from makerbench import blender_matchup as bm
from makerbench import blender_runner as br
from makerbench import blender_track as bt
from makerbench import entrant_sandbox as sb
from makerbench.schema import TaskSpec

REPO = Path(__file__).resolve().parents[1]

BLENDER = br.resolve_blender()
_pinned = False
if BLENDER is not None and BLENDER.is_file():
    _pinned = (
        br.parse_version(
            subprocess.run([str(BLENDER), "-b", "--version"], capture_output=True, text=True).stdout
        )
        == br.PINNED_VERSION
    )
_CONFINED_OK = _pinned and sb.sandbox_available()
needs_confined = pytest.mark.skipif(
    not _CONFINED_OK,
    reason="pinned Blender 4.2.23 and unprivileged bwrap required",
)


def test_only_glass_ceramic_lofted_vessel_is_eligible_by_declaration() -> None:
    eligible = bt.eligible_tasks()
    assert [name for name, _elig in eligible] == ["glass_ceramic_lofted_vessel"]
    assert eligible[0][1].family is bt.FREEFORM_FAMILIES["vessel"]
    assert bt.declared_freeform_class("glass_ceramic_lofted_vessel") == "vessel"
    # instrument_frame_drum_hoop stays excluded from this first comparison (stave miters / head fit)
    assert not bt.evaluate_declared("instrument_frame_drum_hoop").eligible
    assert not bt.evaluate_declared("press_fit_interference").eligible
    # evaluate() without explicit class stays default-deny
    assert not bt.evaluate("glass_ceramic_lofted_vessel").eligible


def test_registry_declares_vessel_freeform_class() -> None:
    reg = json.loads((REPO / "tasks" / "registry.json").read_text(encoding="utf-8"))
    entry = next(t for t in reg["task_families"] if t["id"] == "glass_ceramic_lofted_vessel")
    assert entry["freeform_class"] == "vessel"
    assert entry["tracks"] == ["blind", "perception"]


def test_blender_brief_preserves_seed_parameters_and_unit_contract() -> None:
    vessel = bm._load_vessel_module()
    spec = vessel.make_spec(0)
    brief = bm.vessel_blender_brief(spec)
    assert f"{spec.params['height_mm']:.0f} mm" in brief
    assert f"{spec.params['base_radius_mm']:.0f} mm" in brief
    assert f"{spec.params['bulge_radius_mm']:.0f} mm" in brief
    assert f"{spec.params['rim_radius_mm']:.0f} mm" in brief
    assert "1 Blender unit = 1 metre" in brief
    assert "MAKERBENCH-KILN:" in brief


def test_run_blender_cell_refuses_ineligible_task(tmp_path: Path) -> None:
    bad_spec = TaskSpec(
        task_id="instrument_frame_drum_hoop",
        seed=0,
        params={},
        brief="",
        allowed_tools=[],
    )
    with pytest.raises(ValueError, match="not eligible"):
        bm.run_blender_cell(bad_spec, "import bpy\n", tmp_path, entrant_label="test")


def test_scoreline_enforces_separate_blender_track() -> None:
    with pytest.raises(ValueError, match="blender-freeform"):
        bm.summarize_backend_scoreline([], backend="blender", track="blind", entrant="test")
    ok = bm.summarize_backend_scoreline([], backend="blender", track=bt.TRACK_ID, entrant="test")
    assert ok["track"] == bt.TRACK_ID and ok["backend"] == "blender"


@needs_confined
def test_confined_blender_reference_vessel_scores_4_and_is_deterministic(tmp_path: Path) -> None:
    vessel = bm._load_vessel_module()
    spec = vessel.make_spec(0)
    src = bm.realize_blender_reference_vessel(spec)

    r1 = bm.run_blender_cell(
        spec, src, tmp_path / "run1", entrant_label="public-reference-v1", sandbox=True
    )
    r2 = bm.run_blender_cell(
        spec, src, tmp_path / "run2", entrant_label="public-reference-v1", sandbox=True
    )
    assert r1["status"] == "scored"
    assert r1["backend"] == "blender"
    assert r1["track"] == bt.TRACK_ID
    assert r1["sandbox"] is True
    assert r1["provenance"]["is_pinned"] is True
    assert r1["task_score"] == 4
    assert r1["vessel_rubric_rate"] == 1.0
    assert r1["vessel_checks"]["wall_thickness_within_vessel_band"] is True
    assert r1["failed_vessel_checks"] == []
    assert r1["stl_sha256"] == r2["stl_sha256"]


def test_wall_thickness_measurement_distinguishes_nominal_and_overthick_shell() -> None:
    import trimesh

    outer = trimesh.creation.cylinder(radius=50.0, height=120.0, sections=64)
    inner_ok = trimesh.creation.cylinder(radius=44.0, height=120.0, sections=64)
    inner_thick = trimesh.creation.cylinder(radius=40.0, height=120.0, sections=64)
    # Build two-wall annular shell geometry (surface union sufficient for radial slice test)
    shell_ok = trimesh.util.concatenate([outer, inner_ok])
    shell_thick = trimesh.util.concatenate([outer, inner_thick])

    stats_ok = bm.measure_vessel_wall_thickness_mm(shell_ok, nominal_wall_mm=6.0)
    assert stats_ok["n_samples"] >= 60
    assert stats_ok["median_wall_mm"] == pytest.approx(6.0, abs=0.15)
    assert stats_ok["p90_abs_err_mm"] <= 1.0

    stats_thick = bm.measure_vessel_wall_thickness_mm(shell_thick, nominal_wall_mm=6.0)
    assert stats_thick["n_samples"] >= 60
    assert stats_thick["median_wall_mm"] == pytest.approx(10.0, abs=0.15)
    assert stats_thick["p90_abs_err_mm"] > 1.0


def test_committed_summary_artifacts_validate_and_avoid_arena_scoreline_glob() -> None:
    matchup_dir = REPO / "docs" / "showcase" / "blender-matchup"
    assert list(matchup_dir.glob("*scoreline*.json")) == []
    expected = (
        "summary-vessel-openscad-codex.json",
        "summary-vessel-blender-codex.json",
        "summary-vessel-openscad-reference.json",
        "summary-vessel-blender-reference.json",
    )
    for name in expected:
        data = json.loads((matchup_dir / name).read_text(encoding="utf-8"))
        assert data["schema"] == bm.SUMMARY_SCHEMA
        bt.assert_not_blind_row(data)
        assert data["n_cells"] == 3
        for cell in data["cells"]:
            assert "wall_thickness_within_vessel_band" in cell["vessel_checks"]
            assert len(cell["vessel_checks"]) == 7
            assert cell["wall_thickness_stats"]["n_samples"] >= 16


def test_blender_matchup_showcase_report_passes_strict_claims_checker() -> None:
    report = REPO / "docs" / "showcase" / "blender-matchup" / "README.md"
    assert report.is_file(), "showcase report missing"
    proc = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "check_showcase_claims.py"), "--strict", str(report)],
        capture_output=True,
        text=True,
        cwd=str(REPO),
        env={**os.environ, "PYTHONUTF8": "1"},
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
