"""``evidence_basis`` on Referee reports: labelling without breaking published attestations."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from makerbench.mission_referee import RefereeReport
from makerbench.verified_split import (
    DEFAULT_EVIDENCE_BASIS,
    EVIDENCE_BASIS_VALUES,
    SubmissionArtifact,
    compute_verification_attestation,
    normalize_evidence_basis,
    sign_referee_report,
    verify_attestation_report,
    verify_lab_submission,
)

REPO_ROOT = Path(__file__).resolve().parents[1]

# Throwaway key used only by this test file; it protects nothing.
TEST_KEY = "unit-test-attestation-key-not-a-real-secret"

# A report shaped exactly like those signed before ``evidence_basis`` existed, and the
# attestation digest the pre-change code (origin/main @ dfcff184) produced for it with
# TEST_KEY. If the signed payload ever changes for default-basis reports, this breaks.
LEGACY_REPORT = {
    "schema_version": "makerbench-mission-referee-v1",
    "challenge_id": "wrf_freeway_aero_pod",
    "entrant_id": "legacy-entrant",
    "model_id": "Legacy Model",
    "verdict": "PASS",
    "mission_score": 91.25,
    "pareto_efficiency_score": 77.5,
    "seed_meta": {"split": "official-heldout", "seed": 123456, "seed_fingerprint_sha256": "ab" * 32},
    "gates": {
        "geometry_cots": {
            "gate": "geometry_cots",
            "status": "pass",
            "score": 100.0,
            "checks": {"fits": True},
            "metrics": {"x": 1.5},
            "failures": [],
        }
    },
    "headline_metrics": {"drag_n": 1.25},
    "failures": [],
    "artifacts": {},
}
LEGACY_DIGEST = "681940b59f55d35732e4dda3043480eaae2bfafa96b36102a5b9a7968c7ae929"


def _legacy_signed() -> dict:
    signed = json.loads(json.dumps(LEGACY_REPORT))
    signed["seed_meta"]["seed"] = None
    signed["seed_meta"]["seed_redacted"] = True
    signed.update(
        {
            "split": "official-heldout",
            "reporting_tier": "verified",
            "verification_status": "official-heldout-verified",
            "verification_attestation_sha256": LEGACY_DIGEST,
        }
    )
    return signed


def _report(**kw) -> RefereeReport:
    return RefereeReport(
        challenge_id="c", entrant_id="e", model_id="m", verdict="INCOMPLETE", mission_score=0.0, **kw
    )


def test_report_field_defaults_to_solver_graded_and_is_serialised():
    assert EVIDENCE_BASIS_VALUES == ("solver_graded", "bench_measured")
    assert DEFAULT_EVIDENCE_BASIS == "solver_graded"
    dumped = _report().model_dump(mode="json")
    assert dumped["evidence_basis"] == "solver_graded"
    assert _report(evidence_basis="bench_measured").model_dump(mode="json")["evidence_basis"] == "bench_measured"
    with pytest.raises(ValidationError):
        _report(evidence_basis="vibes")


def test_report_json_written_before_the_field_existed_still_loads():
    old = _report().model_dump(mode="json")
    del old["evidence_basis"]
    assert RefereeReport.model_validate(old).evidence_basis == "solver_graded"


def test_normalize_evidence_basis():
    assert normalize_evidence_basis(None) == "solver_graded"
    assert normalize_evidence_basis("bench_measured") == "bench_measured"
    for bad in ("", "Solver_Graded", "measured", 1, True, ["solver_graded"]):
        with pytest.raises(ValueError):
            normalize_evidence_basis(bad)


def test_report_attested_before_the_field_existed_still_verifies():
    """Digest pinned from the pre-change code: old published reports keep verifying."""
    legacy = _legacy_signed()
    assert "evidence_basis" not in legacy
    assert verify_attestation_report(legacy, secret_key=TEST_KEY) is True
    # Re-signing the same content today reproduces the historical digest bit-for-bit.
    assert sign_referee_report(LEGACY_REPORT, secret_key=TEST_KEY)["verification_attestation_sha256"] == LEGACY_DIGEST


def test_explicit_default_basis_signs_to_the_same_digest_as_an_absent_one():
    with_default = dict(LEGACY_REPORT, evidence_basis="solver_graded")
    signed = sign_referee_report(with_default, secret_key=TEST_KEY)
    assert signed["verification_attestation_sha256"] == LEGACY_DIGEST
    assert verify_attestation_report(signed, secret_key=TEST_KEY) is True
    # A new-format report (field serialised by RefereeReport) verifies, and so does the
    # same report after an old tool drops the default-valued key.
    del signed["evidence_basis"]
    assert verify_attestation_report(signed, secret_key=TEST_KEY) is True


def test_bench_measured_is_bound_by_the_attestation():
    bench = sign_referee_report(dict(LEGACY_REPORT, evidence_basis="bench_measured"), secret_key=TEST_KEY)
    assert bench["verification_attestation_sha256"] != LEGACY_DIGEST
    assert verify_attestation_report(bench, secret_key=TEST_KEY) is True

    # Relabelling in either direction breaks the signature.
    stripped = {k: v for k, v in bench.items() if k != "evidence_basis"}
    assert verify_attestation_report(stripped, secret_key=TEST_KEY) is False
    assert verify_attestation_report(dict(bench, evidence_basis="solver_graded"), secret_key=TEST_KEY) is False
    relabelled = dict(_legacy_signed(), evidence_basis="bench_measured")
    assert verify_attestation_report(relabelled, secret_key=TEST_KEY) is False

    # An unknown basis can be neither verified nor signed.
    assert verify_attestation_report(dict(bench, evidence_basis="vibes"), secret_key=TEST_KEY) is False
    with pytest.raises(ValueError):
        sign_referee_report(dict(LEGACY_REPORT, evidence_basis="vibes"), secret_key=TEST_KEY)
    with pytest.raises(ValueError):
        compute_verification_attestation(
            entrant_id="e", model_id="m", challenge_id="c", seed_fingerprints=["f"], scores=[1.0],
            verdicts=["PASS"], evidence_basis="vibes", secret_key=TEST_KEY,
        )


def _artifacts(tmp_path: Path, n: int) -> list[SubmissionArtifact]:
    arts = []
    for i in range(n):
        s, b = tmp_path / f"cand_{i}.py", tmp_path / f"bom_{i}.json"
        s.write_text("# candidate\n", encoding="utf-8")
        b.write_text("{}\n", encoding="utf-8")
        arts.append(SubmissionArtifact(ordinal=i, script_path=s, bom_path=b))
    return arts


def test_lab_submission_carries_only_a_unanimous_non_default_basis(tmp_path):
    def _grader(basis):
        def fn(cid, sp, bp, seed):
            out = {"verdict": "PASS", "mission_score": 90.0, "failures": []}
            if basis is not None:
                out["evidence_basis"] = basis(sp) if callable(basis) else basis
            return out

        return fn

    common = dict(
        entrant_id="lab", model_id="Lab", challenge_id="wrf_freeway_aero_pod",
        artifacts=_artifacts(tmp_path, 2), secret_key=TEST_KEY,
    )
    plain = verify_lab_submission(grader_fn=_grader(None), **common)
    explicit = verify_lab_submission(grader_fn=_grader("solver_graded"), **common)
    assert "evidence_basis" not in plain and "evidence_basis" not in explicit
    assert plain["verification_attestation_sha256"] == explicit["verification_attestation_sha256"]
    assert verify_attestation_report(plain, secret_key=TEST_KEY) is True

    bench = verify_lab_submission(grader_fn=_grader("bench_measured"), **common)
    assert bench["evidence_basis"] == "bench_measured"
    assert bench["verification_attestation_sha256"] != plain["verification_attestation_sha256"]
    assert verify_attestation_report(bench, secret_key=TEST_KEY) is True
    assert verify_attestation_report({k: v for k, v in bench.items() if k != "evidence_basis"}, secret_key=TEST_KEY) is False

    mixed = _grader(lambda sp: "bench_measured" if sp.name.endswith("_0.py") else "solver_graded")
    with pytest.raises(ValueError, match="disagree"):
        verify_lab_submission(grader_fn=mixed, **common)


def test_publisher_row_is_unchanged_for_default_and_labels_bench_measured(tmp_path):
    from scripts.publish_challenge_report import publish_report

    ch_json = REPO_ROOT / "challenges" / "wrf_freeway_aero_pod" / "challenge.json"

    def _publish(name: str, report: dict, **kw) -> dict:
        site_dir = tmp_path / name
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps(report), encoding="utf-8")
        out = publish_report(ch_json, path, site_dir=site_dir, **kw)
        ch = json.loads(out.read_text(encoding="utf-8"))["challenges"][0]
        rows = ch.get("verified_entries") or ch.get("entries")
        return rows[0]

    base = {k: v for k, v in LEGACY_REPORT.items() if k != "seed_meta"}
    old_row = _publish("old", base)
    new_row = _publish("new", dict(base, evidence_basis="solver_graded"))
    assert "evidence_basis" not in old_row
    assert new_row == old_row  # solver-graded rows are byte-identical to pre-field rows

    assert _publish("bench", dict(base, evidence_basis="bench_measured"))["evidence_basis"] == "bench_measured"

    with pytest.raises(ValueError):
        _publish("bad", dict(base, evidence_basis="vibes"))
    assert not (tmp_path / "bad").exists()  # refused before anything is written

    # Verified tier: the legacy attested report still publishes; a relabelled one is refused.
    legacy_row = _publish("legacy", _legacy_signed(), verified_secret_key=TEST_KEY)
    assert legacy_row["reporting_tier"] == "verified" and "evidence_basis" not in legacy_row
    with pytest.raises(PermissionError):
        _publish("forged", dict(_legacy_signed(), evidence_basis="bench_measured"), verified_secret_key=TEST_KEY)
