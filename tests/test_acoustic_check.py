"""Offline tests for separate acoustic grader check and Morning Review card (#1113 / #1128)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from makerbench.acoustic_beam import WOODS, StubWolframAdapter, fundamental_hz
from makerbench.acoustic_check import (
    FAMILY_TOLERANCES_CENTS,
    SCHEMA,
    attach_separate_acoustic_check,
    cents_error,
    evaluate_acoustic_check,
    main as acoustic_check_main,
    run_optional_acoustic_check,
    skipped_acoustic_check,
)
from makerbench.arena_checks import retained_checks, trial_objective_rate
from makerbench.canary import CANARY


def _synthetic_extraction(lengths_mm=(120.0, 150.0), width_mm=20.0, thickness_mm=12.0) -> dict:
    tongues = []
    for idx, length in enumerate(lengths_mm, start=1):
        edges = np.linspace(0.0, length, 41).tolist()
        tongues.append(
            {
                "tongue_id": f"T{idx:02d}",
                "side": "left" if idx % 2 else "right",
                "root_center_y_mm": float(idx * 30),
                "free_length_mm": float(length),
                "neck_width_mm": float(width_mm),
                "head_width_mm": float(width_mm),
                "thickness_mm": float(thickness_mm),
                "edges_mm": edges,
                "widths_mm": [float(width_mm)] * 40,
                "max_section_intervals": 1,
                "profile_method": "synthetic uniform beam test fixture",
            }
        )
    return {
        "units": "mm",
        "thickness_mm": float(thickness_mm),
        "root_band_mm": 80.0,
        "clamp_planes_x_mm": [80.0, 380.0],
        "elements_per_tongue": 40,
        "tongues": tongues,
        "provenance": {
            "input_sha256": "a" * 64,
            "brep_sha256": "b" * 64,
            "freecad_version": "1.1.4",
            "shape_basis": "saved BREP, no document recompute",
        },
    }


def _predicted_hz_map(extraction: dict, species: str = "white_oak") -> dict[str, float]:
    wood = WOODS[species]
    return {
        t["tongue_id"]: fundamental_hz(t["edges_mm"], t["widths_mm"], t["thickness_mm"], wood)
        for t in extraction["tongues"]
    }


def test_cents_error_math_and_guards():
    assert cents_error(440.0, 440.0) == pytest.approx(0.0)
    assert cents_error(880.0, 440.0) == pytest.approx(1200.0)
    assert cents_error(440.0 * 2 ** (-25 / 1200), 440.0) == pytest.approx(-25.0)
    for bad in (0.0, -10.0, float("nan"), float("inf"), True, "440", 10**400):
        with pytest.raises(ValueError):
            cents_error(bad, 440.0)
        with pytest.raises(ValueError):
            cents_error(440.0, bad)


def test_evaluate_pass_out_of_tolerance_and_missing_targets(tmp_path: Path):
    ext = _synthetic_extraction()
    pred = _predicted_hz_map(ext, "white_oak")

    # 1. Within tolerance (targets close to predicted pitch)
    targets_ok = {
        "T01": pred["T01"] * 2 ** (-12 / 1200),  # +12 cents sharp
        "T02": pred["T02"] * 2 ** (18 / 1200),   # -18 cents flat
    }
    res_ok = evaluate_acoustic_check(ext, targets=targets_ok, cache=tmp_path)
    assert res_ok["schema"] == SCHEMA
    assert res_ok["canary"] == CANARY
    assert res_ok["status"] == "pass"
    assert res_ok["included_in_base_checks"] is False
    assert res_ok["included_in_published_rates"] is False
    assert res_ok["tolerance_cents"] == FAMILY_TOLERANCES_CENTS["wood_tongue_drum"]
    assert res_ok["targeted_count"] == 2
    assert res_ok["within_tolerance_count"] == 2
    assert res_ok["out_of_tolerance_count"] == 0
    assert res_ok["max_abs_cents_error"] == pytest.approx(18.0, abs=0.2)
    assert res_ok["tongues"][0]["cents_from_target"] == pytest.approx(12.0, abs=0.2)
    assert res_ok["tongues"][1]["cents_from_target"] == pytest.approx(-18.0, abs=0.2)
    assert res_ok["wolfram_cross_check"]["status"] == "skipped"
    assert res_ok["wolfram_cross_check"]["is_stub"] is True
    assert res_ok["wolfram_cross_check"]["cache_hit"] is False
    json.dumps(res_ok, allow_nan=False)

    # Second run hits disk cache for identical stub parameters.
    res_cached = evaluate_acoustic_check(ext, targets=targets_ok, cache=tmp_path)
    assert res_cached["wolfram_cross_check"]["cache_hit"] is True

    # 2. Out of tolerance on T02 (+95 cents > 50 cents)
    targets_bad = {
        "T01": pred["T01"],
        "T02": pred["T02"] * 2 ** (-95 / 1200),
    }
    res_bad = evaluate_acoustic_check(ext, targets=targets_bad)
    assert res_bad["status"] == "out_of_tolerance"
    assert res_bad["within_tolerance_count"] == 1
    assert res_bad["out_of_tolerance_count"] == 1
    assert res_bad["tongues"][0]["status"] == "pass"
    assert res_bad["tongues"][1]["status"] == "out_of_tolerance"
    assert res_bad["tongues"][1]["cents_from_target"] == pytest.approx(95.0, abs=0.2)
    assert res_bad["included_in_base_checks"] is False
    assert res_bad["included_in_published_rates"] is False

    # 3. Missing targets remain unavailable and are never invented
    res_no_targets = evaluate_acoustic_check(ext, targets=None)
    assert res_no_targets["status"] == "targets_unavailable"
    assert res_no_targets["targeted_count"] == 0
    assert res_no_targets["max_abs_cents_error"] is None
    assert all(t["target_hz"] is None and t["cents_from_target"] is None for t in res_no_targets["tongues"])
    assert all(t["status"] == "no_target" for t in res_no_targets["tongues"])

    # 4. Partial targets only score targeted tongues
    res_partial = evaluate_acoustic_check(ext, targets={"T01": pred["T01"]})
    assert res_partial["status"] == "pass"
    assert res_partial["targeted_count"] == 1
    assert res_partial["tongues"][0]["status"] == "pass"
    assert res_partial["tongues"][1]["status"] == "no_target"
    assert res_partial["tongues"][1]["target_hz"] is None


def test_cross_check_transport_error_degrades_to_skipped():
    ext = _synthetic_extraction()

    class BrokenAdapter(StubWolframAdapter):
        model_id = "broken-adapter-v1"

        def predict(self, parameters):
            raise RuntimeError("transport unavailable")

    res = evaluate_acoustic_check(ext, adapter=BrokenAdapter())
    assert res["status"] == "targets_unavailable"
    assert res["wolfram_cross_check"]["status"] == "skipped"
    assert "transport unavailable" in (res["wolfram_cross_check"]["reason"] or "")


def test_run_optional_acoustic_check_unavailable_paths_are_skipped(tmp_path: Path):
    # Missing path argument
    r1 = run_optional_acoustic_check(None)
    assert r1["status"] == "skipped"
    assert r1["included_in_base_checks"] is False

    # Missing file on disk — never echoes host path in reason
    missing = tmp_path / "secret-host-dir" / "panel.FCStd"
    r2 = run_optional_acoustic_check(missing)
    assert r2["status"] == "skipped"
    assert str(tmp_path) not in r2["reason"]
    assert str(tmp_path) not in r2["summary"]

    # Extractor raises OSError with filename — never leaks host path
    def boom_os(*_args, **_kwargs):
        raise OSError(2, "No such file or directory", str(missing))

    r3 = run_optional_acoustic_check(missing, extractor=boom_os)
    assert r3["status"] == "skipped"
    assert str(tmp_path) not in r3["reason"]

    # Extractor raises ValueError (e.g. non-12mm plate)
    def boom_val(*_args, **_kwargs):
        raise ValueError("Require measured 12 mm plate thickness")

    r4 = run_optional_acoustic_check(missing, extractor=boom_val)
    assert r4["status"] == "skipped"
    assert "12 mm" in r4["reason"]

    # Invalid caller tolerance still returns skipped without raising
    r5 = run_optional_acoustic_check(None, tolerance_cents=-5.0)
    assert r5["status"] == "skipped"
    assert r5["tolerance_cents"] == FAMILY_TOLERANCES_CENTS["wood_tongue_drum"]


def test_attach_separate_acoustic_check_never_touches_base_objective():
    base_objective = {
        "sub_scores": {
            "renders": 1.0,
            "watertight": 1.0,
            "nonzero_volume": 1.0,
            "fits_envelope": 1.0,
            "body_count": 1.0,
        },
        "objective_pass_rate": 1.0,
        "failed_checks": [],
    }
    base_trial = {"trial_id": "drum__seed0__rep0__m1", "status": "scored", "result": {"objective": base_objective}}

    ext = _synthetic_extraction()
    pred = _predicted_hz_map(ext)
    out_of_tol = evaluate_acoustic_check(ext, targets={"T01": pred["T01"] * 1.5})
    assert out_of_tol["status"] == "out_of_tolerance"

    attached_result = attach_separate_acoustic_check(base_trial["result"], out_of_tol)
    attached_trial = {**base_trial, "result": attached_result}

    assert retained_checks(attached_trial["result"]["objective"]) == retained_checks(base_objective)
    assert trial_objective_rate(attached_trial) == 1.0
    assert attached_trial["result"]["acoustic_check"]["status"] == "out_of_tolerance"

    # Refuses any check that claims to enter base checks or published rates
    bad_claim = {**out_of_tol, "included_in_base_checks": True}
    with pytest.raises(ValueError):
        attach_separate_acoustic_check(base_trial["result"], bad_claim)


def test_cli_skips_missing_input_cleanly(tmp_path: Path):
    out = tmp_path / "acoustic_check.json"
    rc = acoustic_check_main([str(tmp_path / "missing.FCStd"), "--root-band-mm", "80", "--out", str(out)])
    assert rc == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["status"] == "skipped"
    assert data["included_in_base_checks"] is False
    assert str(tmp_path) not in data["reason"]


def test_morning_review_card_displays_acoustic_without_changing_base_scores(tmp_path: Path):
    pytest.importorskip("fastapi")
    pytest.importorskip("trimesh")
    from fastapi.testclient import TestClient

    from control_room_fixture import DRUM_RUN, SAMBUCA_RUN, build_control_room_repo
    from makerbench.arena_studio import control_room as cr
    from makerbench.arena_studio import create_studio_app

    repo = build_control_room_repo(tmp_path)
    (repo / "runs" / "nightly-cad-queue.json").write_text(
        json.dumps({"schema": "makerbench-nightly-cad-queue-v1", "jobs": []}), encoding="utf-8"
    )

    # Non-acoustic night remains completely untouched (acoustic is None on every design).
    sambuca_view = cr.review_view(repo / "runs" / "nightly" / SAMBUCA_RUN, repo)
    assert all(d["acoustic"] is None for d in sambuca_view["designs"])

    # Baseline drum night order, checks, and rates before attaching separate acoustic reports.
    drum_dir = repo / "runs" / "nightly" / DRUM_RUN
    baseline = cr.review_view(drum_dir, repo)
    baseline_order = baseline["grader_order"]
    baseline_by_id = {d["trial_id"]: d for d in baseline["designs"]}
    assert len(baseline["designs"]) >= 2

    log_path = drum_dir / "run_log.json"
    log = json.loads(log_path.read_text(encoding="utf-8"))
    ext = _synthetic_extraction()
    pred = _predicted_hz_map(ext)

    # First trial: inline out-of-tolerance acoustic check (must NOT fail base checks or change order!)
    first_trial = log["trials"][0]
    first_tid = first_trial["trial_id"]
    out_of_tol = evaluate_acoustic_check(ext, targets={"T01": pred["T01"] * 1.4, "T02": pred["T02"]})
    first_trial["result"] = attach_separate_acoustic_check(first_trial["result"], out_of_tol)

    # Second trial: contained JSON artifact file with targets_unavailable
    second_trial = log["trials"][1]
    second_tid = second_trial["trial_id"]
    ac_file = drum_dir / "gen" / second_tid / "acoustic_check.json"
    ac_file.parent.mkdir(parents=True, exist_ok=True)
    ac_file.write_text(json.dumps(evaluate_acoustic_check(ext, targets=None)), encoding="utf-8")

    # Add a third synthetic skipped check with hostile HTML text to verify no-JS escaping
    log_path.write_text(json.dumps(log), encoding="utf-8")

    after = cr.review_view(drum_dir, repo)
    assert after["grader_order"] == baseline_order
    after_by_id = {d["trial_id"]: d for d in after["designs"]}
    for tid in baseline_by_id:
        assert after_by_id[tid]["checks"] == baseline_by_id[tid]["checks"]
        assert after_by_id[tid]["all_pass"] == baseline_by_id[tid]["all_pass"]
        assert after_by_id[tid]["rate"] == baseline_by_id[tid]["rate"]

    ac1 = after_by_id[first_tid]["acoustic"]
    assert ac1["status"] == "out_of_tolerance"
    assert ac1["included_in_base_checks"] is False
    assert ac1["included_in_published_rates"] is False
    assert ac1["out_of_tolerance_count"] == 1
    assert ac1["wolfram_cross_check"]["is_stub"] is True

    ac2 = after_by_id[second_tid]["acoustic"]
    assert ac2["status"] == "targets_unavailable"
    assert ac2["targeted_count"] == 0
    assert all(t["target_hz"] is None and t["cents_from_target"] is None for t in ac2["tongues"])

    # API route returns no host paths and no-JS fallback escapes hostile acoustic text.
    first_trial["result"]["acoustic_check"] = skipped_acoustic_check("<script>alert(1)</script>")
    log_path.write_text(json.dumps(log), encoding="utf-8")

    client = TestClient(create_studio_app(registry_path=repo / "registry.json", repo_root=repo), base_url="http://127.0.0.1")
    api_resp = client.get(f"/api/review/{DRUM_RUN}")
    assert api_resp.status_code == 200
    assert str(repo) not in api_resp.text
    html_resp = client.get(f"/review/{DRUM_RUN}")
    assert html_resp.status_code == 200
    assert "<script>alert(1)</script>" not in html_resp.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_resp.text

    # Out-of-run-dir acoustic_check_path is rejected cleanly.
    outside = tmp_path / "outside_acoustic.json"
    outside.write_text(json.dumps(out_of_tol), encoding="utf-8")
    first_trial["result"].pop("acoustic_check", None)
    first_trial["result"].setdefault("artifacts", {})["acoustic_check_path"] = str(outside)
    log_path.write_text(json.dumps(log), encoding="utf-8")
    escaped_view = cr.review_view(drum_dir, repo)
    escaped_d1 = next(d for d in escaped_view["designs"] if d["trial_id"] == first_tid)
    assert escaped_d1["acoustic"] is None

    # Malformed file claiming status="pass" with no targets downgrades to targets_unavailable.
    ac_file.write_text(json.dumps({"status": "pass", "tongues": [{"tongue_id": "T01", "predicted_hz": 440.0}]}), encoding="utf-8")
    downgraded = next(d for d in cr.review_view(drum_dir, repo)["designs"] if d["trial_id"] == second_tid)
    assert downgraded["acoustic"]["status"] == "targets_unavailable"

    # Corrupt JSON file normalizes cleanly to skipped.
    ac_file.write_text("{not valid json", encoding="utf-8")
    corrupt = next(d for d in cr.review_view(drum_dir, repo)["designs"] if d["trial_id"] == second_tid)
    assert corrupt["acoustic"]["status"] == "skipped"


def test_cross_check_cache_misses_when_thickness_or_width_profile_changes(tmp_path: Path):
    ext12 = _synthetic_extraction(lengths_mm=(120.0,), width_mm=20.0, thickness_mm=12.0)
    r1 = evaluate_acoustic_check(ext12, cache=tmp_path)
    r2 = evaluate_acoustic_check(ext12, cache=tmp_path)
    assert r1["wolfram_cross_check"]["cache_hit"] is False
    assert r2["wolfram_cross_check"]["cache_hit"] is True

    # Changing ONLY thickness_mm changes predicted Hz and must miss the cache.
    ext13 = _synthetic_extraction(lengths_mm=(120.0,), width_mm=20.0, thickness_mm=13.0)
    r3 = evaluate_acoustic_check(ext13, cache=tmp_path)
    assert r3["tongues"][0]["predicted_hz"] != r1["tongues"][0]["predicted_hz"]
    assert r3["wolfram_cross_check"]["cache_hit"] is False

    # Changing ONLY interior width samples (keeping neck/head summary scalars identical) must miss the cache.
    ext_taper = _synthetic_extraction(lengths_mm=(120.0,), width_mm=20.0, thickness_mm=12.0)
    ext_taper["tongues"][0]["widths_mm"][20] = 28.0
    r4 = evaluate_acoustic_check(ext_taper, cache=tmp_path)
    assert r4["tongues"][0]["predicted_hz"] != r1["tongues"][0]["predicted_hz"]
    assert r4["wolfram_cross_check"]["cache_hit"] is False


def test_malformed_acoustic_collections_degrade_to_skipped_without_breaking_review(tmp_path: Path):
    pytest.importorskip("fastapi")
    pytest.importorskip("trimesh")
    from fastapi.testclient import TestClient

    from control_room_fixture import DRUM_RUN, build_control_room_repo
    from makerbench.arena_studio import control_room as cr
    from makerbench.arena_studio import create_studio_app

    repo = build_control_room_repo(tmp_path)
    (repo / "runs" / "nightly-cad-queue.json").write_text(
        json.dumps({"schema": "makerbench-nightly-cad-queue-v1", "jobs": []}), encoding="utf-8"
    )
    drum_dir = repo / "runs" / "nightly" / DRUM_RUN
    baseline = cr.review_view(drum_dir, repo)
    baseline_by_id = {d["trial_id"]: d for d in baseline["designs"]}

    log_path = drum_dir / "run_log.json"
    log = json.loads(log_path.read_text(encoding="utf-8"))
    t0_id = log["trials"][0]["trial_id"]
    t1_id = log["trials"][1]["trial_id"]

    # Non-list `tongues` (int) and non-list `limitations` (dict) must degrade to skipped, never raise.
    log["trials"][0]["result"]["acoustic_check"] = {"status": "pass", "tongues": 42}
    log["trials"][1]["result"]["acoustic_check"] = {
        "status": "targets_unavailable",
        "tongues": [],
        "limitations": {"unexpected": "mapping"},
    }
    log_path.write_text(json.dumps(log), encoding="utf-8")

    client = TestClient(
        create_studio_app(registry_path=repo / "registry.json", repo_root=repo),
        base_url="http://127.0.0.1",
    )
    api_resp = client.get(f"/api/review/{DRUM_RUN}")
    assert api_resp.status_code == 200
    payload = api_resp.json()
    assert payload["grader_order"] == baseline["grader_order"]

    by_id = {d["trial_id"]: d for d in payload["designs"]}
    assert by_id[t0_id]["acoustic"]["status"] == "skipped"
    assert "tongues" in by_id[t0_id]["acoustic"]["reason"]
    assert by_id[t1_id]["acoustic"]["status"] == "skipped"
    assert "limitations" in by_id[t1_id]["acoustic"]["reason"]

    # Base checks, all_pass, and rates for all designs remain completely intact.
    for tid, base_design in baseline_by_id.items():
        assert by_id[tid]["checks"] == base_design["checks"]
        assert by_id[tid]["all_pass"] == base_design["all_pass"]
        assert by_id[tid]["rate"] == base_design["rate"]

    # No-JS fallback route also renders cleanly with HTTP 200.
    html_resp = client.get(f"/review/{DRUM_RUN}")
    assert html_resp.status_code == 200
    assert "skipped" in html_resp.text.lower()
