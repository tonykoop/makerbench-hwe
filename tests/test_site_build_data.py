"""Site aggregation contract tests."""

from html.parser import HTMLParser
import importlib.util
import json
import os
import re
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "makerbench_site_build_data",
    ROOT / "site" / "build_data.py",
)
build_data = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(build_data)

DRIFT_SPEC = importlib.util.spec_from_file_location(
    "makerbench_site_check_data_drift",
    ROOT / "site" / "check_data_drift.py",
)
check_data_drift = importlib.util.module_from_spec(DRIFT_SPEC)
sys.modules[DRIFT_SPEC.name] = check_data_drift
DRIFT_SPEC.loader.exec_module(check_data_drift)


class _AnchorAndIdParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids: set[str] = set()
        self.anchors: list[dict[str, str]] = []
        self._current: dict[str, str] | None = None

    def handle_starttag(self, tag, attrs):
        attrs_dict = dict(attrs)
        if "id" in attrs_dict:
            self.ids.add(attrs_dict["id"])
        if tag == "a":
            self._current = {"href": attrs_dict.get("href", ""), "text": ""}

    def handle_data(self, data):
        if self._current is not None:
            self._current["text"] += data

    def handle_endtag(self, tag):
        if tag == "a" and self._current is not None:
            self._current["text"] = " ".join(self._current["text"].split())
            self.anchors.append(self._current)
            self._current = None


def test_published_site_pages_carry_noai_meta():
    """Keep the two development previews unindexed and the public signal elsewhere."""
    def robots_tag(path):
        tag = build_data.ROBOTS_META_TAG
        if path.relative_to(ROOT / "site").as_posix() in {"grand-challenges.html", "replays/index.html", "compare.html", "pcb.html", "planetary.html"}:
            return tag.replace('content="index, follow,', 'content="noindex, nofollow,')
        return tag

    missing = [
        path.relative_to(ROOT).as_posix()
        for path in sorted((ROOT / "site").glob("**/*.html"))
        if robots_tag(path) not in path.read_text(encoding="utf-8")
    ]
    assert missing == []


def test_committed_site_data_matches_build_data_generator():
    """Committed build_data-owned JSON must match a fresh generator run."""
    report = check_data_drift.check_build_data_drift(ROOT)
    assert not report.has_drift, report.format()


def _write_run(
    path,
    model,
    reasoning_level,
    score,
    provenance="community",
    dossier_scores=None,
    row_fields=None,
    agent_identifier=None,
    grader_environment=None,
    run_fields=None,
):
    row = {
        "task_id": "vented_plate",
        "seed": 0,
        "track": "blind",
        "grade": {
            "task_id": "vented_plate",
            "track": "blind",
            "score": score,
            "levels": [],
        },
    }
    if dossier_scores is not None:
        row["dossier_scores"] = dossier_scores
    if row_fields:
        row.update(row_fields)
    payload = {
        "benchmark_version": "0.1.0",
        "benchmark_profile": "core",
        "result_provenance": provenance,
        "model_identifier": model,
        "reasoning_level": reasoning_level,
        "results": [row],
    }
    if agent_identifier is not None:
        payload["agent_identifier"] = agent_identifier
    if grader_environment is not None:
        payload["grader_environment"] = grader_environment
    if run_fields:
        payload.update(run_fields)
    path.write_text(json.dumps(payload), encoding="utf-8")


def _write_multi_seed_run(path, model, scores, *, task_id="vented_plate", track="blind",
                          infra_seeds=0):
    """A run with one row per score (distinct seeds) plus optional infra-error rows."""
    results = []
    seed = 0
    for s in scores:
        results.append({
            "task_id": task_id, "seed": seed, "track": track,
            "grade": {"task_id": task_id, "track": track, "score": s, "levels": []},
        })
        seed += 1
    for _ in range(infra_seeds):
        results.append({
            "task_id": task_id, "seed": seed, "track": track,
            "grade": {"task_id": task_id, "track": track, "score": 0,
                      "notes": "agent_error", "levels": []},
        })
        seed += 1
    path.write_text(json.dumps({
        "benchmark_version": "0.1.0", "benchmark_profile": "core",
        "result_provenance": "community", "model_identifier": model,
        "results": results,
    }), encoding="utf-8")


def test_site_reports_per_cell_n_and_spread(tmp_path):
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_multi_seed_run(results_dir / "run.json", "spread-model", [4, 3, 4, 2, 4])
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    cell = build_data.build_payload(results_dir, registry)["models"][0]["tracks"]["blind"]["families"]["vented_plate"]
    assert cell["n_seeds"] == 5
    assert cell["mean_score"] == 3.4
    assert cell["score_min"] == 2 and cell["score_max"] == 4
    # sample sd of [4,3,4,2,4] = sqrt(0.8) ~= 0.894; stderr = sd/sqrt(5)
    assert cell["score_std"] == 0.89
    assert cell["score_stderr"] == 0.4
    assert cell["score_ci95_low"] == 2.29
    assert cell["score_ci95_high"] == 4.0
    assert cell["score_ci95_margin"] == 1.11


def test_site_single_seed_has_null_spread_not_false_certainty(tmp_path):
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_multi_seed_run(results_dir / "run.json", "one-seed", [3])
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    cell = build_data.build_payload(results_dir, registry)["models"][0]["tracks"]["blind"]["families"]["vented_plate"]
    assert cell["n_seeds"] == 1
    assert cell["score_std"] is None and cell["score_stderr"] is None
    assert cell["score_ci95_low"] is None and cell["score_ci95_high"] is None
    assert cell["score_ci95_margin"] is None
    assert cell["score_min"] == 3 and cell["score_max"] == 3


def test_site_excludes_infra_rows_from_n_and_spread(tmp_path):
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_multi_seed_run(results_dir / "run.json", "infra-model", [4, 4], infra_seeds=2)
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    track = build_data.build_payload(results_dir, registry)["models"][0]["tracks"]["blind"]
    cell = track["families"]["vented_plate"]
    # Spread and N count only the 2 gradable seeds; infra is surfaced separately.
    assert cell["n_seeds"] == 2 and cell["n_infra"] == 2
    assert cell["mean_score"] == 4.0 and cell["score_std"] == 0.0
    assert cell["score_ci95_low"] == 4.0 and cell["score_ci95_high"] == 4.0
    assert track["n_seeds_total"] == 2


def test_site_reports_track_level_seed_totals_for_mixed_counts(tmp_path):
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    # vented_plate run at 3 seeds, laser at 5 seeds: honestly mixed N.
    _write_multi_seed_run(results_dir / "vp.json", "mixed", [4, 4, 3], task_id="vented_plate")
    _write_multi_seed_run(results_dir / "lz.json", "mixed", [2, 2, 2, 2, 2], task_id="laser_tab_slot_panel")
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps({"task_families": [
        {"id": "vented_plate", "title": "Vented plate", "tracks": ["blind"]},
        {"id": "laser_tab_slot_panel", "title": "Laser", "tracks": ["blind"]},
    ]}), encoding="utf-8")

    track = build_data.build_payload(results_dir, registry)["models"][0]["tracks"]["blind"]
    assert track["families"]["vented_plate"]["n_seeds"] == 3
    assert track["families"]["laser_tab_slot_panel"]["n_seeds"] == 5
    assert track["n_seeds_total"] == 8
    assert track["n_families_scored"] == 2
    assert track["overall_mean_stderr"] is not None  # 2 families -> defined
    assert track["overall_score_ci95_low"] is not None
    assert track["overall_score_ci95_high"] is not None


def test_site_dedupes_legacy_and_r_prefixed_results_by_seed(tmp_path):
    """A newer r_ result file supersedes legacy rows for the same seed (#516)."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    legacy = results_dir / "enclosure_fastened_blind.json"
    prefixed = results_dir / "r_enclosure_fastened_blind.json"
    _write_multi_seed_run(
        legacy,
        "dedupe-model",
        [1, 1, 4],
        task_id="enclosure_fastened",
    )
    _write_multi_seed_run(
        prefixed,
        "dedupe-model",
        [4, 3],
        task_id="enclosure_fastened",
    )
    os.utime(legacy, (1000, 1000))
    os.utime(prefixed, (2000, 2000))
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps({"task_families": [
        {"id": "enclosure_fastened", "title": "Enclosure", "tracks": ["blind"]},
    ]}), encoding="utf-8")

    cell = build_data.build_payload(results_dir, registry)["models"][0]["tracks"]["blind"][
        "families"
    ]["enclosure_fastened"]

    assert cell["n_seeds"] == 3
    assert cell["mean_score"] == build_data._round((4 + 3 + 4) / 3)
    assert sorted(cell["seed_scores"]) == [3.0, 4.0, 4.0]


def test_site_excludes_diagnostic_and_calibrator_families_from_stats(tmp_path):
    """diagnostic_ablations / intermediate_calibrators surface as extra radar
    spokes (flagged ``extended``) but must never enter Core N/mean/spread."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    # Results exist for BOTH a real family and a calibrator family.
    _write_multi_seed_run(results_dir / "vp.json", "m", [4, 4, 4], task_id="vented_plate")
    _write_multi_seed_run(results_dir / "cal.json", "m", [1, 1, 1], task_id="enclosure_dfm_tight")
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps({
        "task_families": [{"id": "vented_plate", "title": "Vented plate", "tracks": ["blind"]}],
        "diagnostic_ablations": {"ladders": [{"rungs": [{"id": "enclosure_two_body"}]}]},
        "intermediate_calibrators": {"calibrators": [{"id": "enclosure_dfm_tight"}]},
    }), encoding="utf-8")

    payload = build_data.build_payload(results_dir, registry)
    track = payload["models"][0]["tracks"]["blind"]
    assert [f["id"] for f in payload["task_families"]] == ["vented_plate"]
    # The calibrator still carries data (flagged extended in the per-family cells)
    # but, after #4, no longer gets its own radar spoke; the Core family is not
    # flagged. The data-less diagnostic rung never appears.
    assert track["families"]["enclosure_dfm_tight"]["extended"] is True
    assert "extended" not in track["families"]["vented_plate"]
    assert "enclosure_two_body" not in track["families"]
    assert "enclosure_dfm_tight" not in [a["id"] for a in payload["capability_axes"]]
    # Core stats stay clean: the 1.0 calibrator scores never pull mean/totals.
    assert track["overall_mean"] == 4.0
    assert track["n_seeds_total"] == 3
    assert track["n_families_scored"] == 1


def test_site_passes_input_modalities_through(tmp_path):
    """#49: the modality axis is registry-driven; families without the field
    default to text-only so older registries keep working."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_multi_seed_run(results_dir / "vp.json", "m", [4], task_id="vented_plate")
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps({
        "task_families": [
            {"id": "vented_plate", "title": "Vented plate", "tracks": ["blind"]},
            {"id": "re_image", "title": "RE from renders", "tracks": ["blind"],
             "input_modalities": ["text", "image"]},
        ],
    }), encoding="utf-8")

    payload = build_data.build_payload(results_dir, registry)
    by_id = {f["id"]: f for f in payload["task_families"]}
    assert by_id["vented_plate"]["input_modalities"] == ["text"]
    assert by_id["re_image"]["input_modalities"] == ["text", "image"]


def test_site_ignores_frontier_ladders(tmp_path):
    """frontier_ladders rungs may surface as radar spokes but must never enter
    task_families, Core means, or Core seed totals."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_multi_seed_run(results_dir / "vp.json", "m", [4, 4], task_id="vented_plate")
    _write_multi_seed_run(
        results_dir / "tray.json", "m", [1, 1], task_id="sheet_metal_multibend_tray"
    )
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps({
        "task_families": [{"id": "vented_plate", "title": "Vented plate", "tracks": ["blind"]}],
        "frontier_ladders": {"ladders": [{"rungs": [
            {"id": "sheet_metal_multibend_tray", "status": "deferred"},
        ]}]},
    }), encoding="utf-8")

    payload = build_data.build_payload(results_dir, registry)
    track = payload["models"][0]["tracks"]["blind"]
    assert [f["id"] for f in payload["task_families"]] == ["vented_plate"]
    # Frontier rung with data is flagged extended in the per-family cells but, after
    # #4, no longer gets its own radar spoke; it stays out of Core stats either way.
    assert track["families"]["sheet_metal_multibend_tray"]["extended"] is True
    assert "sheet_metal_multibend_tray" not in [a["id"] for a in payload["capability_axes"]]
    assert track["overall_mean"] == 4.0   # frontier rung's 1.0 never pulls the mean
    assert track["n_seeds_total"] == 2    # frontier seeds excluded from totals
    assert track["n_families_scored"] == 1


def test_site_reports_task_saturation_without_changing_scores(tmp_path):
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    # Three top blind rows all score near ceiling on vented_plate. Perception is
    # also high, so the family no longer separates tracks.
    _write_multi_seed_run(results_dir / "a_blind.json", "model-a", [4, 4, 4])
    _write_multi_seed_run(
        results_dir / "a_perception.json", "model-a", [4, 4, 4], track="perception"
    )
    _write_multi_seed_run(results_dir / "b_blind.json", "model-b", [4, 4, 4])
    _write_multi_seed_run(
        results_dir / "b_perception.json", "model-b", [4, 4, 4], track="perception"
    )
    _write_multi_seed_run(results_dir / "c_blind.json", "model-c", [4, 4, 3])
    _write_multi_seed_run(
        results_dir / "c_perception.json", "model-c", [4, 4, 4], track="perception"
    )
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    payload = build_data.build_payload(results_dir, registry)
    row = payload["models"][0]
    family = payload["saturation"]["task_families"][0]

    assert payload["saturation"]["score_impact"] == "none"
    assert row["tracks"]["blind"]["overall_mean"] == 4.0
    assert row["tracks"]["blind"]["families"]["vented_plate"]["mean_score"] == 4.0
    assert family["id"] == "vented_plate"
    assert family["status"] == "refresh_candidate"
    assert set(family["signals"]) >= {
        "mean_score_near_ceiling",
        "score_std_low",
        "l4_pass_rate_high",
        "repeated_perfect_model_tracks",
        "blind_perception_gap_low",
    }
    assert family["metrics"]["n_top_models_scored"] == 3
    assert family["metrics"]["l4_pass_rate_top_models"] == 0.889
    assert family["metrics"]["known_memorization_or_coddling_risk"] == "not_assessed"


def test_site_saturation_requires_enough_top_model_rows(tmp_path):
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_multi_seed_run(results_dir / "a.json", "model-a", [4, 4, 4])
    _write_multi_seed_run(results_dir / "b.json", "model-b", [4, 4, 4])
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    family = build_data.build_payload(results_dir, registry)["saturation"]["task_families"][0]

    assert family["status"] == "insufficient_data"
    assert family["signals"] == [
        "mean_score_near_ceiling",
        "score_std_low",
        "l4_pass_rate_high",
        "repeated_perfect_model_tracks",
    ]


def test_site_existing_three_seed_bundle_stays_valid_and_additive(tmp_path):
    """A pre-existing single-row (legacy N) bundle still builds; new fields are additive."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(results_dir / "legacy.json", "legacy", "high", 3)  # one seed, original helper
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    cell = build_data.build_payload(results_dir, registry)["models"][0]["tracks"]["blind"]["families"]["vented_plate"]
    # Original fields unchanged...
    assert cell["mean_score"] == 3.0 and cell["n_seeds"] == 1
    # ...and the new spread fields are present and honest for a single seed.
    assert "score_std" in cell and cell["score_std"] is None


def test_site_groups_reasoning_levels_separately(tmp_path):
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(results_dir / "low.json", "same-model", "low", 1)
    _write_run(results_dir / "high.json", "same-model", "high", 4)

    registry = tmp_path / "registry.json"
    registry.write_text(
        json.dumps({
            "task_families": [
                {
                    "id": "vented_plate",
                    "title": "Vented plate",
                    "tracks": ["blind"],
                }
            ]
        }),
        encoding="utf-8",
    )

    payload = build_data.build_payload(results_dir, registry)
    rows = sorted(payload["models"], key=lambda row: row["reasoning_level"])

    assert [row["identifier"] for row in rows] == ["same-model", "same-model"]
    assert [row["reasoning_level"] for row in rows] == ["high", "low"]
    assert rows[0]["row_id"] != rows[1]["row_id"]
    assert [row["tracks"]["blind"]["overall_mean"] for row in rows] == [4.0, 1.0]
    assert [row["model_family"] for row in rows] == ["same-model", "same-model"]


def test_site_groups_provenance_separately(tmp_path):
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(results_dir / "community.json", "same-model", None, 1, "community")
    _write_run(results_dir / "official.json", "same-model", None, 4, "official")

    registry = tmp_path / "registry.json"
    registry.write_text(
        json.dumps({
            "task_families": [
                {
                    "id": "vented_plate",
                    "title": "Vented plate",
                    "tracks": ["blind"],
                }
            ]
        }),
        encoding="utf-8",
    )

    payload = build_data.build_payload(results_dir, registry)
    rows = sorted(payload["models"], key=lambda row: row["result_provenance"])

    assert [row["identifier"] for row in rows] == ["same-model", "same-model"]
    assert [row["result_provenance"] for row in rows] == ["community", "official"]
    assert rows[0]["row_id"] != rows[1]["row_id"]


def _single_family_registry(path):
    path.write_text(
        json.dumps({
            "task_families": [
                {"id": "vented_plate", "title": "Vented plate", "tracks": ["blind"]}
            ]
        }),
        encoding="utf-8",
    )


def test_site_groups_different_harnesses_separately(tmp_path):
    """Same model + reasoning + provenance but different harness stay distinct rows."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(results_dir / "cli.json", "same-model", "high", 4, agent_identifier="claude_cli")
    _write_run(results_dir / "api.json", "same-model", "high", 1, agent_identifier="anthropic_api")

    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    payload = build_data.build_payload(results_dir, registry)
    rows = sorted(payload["models"], key=lambda row: row["agent_identifier"])

    assert [row["agent_identifier"] for row in rows] == ["anthropic_api", "claude_cli"]
    assert rows[0]["row_id"] != rows[1]["row_id"]
    # Scores are not conflated across harnesses — each keeps its own mean.
    assert {row["tracks"]["blind"]["overall_mean"] for row in rows} == {4.0, 1.0}
    # Known harnesses extend the share slug so badge/page URLs stay distinct.
    assert rows[0]["badge_slug"] == "same-model-high-community-anthropic-api"
    assert rows[1]["badge_slug"] == "same-model-high-community-claude-cli"


def test_site_marks_and_pins_human_baseline_as_reference(tmp_path):
    """A `human-baseline` row (issue #24) is a calibration reference, not a
    competitor: it is flagged distinctly from the deterministic control, pinned
    out of the ranked field even when it outscores a real model, and excluded
    from the headline leader."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    # The human row outscores the only real model on purpose: a reference row
    # must never be promoted into the leader spot by virtue of a higher score.
    _write_run(results_dir / "model.json", "real-model", "high", 1)
    _write_run(results_dir / "human.json", "human-baseline", "expert-machinist", 4)

    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    payload = build_data.build_payload(results_dir, registry)
    by_id = {row["identifier"]: row for row in payload["models"]}

    # The human row is flagged as a human baseline but NOT as the deterministic
    # control — the two reference kinds stay distinguishable.
    assert by_id["human-baseline"]["is_human_baseline"] is True
    assert by_id["human-baseline"]["is_control"] is False
    assert by_id["real-model"]["is_human_baseline"] is False

    # Despite scoring 4 vs the real model's 1, the human row is pinned last.
    order = [row["identifier"] for row in payload["models"]]
    assert order == ["real-model", "human-baseline"]

    # The headline leader is the real model, not the higher-scoring reference.
    assert "Blind-track configurations: 1." in payload["headline"]
    assert "Measured 1 of 1 registered families." in payload["headline"]
    assert "human-baseline" not in payload["headline"]

    # The OG share leader also skips the reference row.
    assert "human-baseline" not in build_data.leaderboard_og_svg(payload)


def test_site_orders_human_baseline_above_control_below_competitors(tmp_path):
    """When both reference kinds are present, competitors rank first, then the
    human baseline, then the deterministic control — regardless of raw score."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(results_dir / "model.json", "real-model", "high", 1)
    _write_run(results_dir / "human.json", "human-baseline", "expert-machinist", 4)
    _write_run(results_dir / "control.json", "baseline-v0", None, 4)

    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    payload = build_data.build_payload(results_dir, registry)
    order = [row["identifier"] for row in payload["models"]]

    assert order == ["real-model", "human-baseline", "baseline-v0"]
    by_id = {row["identifier"]: row for row in payload["models"]}
    assert by_id["baseline-v0"]["is_control"] is True
    assert by_id["baseline-v0"]["is_human_baseline"] is False


def test_site_partitions_autonomous_and_workflow_into_separate_leagues(tmp_path):
    """Same model produced by an autonomous run vs an assisted-workflow stack
    becomes two distinct rows in two distinct, never-cross-ranked leagues."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(results_dir / "auto.json", "same-model", None, 4)
    _write_run(
        results_dir / "wf.json", "same-model", None, 1,
        run_fields={
            "harness_class": "assisted-workflow",
            "harness_subclass": "gui-injected-copilot",
        },
    )
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    payload = build_data.build_payload(results_dir, registry)

    # The two leagues are advertised at the top level for the site to render.
    assert [lg["id"] for lg in payload["leagues"]] == ["autonomous", "workflows"]

    by_league = {row["league"]: row for row in payload["models"]}
    assert set(by_league) == {"autonomous", "workflows"}
    assert by_league["autonomous"]["harness_class"] == "autonomous"
    assert by_league["autonomous"]["harness_subclass"] is None
    assert by_league["workflows"]["harness_class"] == "assisted-workflow"
    assert by_league["workflows"]["harness_subclass"] == "gui-injected-copilot"
    # Scores are never conflated across leagues; distinct rows, distinct row_ids.
    assert by_league["autonomous"]["row_id"] != by_league["workflows"]["row_id"]
    assert by_league["autonomous"]["tracks"]["blind"]["overall_mean"] == 4.0
    assert by_league["workflows"]["tracks"]["blind"]["overall_mean"] == 1.0
    # Autonomous league is ordered ahead of the workflow league — rows never rank
    # across leagues even though the workflow row scores lower.
    leagues_in_order = [row["league"] for row in payload["models"]]
    assert leagues_in_order.index("autonomous") < leagues_in_order.index("workflows")


def test_site_caps_workflow_rows_at_artifact_verified(tmp_path):
    """An assisted-workflow row claiming official-heldout-verified is structurally
    impossible — build_data clamps it to public-regrade-verified."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(
        results_dir / "wf.json", "wf-model", None, 3,
        run_fields={
            "harness_class": "assisted-workflow",
            "verification_status": "official-heldout-verified",
        },
    )
    # An autonomous run keeps the full ladder — same claim survives.
    _write_run(
        results_dir / "auto.json", "auto-model", None, 3,
        run_fields={"verification_status": "official-heldout-verified"},
    )
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    payload = build_data.build_payload(results_dir, registry)
    by_id = {row["identifier"]: row for row in payload["models"]}
    assert by_id["wf-model"]["verification_status"] == "public-regrade-verified"
    assert by_id["auto-model"]["verification_status"] == "official-heldout-verified"


def test_site_payload_emits_hii_badge_metadata_from_workflow_manifest(tmp_path):
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(
        results_dir / "l0.json",
        "workflow-model",
        "high",
        4,
        row_fields={
            "workflow_manifest": {
                "hii": {
                    "highest_level": "L0",
                    "autonomy_ratio": 1.0,
                }
            }
        },
        run_fields={"harness_class": "assisted-workflow"},
    )
    _write_run(
        results_dir / "l2.json",
        "workflow-model",
        "high",
        3,
        row_fields={
            "workflow_manifest": {
                "hii": {
                    "highest_level": "L2",
                    "autonomy_ratio": 0.25,
                }
            }
        },
        run_fields={"harness_class": "assisted-workflow"},
    )
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    row = build_data.build_payload(results_dir, registry)["models"][0]

    assert row["hii_badge"] == {
        "level": "L2",
        "title": "Master Triage",
        "label": "L2 Master Triage",
        "criteria": "Heavy copilot or manual geometry-edit intervention was disclosed.",
    }
    assert row["tracks"]["blind"]["overall_mean"] == 3.5


def test_site_payload_accepts_legacy_human_intervention_index_badge(tmp_path):
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(
        results_dir / "legacy_hii.json",
        "workflow-model",
        "high",
        4,
        row_fields={"workflow_manifest": {"human_intervention_index": "L1"}},
        run_fields={"harness_class": "assisted-workflow"},
    )
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    row = build_data.build_payload(results_dir, registry)["models"][0]

    assert row["hii_badge"]["label"] == "L1 Elite Copilot"
    assert row["hii_badge"]["criteria"] == (
        "Light natural-language steering, with no manual geometry editing disclosed."
    )


def test_site_autonomous_rows_unchanged_by_dual_league(tmp_path):
    """A legacy autonomous bundle (no harness_class) keeps its original row_id and
    lands in the autonomous league — the dual-league change is additive for it."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(results_dir / "auto.json", "legacy-model", "high", 4)
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    row = build_data.build_payload(results_dir, registry)["models"][0]
    assert row["harness_class"] == "autonomous"
    assert row["league"] == "autonomous"
    assert "hii_badge" not in row
    # row_id carries no harness_class segment — byte-identical to the pre-#90 key.
    assert row["row_id"] == '["legacy-model","high","community","legacy_unknown"]'


def test_site_payload_includes_delta_dossier_without_changing_scores(tmp_path):
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    manifest = {
        "stack": {
            "orchestrator": "Codex GPT-5.5",
            "framework": "makerbench-logger",
        },
        "human_intervention_index": "L1",
        "metrics": {"wall_clock_seconds": 100, "tool_calls_count": 8},
    }
    _write_run(
        results_dir / "rev1.json",
        "same-model",
        "high",
        3,
        row_fields={
            "workflow_manifest": {
                **manifest,
                "human_intervention_index": "L2",
                "metrics": {"wall_clock_seconds": 120, "tool_calls_count": 10},
            },
            "certificate_history": [{"revision": 1, "issued_at": "2026-06-01T00:00:00Z"}],
        },
        agent_identifier="codex_cli",
    )
    _write_run(
        results_dir / "rev2.json",
        "same-model",
        "high",
        4,
        row_fields={
            "workflow_manifest": manifest,
            "certificate_history": [{"revision": 2, "issued_at": "2026-06-02T00:00:00Z"}],
        },
        agent_identifier="codex_cli",
    )
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    payload = build_data.build_payload(results_dir, registry)
    row = payload["models"][0]
    series = payload["delta_dossier"]["stacks"][0]["series"][0]

    assert row["tracks"]["blind"]["overall_mean"] == 3.5
    assert payload["delta_dossier"]["score_impact"] == "none"
    assert series["delta"]["score_trend"] == "improved"
    assert series["delta"]["wall_time_reduction_pct"] == 16.67
    assert series["delta"]["tool_call_trend"] == "improved"
    assert series["delta"]["hii_trend"] == "down"


def test_site_marks_missing_harness_as_legacy_unknown(tmp_path):
    """A bundle without agent_identifier is disclosed as legacy_unknown, not guessed."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(results_dir / "legacy.json", "legacy-model", "high", 3)

    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    payload = build_data.build_payload(results_dir, registry)
    row = payload["models"][0]

    assert row["agent_identifier"] == "legacy_unknown"
    # Legacy rows keep the original three-part slug so existing share URLs hold.
    assert row["badge_slug"] == "legacy-model-high-community"
    assert row["tracks"]["blind"]["overall_mean"] == 3.0


def test_site_tolerates_grader_environment_without_changing_scores(tmp_path):
    """A run carrying grader_environment builds fine; the score is unaffected."""
    grader_environment = {
        "makerbench": "0.1.0",
        "openscad": "2026.06.08",
        "openscad_reference": "2021.01",
        "openscad_comparability": "non_reference",
        "trimesh": "4.12.2",
    }
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(
        results_dir / "with_grader.json",
        "graded-model",
        "high",
        4,
        grader_environment=grader_environment,
    )

    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    payload = build_data.build_payload(results_dir, registry)
    row = payload["models"][0]

    # Grader metadata is reproducibility info only — it must not move the score.
    assert row["tracks"]["blind"]["overall_mean"] == 4.0
    assert row["grader_environment"] == grader_environment


def test_site_groups_known_exact_models_for_spider_charts():
    assert build_data.model_family("claude-code-sonnet") == "Sonnet"
    assert build_data.model_family("claude-code-sonnet-4.6-thinking-high") == "Sonnet 4.6"
    assert build_data.model_family("claude-code-opus-4.8") == "Opus 4.8"
    assert build_data.model_family("claude-code-haiku-4.5") == "Haiku 4.5"
    # Dash- and dot-spelled versions of one model collapse to a single family
    # (else the spider view shows duplicate "Sonnet 4.6"/"Haiku 4.5" cards).
    assert build_data.model_family("claude-code-sonnet-4-6") == "Sonnet 4.6"
    assert build_data.model_family("claude-code-haiku-4-5") == "Haiku 4.5"
    assert build_data.model_family("antigravity-gemini-default") == "Gemini"
    assert build_data.model_family("antigravity-gemini-3.5-flash") == "Gemini 3.5 Flash"
    assert build_data.model_family("antigravity-gemini-3.1-pro") == "Gemini 3.1 Pro"
    assert build_data.model_family("antigravity-gemini-3-flash-preview") == "Gemini 3 Flash Preview"
    assert build_data.model_family("codex-gpt-5.5") == "Codex GPT-5.5"
    # Distinct SKUs of one GPT version get their own card (legend can't tell
    # mini/spark from the full model otherwise).
    assert build_data.model_family("codex-gpt-5.4") == "Codex GPT-5.4"
    assert build_data.model_family("codex-gpt-5.4-mini") == "Codex GPT-5.4 Mini"
    assert build_data.model_family("codex-gpt-5.3-codex-spark") == "Codex GPT-5.3 Spark"
    assert build_data.model_family("baseline-v0") == "Baseline"


def test_site_builds_capability_profile_with_explicit_missing_axes(tmp_path):
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(results_dir / "run.json", "profile-model", None, 4)

    registry = tmp_path / "registry.json"
    registry.write_text(
        json.dumps({
            "capability_axes": [
                {
                    "id": "spatial_geometry",
                    "title": "Spatial geometry",
                    "scoring_categories": ["structural", "dfm"],
                    "task_families": ["vented_plate"],
                },
                {
                    "id": "laser_2d",
                    "title": "Laser 2D",
                    "scoring_categories": ["structural", "dfm"],
                    "task_families": ["laser_tab_slot_panel"],
                },
            ],
            "task_families": [
                {
                    "id": "vented_plate",
                    "title": "Vented plate",
                    "pack": "core-3d-print",
                    "graded_categories": ["structural", "dfm"],
                    "capability_axes": ["spatial_geometry"],
                    "tracks": ["blind"],
                },
                {
                    "id": "laser_tab_slot_panel",
                    "title": "Laser tab-slot panel",
                    "pack": "laser-2d",
                    "graded_categories": ["structural", "dfm"],
                    "capability_axes": ["laser_2d"],
                    "tracks": ["blind"],
                },
            ]
        }),
        encoding="utf-8",
    )

    payload = build_data.build_payload(results_dir, registry)
    row = payload["models"][0]
    profile = row["tracks"]["blind"]["capability_profile"]

    assert [axis["id"] for axis in payload["capability_axes"]] == [
        "spatial_geometry",
        "laser_2d",
    ]
    assert payload["capability_axes"][0]["title"] == "Spatial geometry"
    assert profile["spatial_geometry"]["mean_score"] == 4.0
    assert profile["spatial_geometry"]["n_families"] == 1
    assert profile["laser_2d"]["mean_score"] is None
    assert profile["laser_2d"]["n_missing"] == 1
    assert profile["laser_2d"]["missing_task_family_ids"] == ["laser_tab_slot_panel"]


def test_site_adds_badge_and_share_paths(tmp_path):
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(results_dir / "run.json", "same model", "high", 4)

    registry = tmp_path / "registry.json"
    registry.write_text(
        json.dumps({
            "task_families": [
                {
                    "id": "vented_plate",
                    "title": "Vented plate",
                    "tracks": ["blind"],
                }
            ]
        }),
        encoding="utf-8",
    )

    payload = build_data.build_payload(results_dir, registry)
    row = payload["models"][0]

    assert row["badge_slug"] == "same-model-high-community"
    assert row["badge_endpoint"] == "data/badges/same-model-high-community.json"
    assert row["model_page"] == "models/same-model-high-community/"
    assert row["og_image"] == "assets/og/models/same-model-high-community.svg"

    badge = build_data.build_badge_payload(row)
    assert badge["schemaVersion"] == 1
    assert badge["label"] == "MakerBench"
    assert badge["message"] == "4.00/4 blind"
    assert badge["color"] == "brightgreen"


def test_write_adoption_artifacts(tmp_path):
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(results_dir / "run.json", "share-model", None, 2)

    registry = tmp_path / "registry.json"
    registry.write_text(
        json.dumps({
            "task_families": [
                {
                    "id": "vented_plate",
                    "title": "Vented plate",
                    "tracks": ["blind"],
                }
            ]
        }),
        encoding="utf-8",
    )

    payload = build_data.build_payload(results_dir, registry)
    build_data.write_adoption_artifacts(
        payload,
        badge_dir=tmp_path / "site" / "data" / "badges",
        og_dir=tmp_path / "site" / "assets" / "og",
        model_pages_dir=tmp_path / "site" / "models",
        site_base_url="https://example.test/makerbench",
    )

    slug = "share-model-default-community"
    badge = json.loads(
        (tmp_path / "site" / "data" / "badges" / f"{slug}.json").read_text(
            encoding="utf-8"
        )
    )
    badge_index = json.loads(
        (tmp_path / "site" / "data" / "badges" / "index.json").read_text(
            encoding="utf-8"
        )
    )
    model_page = (tmp_path / "site" / "models" / slug / "index.html").read_text(
        encoding="utf-8"
    )

    assert badge["message"] == "2.00/4 blind"
    assert badge_index["models"][0]["badge_url"] == (
        f"https://example.test/makerbench/data/badges/{slug}.json"
    )
    assert "https%3A%2F%2Fexample.test%2Fmakerbench%2Fdata%2Fbadges" in (
        badge_index["models"][0]["shields_url"]
    )
    assert (tmp_path / "site" / "assets" / "og" / "leaderboard.svg").exists()
    assert (tmp_path / "site" / "assets" / "og" / "models" / f"{slug}.svg").exists()
    assert 'property="og:image"' in model_page


def test_site_surfaces_dossier_scores_separately_from_geometry(tmp_path):
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(
        results_dir / "run.json",
        "handoff-model",
        None,
        4,
        dossier_scores={
            "task_id": "vented_plate",
            "required_categories": ["bom"],
            "score": 0.0,
            "max_score": 1.0,
            "categories": [
                {
                    "category": "bom",
                    "passed": False,
                    "score": 0.0,
                    "detail": "Missing or incomplete dossier evidence.",
                    "checks": {"bom_present": False},
                    "missing_fields": ["dossier.bom"],
                }
            ],
        },
    )

    registry = tmp_path / "registry.json"
    registry.write_text(
        json.dumps({
            "task_families": [
                {
                    "id": "vented_plate",
                    "title": "Vented plate",
                    "tracks": ["blind"],
                    "dossier_required_categories": ["bom"],
                }
            ]
        }),
        encoding="utf-8",
    )

    payload = build_data.build_payload(results_dir, registry)
    track = payload["models"][0]["tracks"]["blind"]

    assert payload["task_families"][0]["dossier_required_categories"] == ["bom"]
    assert track["overall_mean"] == 4.0
    assert track["families"]["vented_plate"]["mean_score"] == 4.0
    assert track["families"]["vented_plate"]["dossier"]["mean_score"] == 0.0
    assert track["maker_handoff"]["categories"]["bom"] == {
        "mean_score": 0.0,
        "n_pass": 0,
        "n_fail": 1,
        "n_missing": 1,
    }


def test_site_summarizes_perception_trace_without_changing_geometry(tmp_path):
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    payload = {
        "benchmark_version": "0.1.0",
        "benchmark_profile": "core",
        "result_provenance": "community",
        "model_identifier": "vision-model",
        "results": [
            {
                "task_id": "vented_plate",
                "seed": 0,
                "track": "perception",
                "iterations": 3,
                "grade": {
                    "task_id": "vented_plate",
                    "track": "perception",
                    "score": 4,
                    "levels": [],
                },
                "perception_trace": [
                    {
                        "iteration": 1,
                        "compiled": True,
                        "bbox_mm": [10.0, 20.0, 3.0],
                        "warnings": ["thin wall"],
                        "artifacts": [
                            {
                                "path": "runs/vented_plate/view_iso.png",
                                "role": "render",
                                "format": "png",
                                "label": "iso",
                            },
                            {
                                "path": "runs/vented_plate/section_z.json",
                                "role": "section",
                                "format": "json",
                                "label": "section_z",
                                "plane_axis": "z",
                                "plane_offset_mm": 1.5,
                            },
                            {
                                "path": "runs/vented_plate/metrics.json",
                                "role": "metrics",
                                "format": "json",
                                "label": "mesh",
                            },
                        ],
                    },
                    {
                        "iteration": 2,
                        "compiled": False,
                        "warnings": ["compile failed", "top: render failed"],
                        "artifacts": [],
                    },
                ],
            }
        ],
    }
    (results_dir / "run.json").write_text(json.dumps(payload), encoding="utf-8")

    registry = tmp_path / "registry.json"
    registry.write_text(
        json.dumps({
            "task_families": [
                {
                    "id": "vented_plate",
                    "title": "Vented plate",
                    "tracks": ["perception"],
                }
            ]
        }),
        encoding="utf-8",
    )

    site_payload = build_data.build_payload(results_dir, registry)
    track = site_payload["models"][0]["tracks"]["perception"]
    family = track["families"]["vented_plate"]

    assert track["overall_mean"] == 4.0
    assert family["mean_score"] == 4.0
    assert family["perception"] == {
        "n_perception_observations": 2,
        "n_render_artifacts": 1,
        "n_section_artifacts": 1,
        "n_compiled_observations": 1,
        "warning_count": 3,
        "mean_iterations": 3.0,
    }
    assert track["perception"]["n_families"] == 1
    assert track["perception"]["n_perception_observations"] == 2
    assert track["perception"]["n_section_artifacts"] == 1


def test_site_summarizes_structured_telemetry_without_zero_filling_unknowns(tmp_path):
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(
        results_dir / "measured.json",
        "telemetry-model",
        None,
        4,
        row_fields={
            "usage": {
                "schema_version": "0.1",
                "source": "measured",
                "provider": "openai",
                "model": "gpt-5.5",
                "input_tokens": 100,
                "output_tokens": 50,
                "cached_input_tokens": 10,
                "total_tokens": 150,
            },
            "cost": {
                "schema_version": "0.1",
                "source": "estimated",
                "pricing_ref": "pricing/openai-2026-06-02.json#gpt-5.5",
                "currency": "USD",
                "total_cost_usd": 0.002,
            },
            "runtime": {
                "schema_version": "0.1",
                "wall_time_s": 10.0,
                "agent_call_count": 1,
                "retry_count": 0,
            },
        },
    )
    _write_run(
        results_dir / "opaque.json",
        "telemetry-model",
        None,
        2,
        row_fields={
            "usage": {
                "schema_version": "0.1",
                "source": "subscription_opaque",
                "provider": "openai",
                "model": "gpt-5.5",
            },
            "runtime": {
                "schema_version": "0.1",
                "wall_time_s": 20.0,
                "agent_call_count": 1,
            },
        },
    )
    _write_run(results_dir / "legacy_unknown.json", "telemetry-model", None, 3)

    registry = tmp_path / "registry.json"
    registry.write_text(
        json.dumps({
            "task_families": [
                {
                    "id": "vented_plate",
                    "title": "Vented plate",
                    "tracks": ["blind"],
                }
            ]
        }),
        encoding="utf-8",
    )

    payload = build_data.build_payload(results_dir, registry)
    track = payload["models"][0]["tracks"]["blind"]

    assert track["overall_mean"] == 3.0
    assert track["mean_cost_usd"] == 0.002
    assert track["total_cost_usd"] == 0.002
    assert track["mean_wall_time_s"] == 15.0
    assert track["total_wall_time_s"] == 30.0
    assert track["usage_reporting"] == {
        "n_measured": 1,
        "n_estimated": 0,
        "n_not_reported": 1,
        "n_subscription_opaque": 1,
    }
    assert track["token_usage"]["total_tokens"] == 150
    assert track["token_usage"]["mean_total_tokens"] == 150.0
    # No local-log rows here: the usage_reporting shape stays exactly the
    # pre-#102 four keys (additive local-log key only appears when present).
    assert "n_local_log" not in track["usage_reporting"]
    assert "local_log_token_usage" not in track
    assert "mean_api_equivalent_usd" not in track


def test_site_keeps_local_log_tokens_and_api_equivalent_distinct_from_billed(tmp_path):
    """local_log tokens and api_equivalent cost are surfaced separately, never as
    authoritative measured tokens or actual billed cost."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(
        results_dir / "local_log.json",
        "subscription-model",
        None,
        3,
        row_fields={
            "usage": {
                "schema_version": "0.1",
                "source": "local_log",
                "provider": "anthropic",
                "model": "claude-haiku-4-5",
                "input_tokens": 800,
                "output_tokens": 200,
                "total_tokens": 1000,
                "estimated": True,
                "measurement_authority": "local_log",
                "measurement_tool": "ccusage",
            },
            "cost": {
                "schema_version": "0.1",
                "source": "not_available",
                "pricing_ref": "pricing/anthropic-2026-06-02.json#claude-haiku-4-5",
                "api_equivalent_usd": 0.0123,
            },
        },
    )
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    track = build_data.build_payload(results_dir, registry)["models"][0]["tracks"]["blind"]

    # Counted as local-log, not as measured.
    assert track["usage_reporting"]["n_local_log"] == 1
    assert track["usage_reporting"]["n_measured"] == 0
    # Local-log tokens live in their own summary; the authoritative measured
    # token summary stays empty (no measured rows).
    assert track["local_log_token_usage"]["total_tokens"] == 1000
    assert track["local_log_token_usage"]["mean_total_tokens"] == 1000.0
    assert track["token_usage"]["total_tokens"] is None
    # API-equivalent is surfaced separately and never enters actual cost.
    assert track["mean_api_equivalent_usd"] == 0.0123
    assert track["mean_cost_usd"] is None
    assert track["total_cost_usd"] is None
    # Score is untouched by telemetry.
    assert track["overall_mean"] == 3.0


def test_site_builds_efficiency_summary_with_attempts_and_authority(tmp_path):
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(
        results_dir / "measured.json",
        "efficiency-model",
        None,
        4,
        row_fields={
            "usage": {
                "schema_version": "0.1",
                "source": "measured",
                "total_tokens": 150,
            },
            "cost": {
                "schema_version": "0.1",
                "source": "estimated",
                "total_cost_usd": 0.002,
            },
            "runtime": {
                "schema_version": "0.1",
                "wall_time_s": 10.0,
                "agent_call_count": 1,
                "retry_count": 0,
            },
        },
        agent_identifier="codex_cli",
    )
    _write_run(
        results_dir / "opaque.json",
        "efficiency-model",
        None,
        2,
        row_fields={
            "usage": {"schema_version": "0.1", "source": "subscription_opaque"},
            "runtime": {
                "schema_version": "0.1",
                "wall_time_s": 20.0,
                "agent_call_count": 3,
                "retry_count": 1,
            },
        },
        agent_identifier="codex_cli",
    )
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    track = build_data.build_payload(results_dir, registry)["models"][0]["tracks"]["blind"]
    efficiency = track["efficiency"]

    assert track["overall_mean"] == 3.0
    assert track["mean_agent_call_count"] == 2.0
    assert track["mean_retry_count"] == 0.5
    assert efficiency["score_mean"] == 3.0
    assert efficiency["agent_identifier"] == "codex_cli"
    assert efficiency["metrics"]["time"] == {
        "value": 15.0,
        "source": "runtime.wall_time_s",
        "estimated": False,
        "available": True,
    }
    assert efficiency["metrics"]["attempts"]["value"] == 2.0
    assert efficiency["metrics"]["cost"] == {
        "value": 0.002,
        "source": "actual_cost",
        "estimated": False,
        "available": True,
    }
    assert efficiency["metrics"]["tokens"] == {
        "value": 150.0,
        "source": "measured_tokens",
        "estimated": False,
        "available": True,
    }
    assert efficiency["normalized"]["score_per_dollar"] == {
        "value": 1500.0,
        "source": "actual_cost",
        "estimated": False,
        "available": True,
        "denominator": 0.002,
    }
    assert efficiency["normalized"]["score_per_million_tokens"] == {
        "value": 20000.0,
        "source": "measured_tokens",
        "estimated": False,
        "available": True,
        "denominator": 150.0,
    }


def test_site_efficiency_summary_never_turns_missing_telemetry_into_zero(tmp_path):
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(results_dir / "plain.json", "plain-model", None, 3)
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    track = build_data.build_payload(results_dir, registry)["models"][0]["tracks"]["blind"]
    metrics = track["efficiency"]["metrics"]

    for key in ("time", "cost", "tokens", "attempts"):
        assert metrics[key]["value"] is None
        assert metrics[key]["available"] is False
        assert metrics[key]["source"] is None
    normalized = track["efficiency"]["normalized"]
    for key in ("score_per_dollar", "score_per_million_tokens"):
        assert normalized[key]["value"] is None
        assert normalized[key]["available"] is False
        assert normalized[key]["source"] is None


def test_site_efficiency_summary_labels_local_log_and_api_equivalent_estimates(tmp_path):
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(
        results_dir / "local_log.json",
        "subscription-model",
        None,
        3,
        row_fields={
            "usage": {
                "schema_version": "0.1",
                "source": "local_log",
                "total_tokens": 1000,
                "estimated": True,
                "measurement_authority": "local_log",
            },
            "cost": {
                "schema_version": "0.1",
                "source": "not_available",
                "api_equivalent_usd": 0.0123,
            },
        },
    )
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    efficiency = build_data.build_payload(results_dir, registry)["models"][0]["tracks"][
        "blind"
    ]["efficiency"]

    assert efficiency["metrics"]["tokens"] == {
        "value": 1000.0,
        "source": "local_log_tokens",
        "estimated": True,
        "available": True,
    }
    assert efficiency["metrics"]["cost"] == {
        "value": 0.0123,
        "source": "api_equivalent_estimate",
        "estimated": True,
        "available": True,
    }
    assert efficiency["normalized"]["score_per_dollar"] == {
        "value": 243.9,
        "source": "api_equivalent_estimate",
        "estimated": True,
        "available": True,
        "denominator": 0.0123,
    }
    assert efficiency["normalized"]["score_per_million_tokens"] == {
        "value": 3000.0,
        "source": "local_log_tokens",
        "estimated": True,
        "available": True,
        "denominator": 1000.0,
    }


def test_site_omits_self_verification_when_absent(tmp_path):
    """A bundle with no agent self-checks adds no self_verification keys (byte-stable)."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(results_dir / "plain.json", "plain-model", None, 4)
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    track = build_data.build_payload(results_dir, registry)["models"][0]["tracks"]["blind"]
    assert "self_verification" not in track
    assert "self_verification" not in track["families"]["vented_plate"]


def test_site_summarizes_agent_self_verification_when_present(tmp_path):
    """Self-checks are summarized per cell + track as an audit signal, not a score."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(
        results_dir / "sv.json",
        "verifier-model",
        None,
        4,
        row_fields={
            "dossier": {
                "schema_version": "0.1",
                "task_id": "vented_plate",
                "seed": 0,
                "fabrication_domain": "fdm_3dp",
                "verification": {
                    "generated_by_agent": True,
                    "self_checks": [
                        {"category": "compile_build", "passed": True},
                        {"category": "collision_interference", "passed": False},
                        {"category": "compile_build", "passed": True},
                    ],
                },
            }
        },
    )
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    payload = build_data.build_payload(results_dir, registry)
    track = payload["models"][0]["tracks"]["blind"]
    cell = track["families"]["vented_plate"]

    assert cell["self_verification"] == {
        "n_checks": 3,
        "n_passed": 2,
        "by_category": {
            "collision_interference": {"n": 1, "n_passed": 0},
            "compile_build": {"n": 2, "n_passed": 2},
        },
    }
    assert track["self_verification"]["n_families"] == 1
    assert track["self_verification"]["n_checks"] == 3
    assert track["self_verification"]["n_passed"] == 2
    # Self-verification is an audit signal only — the geometry score is unaffected.
    assert track["overall_mean"] == 4.0


# ---- versioned archived leaderboards (#13) ---------------------------------

def test_archive_version_slug_is_filesystem_safe():
    assert build_data.archive_version_slug("0.1.0") == "0.1.0"
    assert build_data.archive_version_slug("1.0 RC2") == "1.0-rc2"
    assert build_data.archive_version_slug(None) == "unversioned"
    assert build_data.archive_version_slug("///") == "unversioned"


def test_write_archive_snapshots_current_version_and_keeps_leaderboard_default(tmp_path):
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(results_dir / "a.json", "alpha", None, 4)
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    payload = build_data.build_payload(results_dir, registry)
    archive_dir = tmp_path / "archive"
    entry = build_data.write_archive(payload, archive_dir)

    assert entry["benchmark_version"] == "0.1.0"
    snapshot = json.loads((archive_dir / "0.1.0.json").read_text(encoding="utf-8"))
    # The snapshot is a faithful copy apart from its self-describing markers.
    assert snapshot["archived_benchmark_version"] == "0.1.0"
    assert snapshot["models"] == payload["models"]
    assert "archived" in snapshot["_generated"].lower()
    assert "snapshot" in snapshot["_generated"].lower()

    index = json.loads((archive_dir / "index.json").read_text(encoding="utf-8"))
    assert index["latest"] == "0.1.0"
    assert [v["benchmark_version"] for v in index["versions"]] == ["0.1.0"]
    assert index["versions"][0]["path"] == "archive/0.1.0.json"
    assert index["versions"][0]["n_models"] == len(payload["models"])


def test_write_archive_is_deterministic_for_fixed_inputs(tmp_path):
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(results_dir / "a.json", "alpha", None, 4)
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    payload = build_data.build_payload(results_dir, registry)
    archive_dir = tmp_path / "archive"
    build_data.write_archive(payload, archive_dir)
    first_snapshot = (archive_dir / "0.1.0.json").read_text(encoding="utf-8")
    first_index = (archive_dir / "index.json").read_text(encoding="utf-8")
    build_data.write_archive(payload, archive_dir)
    assert (archive_dir / "0.1.0.json").read_text(encoding="utf-8") == first_snapshot
    assert (archive_dir / "index.json").read_text(encoding="utf-8") == first_index


def test_write_archive_preserves_other_versions_on_rebuild(tmp_path):
    """Bumping benchmark_version must not drop older archived snapshots."""
    archive_dir = tmp_path / "archive"
    old = {
        "benchmark_version": "0.1.0",
        "tracks": ["blind"],
        "task_families": [{"id": "vented_plate"}],
        "models": [],
        "headline": "old board",
    }
    new = dict(old, benchmark_version="0.2.0", headline="new board")

    build_data.write_archive(old, archive_dir)
    build_data.write_archive(new, archive_dir)

    assert (archive_dir / "0.1.0.json").exists()
    assert (archive_dir / "0.2.0.json").exists()
    index = json.loads((archive_dir / "index.json").read_text(encoding="utf-8"))
    # Newest-first ordering, both versions retained, latest points at the newest.
    assert [v["benchmark_version"] for v in index["versions"]] == ["0.2.0", "0.1.0"]
    assert index["latest"] == "0.2.0"


def test_write_archive_noop_without_version(tmp_path):
    archive_dir = tmp_path / "archive"
    assert build_data.write_archive({"benchmark_version": None}, archive_dir) is None
    assert not archive_dir.exists()


# ---- #10 detail pages -------------------------------------------------------

def _detail_registry(path):
    """A fuller registry exercising the detail-page metadata fields."""
    path.write_text(
        json.dumps({
            "task_families": [
                {
                    "id": "vented_plate",
                    "title": "Lightened mounting plate",
                    "domain": "3d_print_geometry",
                    "pack": "core-3d-print",
                    "tier": 1,
                    "tracks": ["blind"],
                    "summary": "Exact-dimension lightened plate.",
                    "capability_axes": ["spatial_geometry"],
                    "graded_categories": ["structural", "geometric", "physics", "dfm"],
                }
            ],
            "capability_axes": [
                {"id": "spatial_geometry", "title": "Spatial Geometry",
                 "task_family_ids": ["vented_plate"], "graded_categories": ["geometric"]}
            ],
        }),
        encoding="utf-8",
    )


def test_site_adds_seed_scores_values_only(tmp_path):
    """Per-seed scores are surfaced as values only — no seed integers can leak."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_multi_seed_run(results_dir / "run.json", "seedy", [4, 3, 2], infra_seeds=1)
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    cell = build_data.build_payload(results_dir, registry)[
        "models"][0]["tracks"]["blind"]["families"]["vented_plate"]
    assert cell["seed_scores"] == [build_data._round(s) for s in (4, 3, 2)]
    assert len(cell["seed_scores"]) == cell["n_seeds"] == 3
    # The infra seed contributes to n_infra, never to the surfaced score list.
    assert cell["n_infra"] == 1


def test_site_infra_only_cell_has_empty_seed_scores(tmp_path):
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_multi_seed_run(results_dir / "run.json", "all-infra", [], infra_seeds=2)
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    cell = build_data.build_payload(results_dir, registry)[
        "models"][0]["tracks"]["blind"]["families"]["vented_plate"]
    assert cell["seed_scores"] == []
    assert cell["mean_score"] is None


def test_write_entity_pages_emits_task_html_and_entity_json(tmp_path):
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_multi_seed_run(results_dir / "run.json", "share-model", [4, 4, 3])
    registry = tmp_path / "registry.json"
    _detail_registry(registry)

    payload = build_data.build_payload(results_dir, registry)
    site = tmp_path / "site"
    build_data.write_entity_pages(
        payload,
        task_pages_dir=site / "tasks",
        data_models_dir=site / "data" / "models",
        data_tasks_dir=site / "data" / "tasks",
        site_base_url="https://example.test/makerbench",
    )

    task_html = (site / "tasks" / "vented_plate" / "index.html").read_text(encoding="utf-8")
    assert "Lightened mounting plate" in task_html
    assert "Grading ladder" in task_html
    assert "tasks/vented_plate/task.md" in task_html  # link to the public brief
    assert "stylesheet" in task_html and "../../assets/app.css" in task_html

    slug = "share-model-default-community"
    model_json = (site / "data" / "models" / f"{slug}.json").read_text(encoding="utf-8")
    task_json = (site / "data" / "tasks" / "vented_plate.json").read_text(encoding="utf-8")
    # Per-entity JSON must never carry raw seed integers or oracle content.
    assert '"seed":' not in model_json and '"seed":' not in task_json
    assert "oracle.scad" not in model_json and "oracle.scad" not in task_json
    model_payload = json.loads(model_json)
    assert model_payload["model"]["badge_slug"] == slug
    task_payload = json.loads(task_json)
    assert task_payload["task"]["id"] == "vented_plate"
    assert task_payload["models"][0]["blind"]["seed_scores"] == [4.0, 4.0, 3.0]


def test_entity_pages_are_deterministic_for_fixed_inputs(tmp_path):
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_multi_seed_run(results_dir / "run.json", "stable", [4, 3])
    registry = tmp_path / "registry.json"
    _detail_registry(registry)
    payload = build_data.build_payload(results_dir, registry)

    def _run(dirname):
        out = tmp_path / dirname
        build_data.write_entity_pages(
            payload,
            task_pages_dir=out / "tasks",
            data_models_dir=out / "data" / "models",
            data_tasks_dir=out / "data" / "tasks",
            site_base_url="https://example.test/makerbench",
        )
        return out

    a, b = _run("a"), _run("b")
    for rel in ("tasks/vented_plate/index.html",
                "data/models/stable-default-community.json",
                "data/tasks/vented_plate.json"):
        assert (a / rel).read_text(encoding="utf-8") == (b / rel).read_text(encoding="utf-8")


def test_model_page_is_populated_with_meta_and_no_refresh(tmp_path):
    """The model page is a real detail page now, not a meta-refresh redirect."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_multi_seed_run(results_dir / "run.json", "share-model", [4, 4, 3])
    registry = tmp_path / "registry.json"
    _detail_registry(registry)

    payload = build_data.build_payload(results_dir, registry)
    build_data.write_adoption_artifacts(
        payload,
        badge_dir=tmp_path / "site" / "data" / "badges",
        og_dir=tmp_path / "site" / "assets" / "og",
        model_pages_dir=tmp_path / "site" / "models",
        site_base_url="https://example.test/makerbench",
    )
    slug = "share-model-default-community"
    page = (tmp_path / "site" / "models" / slug / "index.html").read_text(encoding="utf-8")
    assert 'property="og:image"' in page          # OG metadata preserved
    assert 'http-equiv="refresh"' not in page      # redirect shell is gone
    assert "../../assets/app.css" in page          # shares the leaderboard stylesheet
    assert "Per-seed scores" in page               # populated detail content
    assert '"seed":' not in page                   # no raw seed integers


def test_site_ecosystem_section_is_data_driven_and_safe(tmp_path):
    """mb#170: the landing-page ecosystem section is emitted from a single
    source of truth, the harness hub carries LIVE registry/result counts, and
    only confirmed public resources are exposed (no private identities or contents)."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_multi_seed_run(results_dir / "vp.json", "real-model", [4, 4, 4], task_id="vented_plate")
    _write_run(results_dir / "ctrl.json", "baseline-v0", None, 4)
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps({"task_families": [
        {"id": "vented_plate", "title": "Vented plate", "domain": "3d-print", "tracks": ["blind"]},
        {"id": "laser_tab_slot_panel", "title": "Laser", "domain": "laser", "tracks": ["blind"]},
    ]}), encoding="utf-8")

    eco = build_data.build_payload(results_dir, registry)["ecosystem"]
    assert eco["intro"]

    # Every node is link-bearing with a one-liner (acceptance: accurate links).
    for node in eco["nodes"]:
        assert node["url"].startswith("https://")
        assert node["blurb"] and node["role"]
        assert node["kind"] in {"harness", "integrity", "satellite", "surface"}

    # Exactly one harness hub, enriched with live counts from registry + results.
    hubs = [n for n in eco["nodes"] if n["kind"] == "harness"]
    assert len(hubs) == 1
    stats = {s["label"]: s["value"] for s in hubs[0]["stats"]}
    assert stats["task families"] == 2          # both registry families
    assert stats["domains"] == 2                 # 3d-print + laser
    assert stats["models graded"] == 1           # control row excluded from the count

    assert len(eco["nodes"]) == 2
    assert all(n["private"] is False for n in eco["nodes"])
    assert {n["url"] for n in eco["nodes"]} == set(eco["public_targets"])
    forbidden = {"seeds", "seed", "oracle", "oracles", "gold", "solution", "solutions"}
    for node in eco["nodes"]:
        assert not (set(node.keys()) & forbidden)


# --- roadmap & status / about-cite (mb#185) -------------------------------

ROADMAP_REGISTRY = {
    "benchmark_version": "0.1.0",
    "benchmark_profile": "core",
    "scoring_categories": ["structural", "geometric", "dfm"],
    "capability_axes": [
        {"id": "spatial_geometry", "title": "Spatial Geometry", "task_families": ["vented_plate"]},
    ],
    "task_families": [
        {"id": "vented_plate", "title": "Vented plate", "tracks": ["blind"]},
    ],
    "task_packs": [
        {
            "id": "core-3d-print",
            "title": "Core 3D Print",
            "status": "alpha",
            "profile": "core",
            "summary": "Printable geometry.",
            "task_families": ["vented_plate"],
        },
        {
            "id": "instrument-acoustics",
            "title": "Instrument Acoustics",
            "status": "planned",
            "profile": "instrument-acoustics",
            "summary": "Resonator volume.",
            "task_families": [],
        },
    ],
    "roadmap": [
        "tier_3: native laser / 2D-vector DXF/SVG nesting and kerf checks",
        "casting and robotics packs",
    ],
}


def test_site_emits_data_driven_roadmap_and_status(tmp_path):
    """The roadmap block derives live/planned packs and counts from registry.json."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_multi_seed_run(results_dir / "vp.json", "m", [4], task_id="vented_plate")
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps(ROADMAP_REGISTRY), encoding="utf-8")

    payload = build_data.build_payload(results_dir, registry)
    assert payload["benchmark_profile"] == "core"
    roadmap = payload["roadmap"]
    status = roadmap["status"]
    assert status["benchmark_version"] == "0.1.0"
    assert status["benchmark_profile"] == "core"
    assert status["n_task_families"] == 1
    assert status["n_packs"] == 2
    assert status["n_packs_live"] == 1
    assert status["n_capability_axes"] == 1
    assert status["n_scoring_categories"] == 3

    packs = {pack["id"]: pack for pack in roadmap["packs"]}
    assert packs["core-3d-print"]["live"] is True
    assert packs["core-3d-print"]["n_families"] == 1
    assert packs["instrument-acoustics"]["live"] is False
    assert packs["instrument-acoustics"]["n_families"] == 0
    assert roadmap["packs"][0]["live"] is True
    assert roadmap["packs"][-1]["live"] is False

    assert roadmap["horizon"][0]["tier"] == 3
    assert "native laser" in roadmap["horizon"][0]["text"]
    assert roadmap["horizon"][1]["tier"] is None
    assert roadmap["phases"]
    assert roadmap["design_doc"] == "docs/DESIGN.md"


def test_site_citation_parses_real_cff():
    """The citation block reflects the repo's actual CITATION.cff metadata."""
    citation = build_data.build_citation(build_data.parse_citation_cff(ROOT / "CITATION.cff"))
    # The citation names the package release it describes.
    package = re.search(r'^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text(encoding="utf-8"), re.M)[1]
    assert citation["version"] == package
    assert citation["license"] == "Apache-2.0"
    assert citation["year"] == "2026"
    assert citation["authors"] == ["Koop, Tony"]
    assert "makerbench-hwe" in citation["url"]
    assert "MakerBench" in citation["title"]
    assert "@software{makerbench_hwe" in citation["bibtex"]
    assert "Koop, Tony" in citation["apa"]
    assert f"(Version {package})" in citation["apa"]
    assert citation["abstract"].startswith("MakerBench is an agentic benchmark")


def test_site_citation_handles_missing_cff():
    """A missing CITATION.cff yields safe defaults, never a crash."""
    assert build_data.parse_citation_cff(ROOT / "does-not-exist.cff") == {}
    citation = build_data.build_citation({})
    assert citation["authors"] == ["MakerBench contributors"]
    assert citation["bibtex"].startswith("@software{makerbench_hwe")


def test_sitemap_present_and_referenced_by_robots():
    """A sitemap exists and robots.txt advertises it for discoverability."""
    sitemap = (ROOT / "site" / "sitemap.xml").read_text(encoding="utf-8")
    assert "tonykoop.github.io/makerbench-hwe/" in sitemap
    assert "tonykoop.github.io/makerbench-hwe/run-library.html" in sitemap
    robots = (ROOT / "site" / "robots.txt").read_text(encoding="utf-8")
    assert "Sitemap: https://tonykoop.github.io/makerbench-hwe/sitemap.xml" in robots


def test_landing_nav_and_footer_expose_required_surfaces():
    """The #174 front door links every major surface without placeholder hrefs."""
    html = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
    parser = _AnchorAndIdParser()
    parser.feed(html)

    anchors = {a["text"]: a["href"] for a in parser.anchors}
    required = {
        "Leaderboard": "leaderboard.html",
        "Charts": "charts.html",
        "Domains & tasks": "domains.html",
        "Ecosystem": "https://github.com/tonykoop/makerbench-hwe#readme",
        "Tracks & leagues": "https://github.com/tonykoop/makerbench-hwe/blob/main/docs/WORKFLOW_TRACK.md",
        "Opportunity Matrix": "opportunity-matrix.html",
        "Inspect a Run": "inspect.html",
        "Run library": "run-library.html",
        "Badges": "https://github.com/tonykoop/makerbench-hwe/blob/main/docs/HII_BADGES.md",
        "Blog / Findings": "blog/",
        "Docs": "https://github.com/tonykoop/makerbench-hwe/tree/main/docs",
        "Roadmap": "#roadmap",
        "GitHub": "https://github.com/tonykoop/makerbench-hwe",
        "HF Space": "https://huggingface.co/spaces/tonykoop/makerbench-hwe",
    }
    for label, href in required.items():
        assert anchors.get(label) == href

    hrefs = [a["href"] for a in parser.anchors]
    assert "https://github.com/" not in hrefs
    assert all(href for href in hrefs)
    missing_anchors = sorted(
        href[1:] for href in hrefs
        if href.startswith("#") and href[1:] not in parser.ids
    )
    assert missing_anchors == []


def test_front_door_links_live_run_library_surface():
    """The #121 site-map link is a live page, not a tracking-issue placeholder."""
    index = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
    run_library = (ROOT / "site" / "run-library.html").read_text(encoding="utf-8")

    assert 'href="run-library.html">Run library</a>' in index
    assert "Run library <span class=\"soon\">soon</span>" not in index
    assert "data/run-library.json" in run_library
    assert 'src="assets/run-library.js"' in run_library
# --- explorer.html v2 context (mb#165) ------------------------------------

def _explorer_inputs():
    """Minimal public inputs for the explorer context builder."""
    payload = {
        "benchmark_version": "0.1.0",
        "models": [
            {
                "identifier": "demo-model", "reasoning_level": "high",
                "league": "autonomous", "is_control": False,
                "tracks": {"blind": {
                    "has_data": True, "overall_mean": 3.2, "n_families_scored": 5,
                    "mean_wall_time_s": 120.0, "mean_cost_usd": None,
                    "token_usage": {"mean_total_tokens": 4000},
                }},
            },
            {"identifier": "ctrl", "is_control": True, "tracks": {}},
        ],
    }
    registry = {"capability_axes": [
        {"id": "spatial_geometry", "title": "Spatial Geometry",
         "summary": "s", "scoring_categories": ["structural"],
         "task_families": ["vented_plate"]},
    ]}
    opp = {
        "axes": {"model": [{"id": "claude-opus", "label": "Claude Opus"}],
                 "cad": [{"id": "openscad", "label": "OpenSCAD"}],
                 "plugin": [{"id": "none", "label": "code-first"}], "domain": []},
        "counts": {"coordinates": 1, "proven": 0, "vacancies": 1},
        "weights": {"capability": 0.4},
        "with_domain": False,
        "top_vacancies": [{"model": "claude-opus", "cad": "openscad",
                           "plugin": "none", "potential_score": 0.88}],
        "top_proven": [],
        "coordinates": [{"model": "claude-opus", "cad": "openscad",
                         "plugin": "none", "domain": None, "score": 0.88,
                         "is_vacancy": True, "n_runs": 0}],
    }
    meshes = {"meshes": [{
        "task_id": "enclosure_fastened", "model_identifier": "demo-model",
        "reasoning_level": "high", "track": "perception", "seed": 1, "score": 4,
        "mesh": "assets/meshes/enclosure_fastened.stl", "face_count": 2712,
        "quality": {"mass_g": 34.5}, "source_sha256": "abc",
    }]}
    return payload, registry, opp, meshes


def test_explorer_context_is_data_driven_and_scaffold_aware():
    payload, registry, opp, meshes = _explorer_inputs()
    ctx = build_data.build_explorer_context(payload, registry, opp, meshes)

    assert ctx["schema"] == build_data.EXPLORER_SCHEMA
    assert ctx["active_context"] == "makerbench"
    ids = [c["id"] for c in ctx["contexts"]]
    assert ids == ["makerbench", "instrument", "studiopipeline", "wrfcoin"]

    mb = ctx["contexts"][0]
    assert mb["scaffold"] is False
    dm = mb["data_matrix"]
    # Live data wired from the public inputs.
    assert [t["identifier"] for t in dm["telemetry"]] == ["demo-model"]  # control excluded
    assert dm["assets"][0]["task_id"] == "enclosure_fastened"
    assert dm["coordinates"]["counts"]["coordinates"] == 1
    assert mb["parametric_engine"]["feature_tree"][0]["id"] == "spatial_geometry"
    # Pending slots stay null — never invented.
    assert mb["parametric_engine"]["arbor_log"] is None
    assert mb["parametric_engine"]["render_diff"] is None

    # Cross-repo contexts ship as declarative scaffolds with no live assets.
    for scaffold in ctx["contexts"][1:]:
        assert scaffold["scaffold"] is True
        assert "data_matrix" not in scaffold
        assert scaffold["viewport"]["layers"]


def test_explorer_context_degrades_without_optional_inputs():
    """Absent opportunity matrix / mesh manifest must not break the build."""
    payload, registry, _, _ = _explorer_inputs()
    ctx = build_data.build_explorer_context(payload, registry, {}, {})
    dm = ctx["contexts"][0]["data_matrix"]
    assert dm["assets"] == []
    assert dm["coordinates"] == {}
    assert [t["identifier"] for t in dm["telemetry"]] == ["demo-model"]
def test_site_builds_data_driven_hero_stats(tmp_path):
    """The hero stat strip (issue #168) is derived from the same model rows that
    feed the leaderboard — never hardcoded — so the front page can't drift. It
    reports model count, family count, the hardest-tier (Level 4 / DFM) pass rate
    over blind runs, the top blind score, and the blind→perception lift."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    # Model A aces both tracks; Model B is weak blind but self-corrects to 4 with
    # perception. Reference rows must not count toward the hero figures.
    _write_multi_seed_run(results_dir / "a_blind.json", "model-a", [4, 4], track="blind")
    _write_multi_seed_run(results_dir / "a_perc.json", "model-a", [4, 4], track="perception")
    _write_multi_seed_run(results_dir / "b_blind.json", "model-b", [2, 2], track="blind")
    _write_multi_seed_run(results_dir / "b_perc.json", "model-b", [4, 4], track="perception")
    _write_multi_seed_run(results_dir / "ctrl.json", "baseline-v0", [4, 4], track="blind")

    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    payload = build_data.build_payload(results_dir, registry)
    hero = payload["hero_stats"]
    by_key = {s["key"]: s for s in hero["stats"]}

    # Two real models counted; the deterministic control is excluded.
    assert by_key["models"]["value"] == 2
    assert by_key["families"]["value"] == 1

    # Hardest-tier pass: 2 of A's 4 blind seeds hit Level 4 (B's 4 do not) → 50%.
    assert by_key["dfm_pass_rate"]["value"] == 0.5
    assert by_key["dfm_pass_rate"]["display"] == "50%"

    # A single-family fixture provides no overall ranked leader.
    assert by_key["top_score"]["value"] is None
    assert by_key["top_score"]["detail"] == "No model meets the coverage minimum"

    # Blind→perception lift averaged per model: A +0.0, B +2.0 → +1.00.
    assert by_key["perception_lift"]["value"] == 1.0
    assert by_key["perception_lift"]["display"] == "+1.00"


def test_site_hero_stats_present_without_perception(tmp_path):
    """With no perception runs, the lift stat degrades to an em-dash rather than
    fabricating a number, and the rest of the strip still populates."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_multi_seed_run(results_dir / "blind.json", "model-a", [3, 3], track="blind")

    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    payload = build_data.build_payload(results_dir, registry)
    by_key = {s["key"]: s for s in payload["hero_stats"]["stats"]}
    assert by_key["perception_lift"]["display"] == "—"
    assert by_key["perception_lift"]["value"] is None
    assert by_key["models"]["value"] == 1


def test_track_explainer_lists_every_track_with_links(tmp_path):
    """The tracks/leagues explainer (mb#171) surfaces every arena (Blender has its own track, never blended), each with a
    tagline + deep links, and carries the never-cross-rank guardrail line."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(results_dir / "model.json", "real-model", "high", 4)
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    explainer = build_data.build_payload(results_dir, registry)["track_explainer"]
    ids = [track["id"] for track in explainer["tracks"]]
    assert ids == ["autonomous", "workflows", "blender-freeform", "physical_verification", "moonshot"]
    assert "cross-rank" in explainer["guardrail"]
    for track in explainer["tracks"]:
        assert track["tagline"] and track["variable"] and track["detail"]
        assert track["highlights"]
        assert track["board"]["href"] and track["board"]["label"]
        # Every track deep-links to at least one doc/issue surface.
        assert track["docs"] and all(doc["href"] for doc in track["docs"])


def test_track_explainer_status_is_derived_from_real_league_rows(tmp_path):
    """A track that maps onto a data league only reads `live` once real competitor
    rows back it; autonomous goes live off a single run, workflows stays upcoming
    until an assisted-workflow row exists. Roadmap tracks stay statically upcoming."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(results_dir / "model.json", "real-model", "high", 4)
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    by_id = {
        track["id"]: track
        for track in build_data.build_payload(results_dir, registry)["track_explainer"]["tracks"]
    }
    assert by_id["autonomous"]["status"] == "live"
    assert by_id["autonomous"]["row_count"] == 1
    # No assisted-workflow rows submitted yet → the league can't claim to be live.
    assert by_id["workflows"]["status"] == "upcoming"
    assert by_id["workflows"]["row_count"] == 0
    assert by_id["workflows"]["board"]["status"] == "planned"
    # Roadmap tracks with no data league are statically upcoming.
    assert by_id["physical_verification"]["status"] == "upcoming"
    assert by_id["physical_verification"]["board"]["status"] == "planned"
    assert by_id["moonshot"]["status"] == "upcoming"
    assert by_id["moonshot"]["board"]["status"] == "planned"


def test_track_explainer_workflow_board_goes_live_with_workflow_rows(tmp_path):
    """A workflow board is only marked available once an assisted-workflow row
    exists, keeping the front page from overclaiming an empty workflow league."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(
        results_dir / "workflow.json",
        "hybrid-stack",
        "high",
        3,
        run_fields={"harness_class": "assisted-workflow"},
    )
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    by_id = {
        track["id"]: track
        for track in build_data.build_payload(results_dir, registry)["track_explainer"]["tracks"]
    }
    assert by_id["workflows"]["status"] == "live"
    assert by_id["workflows"]["row_count"] == 1
    assert by_id["workflows"]["board"]["status"] == "available"
    assert by_id["autonomous"]["status"] == "upcoming"


def test_track_explainer_excludes_reference_rows_from_live_status(tmp_path):
    """A league backed only by reference rows (a deterministic control) is not
    `live` — live status tracks real competitor submissions, not calibration rows."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    # The only autonomous row is the deterministic control reference.
    _write_run(results_dir / "control.json", "baseline-v0", "high", 4)
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    payload = build_data.build_payload(results_dir, registry)
    autonomous = next(
        track for track in payload["track_explainer"]["tracks"] if track["id"] == "autonomous"
    )
    assert payload["models"][0]["is_control"] is True
    assert autonomous["row_count"] == 0
    assert autonomous["status"] == "upcoming"


_FINDINGS_INDEX_TEMPLATE = """<!doctype html><html><head>
  <meta name="robots" content="index, follow, noai, noimageai" />
  <script type="application/json" id="mb-findings">
  {{
    "section": {{"eyebrow": "Findings", "title": "What we've learned", "lede": "Lede."}},
    "findings": {findings_json}
  }}
  </script>
</head><body></body></html>
"""

_GALLERY_FIXTURE = {
    "version": "0.1.0",
    "examples": [
        {
            "id": "welded-lid-enclosure-01",
            "title": "Welded lid",
            "artifacts": [
                {"role": "render", "label": "iso render", "path": "assets/failure-gallery/placeholder.svg"}
            ],
        }
    ],
}


def _make_blog(tmp_path, findings, posts=("post-a.html",), gallery=_GALLERY_FIXTURE):
    blog_dir = tmp_path / "blog"
    blog_dir.mkdir()
    (blog_dir / "index.html").write_text(
        _FINDINGS_INDEX_TEMPLATE.format(findings_json=json.dumps(findings)),
        encoding="utf-8",
    )
    for post in posts:
        (blog_dir / post).write_text("<html></html>", encoding="utf-8")
    gallery_path = tmp_path / "failure_gallery.json"
    if gallery is not None:
        gallery_path.write_text(json.dumps(gallery), encoding="utf-8")
    return blog_dir, gallery_path


def test_build_findings_extracts_and_resolves_thumbnail(tmp_path):
    blog_dir, gallery_path = _make_blog(
        tmp_path,
        [{
            "key": "welded-assembly",
            "stat": "welded",
            "headline": "Welded bodies",
            "detail": "One fused solid.",
            "post": "post-a.html",
            "gallery_id": "welded-lid-enclosure-01",
        }],
    )
    out = build_data.build_findings(blog_dir, gallery_path)
    assert out["section"]["title"] == "What we've learned"
    (finding,) = out["findings"]
    assert finding["href"] == "blog/post-a.html"
    assert finding["thumb"]["src"] == "assets/failure-gallery/placeholder.svg"
    assert finding["thumb"]["gallery_id"] == "welded-lid-enclosure-01"
    assert finding["thumb"]["alt"]  # label carried through as alt text


def test_build_findings_anchor_builds_fragment_href(tmp_path):
    blog_dir, gallery_path = _make_blog(
        tmp_path,
        [{"key": "k", "headline": "H", "post": "post-a.html", "anchor": "sec"}],
    )
    out = build_data.build_findings(blog_dir, gallery_path)
    assert out["findings"][0]["href"] == "blog/post-a.html#sec"


def test_build_findings_thumbnail_optional(tmp_path):
    blog_dir, gallery_path = _make_blog(
        tmp_path,
        [{"key": "token-cost-gap", "headline": "Cost gap", "post": "post-a.html"}],
    )
    out = build_data.build_findings(blog_dir, gallery_path)
    assert "thumb" not in out["findings"][0]


def test_build_findings_none_without_frontmatter(tmp_path):
    blog_dir = tmp_path / "blog"
    blog_dir.mkdir()
    (blog_dir / "index.html").write_text("<html><head></head></html>", encoding="utf-8")
    assert build_data.build_findings(blog_dir, tmp_path / "missing.json") is None


def test_build_findings_none_without_blog_index(tmp_path):
    assert build_data.build_findings(tmp_path / "nope", tmp_path / "g.json") is None


def test_build_findings_rejects_missing_post(tmp_path):
    blog_dir, gallery_path = _make_blog(
        tmp_path,
        [{"key": "k", "headline": "H", "post": "does-not-exist.html"}],
    )
    with pytest.raises(ValueError, match="missing blog post"):
        build_data.build_findings(blog_dir, gallery_path)


def test_build_findings_rejects_unknown_gallery_id(tmp_path):
    blog_dir, gallery_path = _make_blog(
        tmp_path,
        [{"key": "k", "headline": "H", "post": "post-a.html", "gallery_id": "nope"}],
    )
    with pytest.raises(ValueError, match="unknown gallery_id"):
        build_data.build_findings(blog_dir, gallery_path)


def test_committed_findings_frontmatter_resolves_against_real_data():
    """The shipped blog front-matter must build and every link/thumb must resolve."""
    site = ROOT / "site"
    out = build_data.build_findings(site / "blog", site / "data" / "failure_gallery.json")
    assert out is not None and out["findings"]
    for finding in out["findings"]:
        assert (site / "blog" / finding["post"]).exists()
        assert finding["href"].startswith("blog/")
        if "thumb" in finding:
            assert finding["thumb"]["src"].startswith("assets/failure-gallery/")
            assert (site / finding["thumb"]["src"]).exists()


def _assert_repo_link_resolves(href):
    prefix = f"{build_data.REPO_URL}/"
    assert href.startswith(prefix)
    target = href[len(prefix):]
    if target.startswith("blob/main/"):
        local = ROOT / target.removeprefix("blob/main/")
        fragmentless = Path(str(local).split("#", 1)[0])
        assert fragmentless.exists(), href
    elif target.startswith("issues/"):
        assert target.removeprefix("issues/").isdigit(), href
    else:
        raise AssertionError(f"unexpected get-started link target: {href}")


def test_get_started_payload_has_all_install_paths_and_resolving_links():
    """The generated #173 hub data stays tied to real local docs/scripts."""
    generated = build_data.build_get_started(ROOT / "tasks" / "registry.json")
    committed = json.loads(
        (ROOT / "site" / "data" / "get_started.json").read_text(encoding="utf-8")
    )
    assert committed == generated

    assert generated["default_seeds"] == "0,1,2"
    assert generated["example_baseline_task"]
    assert generated["example_model_task"]
    paths = {path["id"]: path for path in generated["paths"]}
    assert set(paths) == {"cli", "pip", "docker", "hf", "contribute"}
    assert paths["cli"]["status"] == "available"
    assert paths["pip"]["status"] == "available"
    assert paths["docker"]["status"] == "available"
    assert paths["hf"]["status"] == "available"
    assert {"label": "Open the Space", "href": build_data.HF_SPACE_URL} in paths["hf"]["links"]
    assert paths["contribute"]["status"] == "available"

    for path in paths.values():
        assert path["links"], path["id"]
        for link in path["links"]:
            assert link["label"]
            if link["href"] == build_data.HF_SPACE_URL:
                continue  # the one sanctioned external link: the live public Space
            _assert_repo_link_resolves(link["href"])


def test_get_started_landing_page_keeps_copy_paste_hub_wired():
    """The committed page exposes every #173 path, status slot, links, and command."""
    html = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
    assert 'id="get-started"' in html
    assert 'aria-label="Get-started paths"' in html
    for path_id in ("cli", "pip", "docker", "hf", "contribute"):
        assert f'data-panel="{path_id}"' in html
        assert f'data-gs-status="{path_id}"' in html
        assert f'data-gs-links="{path_id}"' in html

    required_copy_blocks = [
        "pip install -r requirements.lock",
        'pip install --no-deps -e ".[dev]"',
        "makerbench reproduce-demo",
        "makerbench run --task enclosure_fastened",
        "makerbench run --task sheet_metal_bracket",
        "pip install makerbench-core",
        "makerbench-dfm-score candidate.step --json",
        "docker-compose up",
        "https://huggingface.co/spaces/tonykoop/makerbench-hwe",
        "from makerbench_logger import WorkflowLogger",
        "python site/build_data.py",
    ]
    for snippet in required_copy_blocks:
        assert snippet in html


def test_site_delta_dossier_viz_is_wired():
    """The Delta-Dossier front-end wiring must exist so the viz can't silently regress."""
    html = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
    assert 'id="delta-dossier"' in html
    assert 'id="delta-dossier-grid"' in html
    assert 'id="delta-dossier-empty"' in html

    app = (ROOT / "site" / "assets" / "app.js").read_text(encoding="utf-8")
    assert "function renderDeltaDossier" in app
    # Both the definition and the call site must be present.
    assert app.count("renderDeltaDossier(") >= 2
    assert "DATA.delta_dossier" in app


def test_blender_mcp_get_started_command_targets_real_stack():
    """The #93 copy-paste command must point at the cloneable compose stack."""
    html = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
    match = re.search(r"^cd makerbench-hwe/(?P<path>.+)$", html, re.MULTILINE)
    assert match, "landing page is missing the Blender MCP cd command"

    stack_path = ROOT / match.group("path")
    assert stack_path == ROOT / "examples" / "blender_mcp_stack"
    assert (stack_path / "docker-compose.yml").exists()
    assert (stack_path / "mcp_server").is_dir()
    assert (stack_path / "blender_addon").is_dir()
    assert (stack_path / "tasks" / "vented_plate_demo.py").exists()


# --- generated HTML page-tree + domains drift guard (#224) -------------------
def test_domains_json_is_a_guarded_top_level_output():
    """domains.json is build_data output and must be drift-checked (#224)."""
    assert "domains.json" in check_data_drift.GENERATED_TOP_LEVEL


# --- recipe_tag on model rows (mb#90 / mb#299) ------------------------------

_SAMPLE_WORKFLOW_ENV = {
    "orchestration": "Claude Code",
    "backbone_models": ["o3-mini"],
    "tooling": ["Blender MCP"],
    "hitl_tier": 1,
}


def test_site_autonomous_row_recipe_tag_is_autonomous_core(tmp_path):
    """A legacy autonomous row (no workflow_env anywhere) gets the sentinel tag."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(results_dir / "auto.json", "legacy-model", "high", 4)
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    row = build_data.build_payload(results_dir, registry)["models"][0]
    assert row["recipe_tag"] == "[Autonomous Core] (HITL-0)"


def test_site_workflow_row_recipe_tag_matches_workflow_env(tmp_path):
    """A row carrying a workflow_env surfaces the correct rendered recipe tag."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(
        results_dir / "wf.json",
        "workflow-model",
        "high",
        4,
        agent_identifier="claude_cli",
        row_fields={"workflow_env": _SAMPLE_WORKFLOW_ENV},
    )
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    row = build_data.build_payload(results_dir, registry)["models"][0]
    assert row["recipe_tag"] == "[Claude Code] + [o3-mini] + [Blender MCP] (HITL-1)"


def test_site_run_level_workflow_env_used_as_fallback(tmp_path):
    """When no row-level workflow_env exists, the run-level one provides the tag."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    # workflow_env on the run (not on the row) — compact-stack shorthand.
    _write_run(
        results_dir / "run_wenv.json",
        "stack-model",
        "high",
        3,
        agent_identifier="claude_cli",
        run_fields={"workflow_env": _SAMPLE_WORKFLOW_ENV},
    )
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    row = build_data.build_payload(results_dir, registry)["models"][0]
    assert row["recipe_tag"] == "[Claude Code] + [o3-mini] + [Blender MCP] (HITL-1)"


def test_site_recipe_tag_dominant_wins_across_rows(tmp_path):
    """When rows carry differing workflow_env objects the most-common tag wins."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()

    common_env = {
        "orchestration": "Claude Code",
        "backbone_models": ["o3-mini"],
        "tooling": ["Blender MCP"],
        "hitl_tier": 1,
    }
    rare_env = {
        "orchestration": "Codex CLI",
        "backbone_models": ["gpt-5.5"],
        "tooling": [],
        "hitl_tier": 2,
    }

    # Write three rows for the same model: 2× common_env, 1× rare_env.
    path = results_dir / "mixed.json"
    import json as _json  # already imported at module top but noqa in scope
    payload = {
        "benchmark_version": "0.1.0",
        "benchmark_profile": "core",
        "result_provenance": "community",
        "model_identifier": "multi-env-model",
        "reasoning_level": "high",
        "agent_identifier": "claude_cli",
        "results": [
            {
                "task_id": "vented_plate",
                "seed": 0,
                "track": "blind",
                "workflow_env": common_env,
                "grade": {"task_id": "vented_plate", "track": "blind", "score": 4, "levels": []},
            },
            {
                "task_id": "vented_plate",
                "seed": 1,
                "track": "blind",
                "workflow_env": common_env,
                "grade": {"task_id": "vented_plate", "track": "blind", "score": 3, "levels": []},
            },
            {
                "task_id": "vented_plate",
                "seed": 2,
                "track": "blind",
                "workflow_env": rare_env,
                "grade": {"task_id": "vented_plate", "track": "blind", "score": 2, "levels": []},
            },
        ],
    }
    path.write_text(_json.dumps(payload), encoding="utf-8")
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    row = build_data.build_payload(results_dir, registry)["models"][0]
    # common_env appears twice so its tag should be dominant.
    assert row["recipe_tag"] == "[Claude Code] + [o3-mini] + [Blender MCP] (HITL-1)"


def test_site_all_model_rows_have_recipe_tag(tmp_path):
    """Every model row in the payload carries a non-None recipe_tag string."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    # Two different models — one autonomous, one workflow.
    _write_run(results_dir / "auto.json", "auto-model", "high", 4)
    _write_run(
        results_dir / "wf.json",
        "wf-model",
        "high",
        3,
        agent_identifier="claude_cli",
        row_fields={"workflow_env": _SAMPLE_WORKFLOW_ENV},
    )
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    rows = build_data.build_payload(results_dir, registry)["models"]
    assert len(rows) == 2
    for r in rows:
        assert "recipe_tag" in r
        assert isinstance(r["recipe_tag"], str)
        assert r["recipe_tag"]  # non-empty


def test_compare_site_pages_passes_for_identical_trees(tmp_path):
    committed = tmp_path / "committed"
    generated = tmp_path / "generated"
    for root in (committed, generated):
        for tree in ("models", "tasks"):
            page = root / tree / "m1" / "index.html"
            page.parent.mkdir(parents=True)
            page.write_text("<html>same</html>", encoding="utf-8")
    report = check_data_drift.compare_site_pages(committed, generated)
    assert not report.has_drift, report.format()


def test_compare_site_pages_detects_changed_missing_and_extra(tmp_path):
    committed = tmp_path / "committed"
    generated = tmp_path / "generated"

    def _page(root, tree, name, body):
        p = root / tree / name / "index.html"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")

    # m1: present in both but content differs -> changed
    _page(committed, "models", "m1", "<html>old</html>")
    _page(generated, "models", "m1", "<html>new</html>")
    # task t_new: only in fresh build -> missing from commit
    _page(generated, "tasks", "t_new", "<html>x</html>")
    # task t_stale: only committed -> stale extra
    _page(committed, "tasks", "t_stale", "<html>x</html>")

    report = check_data_drift.compare_site_pages(committed, generated)
    assert report.has_drift
    assert "site/models/m1/index.html" in report.changed
    assert "site/tasks/t_new/index.html" in report.missing
    assert "site/tasks/t_stale/index.html" in report.extra


# --- Code-CAD Arena scorelines on the site (#591) --------------------------

def _write_arena_run(run_dir, *, model_ids, objective, votes):
    """Write a synthetic arena run dir (run_log.json + votes.revealed.jsonl).

    ``objective`` maps model_id -> objective_pass_rate for one scored trial each.
    ``votes`` is a list of (winner, voter_id, left_model, right_model) tuples.
    """
    run_dir.mkdir(parents=True, exist_ok=True)
    trials = []
    for model_id, rate in objective.items():
        trials.append({
            "model_id": model_id, "instrument_id": "flute", "seed": 0, "rep": 0,
            "status": "scored",
            "result": {"objective": {"objective_pass_rate": rate, "sub_scores": {}}},
        })
    run_log = {
        "schema": "makerbench-code-cad-arena-run-v1",
        "config": {"model_ids": list(model_ids), "instrument_ids": ["flute"],
                   "seeds": [0], "reps": 1},
        "trials": trials,
    }
    (run_dir / "run_log.json").write_text(json.dumps(run_log), encoding="utf-8")
    lines = []
    for i, (winner, voter, left, right) in enumerate(votes):
        lines.append(json.dumps({
            "winner": winner, "instrument_id": "flute", "seed": i, "voter_id": voter,
            "reveal": {"left": {"model_id": left}, "right": {"model_id": right}},
        }))
    (run_dir / "votes.revealed.jsonl").write_text("\n".join(lines), encoding="utf-8")


def _no_blended_score(entry):
    """No composite/blended score field anywhere in an arena run entry."""
    banned = ("blended", "composite", "combined_score", "overall_score",
              "aggregate_score", "final_score", "total_score")
    def walk(obj):
        if isinstance(obj, dict):
            for k, v in obj.items():
                assert not any(b in str(k).lower() for b in banned), f"blended key: {k}"
                walk(v)
        elif isinstance(obj, list):
            for v in obj:
                walk(v)
    walk(entry)


def test_arena_section_keeps_two_scorelines_separate_and_gates_single_voter(tmp_path):
    if build_data._load_run_payloads() is None:
        pytest.skip("arena aggregation deps unavailable")
    runs_dir = tmp_path / "runs" / "code_cad_arena"
    # Multi-voter run: two distinct voters -> Elo is a population claim.
    _write_arena_run(
        runs_dir / "run-multi",
        model_ids=["alpha", "beta"],
        objective={"alpha": 1.0, "beta": 0.5},
        votes=[("left", "v1", "alpha", "beta"), ("left", "v2", "alpha", "beta")],
    )
    # Single-voter run: one voter only -> directional, Elo withheld from ranking.
    _write_arena_run(
        runs_dir / "run-single",
        model_ids=["alpha", "beta"],
        objective={"alpha": 0.75, "beta": 0.25},
        votes=[("left", "solo", "alpha", "beta")],
    )

    section = build_data.build_arena_section(runs_dir)
    assert section is not None
    assert section["schema"] == "makerbench-site-arena-v1"
    runs = {r["run_id"]: r for r in section["runs"]}
    assert set(runs) == {"run-multi", "run-single"}

    for entry in section["runs"]:
        # Two SEPARATE scorelines are both present, as distinct arrays.
        assert entry["subjective_elo"] and entry["objective_pass_rate"]
        assert "subjective_elo" in entry and "objective_pass_rate" in entry
        # rho is carried as its own statistic.
        assert "rho" in entry["agreement"]
        # And nothing blends them into a single composite score.
        _no_blended_score(entry)

    multi = runs["run-multi"]
    assert multi["voters"] == 2
    assert multi["directional"] is False
    assert multi["elo_published"] is True
    assert multi["withheld_reason"] is None
    assert multi["agreement"]["rho"] is not None

    single = runs["run-single"]
    assert single["voters"] == 1
    assert single["directional"] is True          # single-voter gate
    assert single["elo_published"] is False        # Elo withheld from ranking
    assert single["withheld_reason"]               # badged with a reason


def test_arena_section_absent_without_runs_dir(tmp_path):
    """Backward compatible: no --runs-dir -> no `arena` key in the payload."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_multi_seed_run(results_dir / "run.json", "m", [4, 3])
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    payload = build_data.build_payload(results_dir, registry)
    assert "arena" not in payload

    if build_data._load_run_payloads() is None:
        pytest.skip("arena aggregation deps unavailable")
    runs_dir = tmp_path / "runs" / "code_cad_arena"
    _write_arena_run(
        runs_dir / "run-multi",
        model_ids=["alpha", "beta"],
        objective={"alpha": 1.0, "beta": 0.5},
        votes=[("left", "v1", "alpha", "beta"), ("left", "v2", "alpha", "beta")],
    )
    payload2 = build_data.build_payload(results_dir, registry, runs_dir=runs_dir)
    assert "arena" in payload2
    assert [r["run_id"] for r in payload2["arena"]["runs"]] == ["run-multi"]


def test_arena_section_skips_run_with_broken_provenance(tmp_path):
    if build_data._load_run_payloads() is None:
        pytest.skip("arena aggregation deps unavailable")
    runs_dir = tmp_path / "runs" / "code_cad_arena"
    run_dir = runs_dir / "run-noprov"
    run_dir.mkdir(parents=True)
    # No config.model_ids -> provenance broken -> run skipped entirely.
    (run_dir / "run_log.json").write_text(json.dumps({
        "schema": "makerbench-code-cad-arena-run-v1",
        "config": {}, "trials": [],
    }), encoding="utf-8")
    (run_dir / "votes.revealed.jsonl").write_text("", encoding="utf-8")

    assert build_data.build_arena_section(runs_dir) is None


# --- Arena objective-scoreline page (#669, epic #666) -----------------------

def _write_arena_round(round_dir, *, entrants, rates, rho=None, n=None,
                       instruments=("flute",), interpretation=None):
    """Write a synthetic ``round<N>`` dir with the real on-disk artifact shapes.

    Deliberately includes an ``elo_leaderboard.json``, vote JSONL files, and
    Elo-bearing ``agreement.rankings`` rows so the tests prove none of that
    material ever reaches the published page.
    """
    round_dir.mkdir(parents=True, exist_ok=True)
    (round_dir / "objective_scoreline.json").write_text(json.dumps({
        "schema": "makerbench-code-cad-objective-scoreline-v1",
        "rows": [
            {"entrant": e, "n_objective_trials": 8, "objective_pass_rate": rates[e]}
            for e in entrants
        ],
    }), encoding="utf-8")
    (round_dir / "run_log.json").write_text(json.dumps({
        "schema": "makerbench-code-cad-orchestration-v1",
        "config": {"model_ids": list(entrants), "instrument_ids": list(instruments),
                   "seeds": [0, 1], "reps": 1},
        "trials": [],
    }), encoding="utf-8")
    (round_dir / "agreement.json").write_text(json.dumps({
        "schema": "makerbench-code-cad-agreement-v1",
        "agreement": {"rho": rho, "n": n, "interpretation": interpretation,
                      "entrants": list(entrants)},
        "rankings": [  # Elo-bearing — must NEVER cross onto the page.
            {"entrant": e, "subjective_elo": 1500.0, "subjective_rank": i + 1,
             "n_subjective_votes": 4}
            for i, e in enumerate(entrants)
        ],
    }), encoding="utf-8")
    (round_dir / "elo_leaderboard.json").write_text(json.dumps({
        "leaderboard": [{"entrant": e, "rating": 1500.0} for e in entrants],
        "voters": 1, "voter_ids": ["solo-voter"],
    }), encoding="utf-8")
    (round_dir / "votes.revealed.jsonl").write_text(
        json.dumps({"winner": "left", "voter_id": "solo-voter"}) + "\n",
        encoding="utf-8",
    )


def test_arena_page_publishes_objective_scorelines_only(tmp_path):
    runs_dir = tmp_path / "runs" / "code_cad_arena"
    _write_arena_round(runs_dir / "round1", entrants=["alpha", "beta"],
                       rates={"alpha": 0.5, "beta": 0.875}, rho=-0.2, n=2)
    _write_arena_round(runs_dir / "round3", entrants=["alpha", "beta", "gamma"],
                       rates={"alpha": 1.0, "beta": 0.25, "gamma": 0.75},
                       rho=0.5, n=3, interpretation="weak_or_mixed_alignment")
    # Smoke/pilot dirs are never published as rounds.
    _write_arena_round(runs_dir / "smoke0", entrants=["alpha"], rates={"alpha": 1.0})

    page = build_data.build_arena_page(tmp_path / "runs")
    assert page is not None
    assert page["schema"] == "makerbench-site-arena-page-v1"
    assert [r["round"] for r in page["rounds"]] == [1, 3]

    r3 = page["rounds"][1]
    # Scoreline is objective-only, sorted best-first.
    assert [row["entrant"] for row in r3["scoreline"]] == ["alpha", "gamma", "beta"]
    assert r3["scoreline"][0]["objective_pass_rate"] == 1.0
    assert r3["agreement"] == {"rho": 0.5, "n": 3,
                               "interpretation": "weak_or_mixed_alignment"}
    # Every round carries a modality label.
    assert all(r["modality"] for r in page["rounds"])
    # Missing rounds through the R14 horizon are reported as pending.
    assert 2 in page["pending_rounds"]
    assert page["expected_rounds"] >= 14
    assert set(page["pending_rounds"]) == set(range(1, page["expected_rounds"] + 1)) - {1, 3}


def test_arena_page_never_publishes_unconfined_rows(tmp_path):
    # #785: a non-blind entrant that could read outside its staged workspace
    # must not reach the public scoreline, however well it scored.
    runs_dir = tmp_path / "runs" / "code_cad_arena"
    round_dir = runs_dir / "round2"
    _write_arena_round(round_dir, entrants=["claude-code-sonnet", "codex-gpt-5.6-sol"],
                       rates={"claude-code-sonnet": 0.5, "codex-gpt-5.6-sol": 1.0})
    scoreline = json.loads((round_dir / "objective_scoreline.json").read_text(encoding="utf-8"))
    for row in scoreline["rows"]:
        row["confinement"] = "unconfined" if row["entrant"].startswith("codex") else "verified"
    (round_dir / "objective_scoreline.json").write_text(json.dumps(scoreline), encoding="utf-8")

    page = build_data.build_arena_page(tmp_path / "runs")
    published = [row["entrant"] for row in page["rounds"][0]["scoreline"]]
    assert published == ["claude-code-sonnet"]


def test_arena_page_never_leaks_elo_votes_or_voters(tmp_path):
    runs_dir = tmp_path / "runs" / "code_cad_arena"
    _write_arena_round(runs_dir / "round1", entrants=["alpha", "beta"],
                       rates={"alpha": 0.5, "beta": 0.875}, rho=-1.0, n=2)
    page = build_data.build_arena_page(tmp_path / "runs")

    # The structural audit passes (it raised otherwise) — and a raw scan of
    # every key in the payload confirms the hard rule (#669).
    build_data.audit_arena_page_public(page)
    banned = ("elo", "vote", "voter", "rating", "subjective", "winner")

    def all_keys(obj):
        if isinstance(obj, dict):
            for k, v in obj.items():
                yield str(k).lower()
                yield from all_keys(v)
        elif isinstance(obj, list):
            for v in obj:
                yield from all_keys(v)

    for key in all_keys(page):
        assert not any(tok in key for tok in banned), f"leaked key: {key}"
    # And the audit itself catches a violation if one is ever introduced.
    with pytest.raises(ValueError):
        build_data.audit_arena_page_public({"rounds": [{"subjective_elo": 1500}]})
    with pytest.raises(ValueError):
        build_data.audit_arena_page_public({"note": "/home/someone/private/path"})


def test_arena_page_headline_mean_rho_over_comparable_rounds(tmp_path):
    runs_dir = tmp_path / "runs" / "code_cad_arena"
    rates = {"a": 1.0, "b": 0.5, "c": 0.25}
    # R5 is two-entrant (degenerate) — excluded from the headline window.
    _write_arena_round(runs_dir / "round5", entrants=["a", "b"],
                       rates=rates, rho=-1.0, n=2)
    _write_arena_round(runs_dir / "round6", entrants=["a", "b", "c"],
                       rates=rates, rho=-0.5, n=3)
    _write_arena_round(runs_dir / "round7", entrants=["a", "b", "c"],
                       rates=rates, rho=0.9, n=3)
    # R1 sits outside the R5–R10 window.
    _write_arena_round(runs_dir / "round1", entrants=["a", "b", "c"],
                       rates=rates, rho=1.0, n=3)

    page = build_data.build_arena_page(tmp_path / "runs")
    headline = page["headline"]
    assert headline["metric"] == "mean_spearman_rho"
    assert headline["rounds_used"] == [6, 7]
    assert headline["value"] == pytest.approx(0.2, abs=1e-9)


def test_arena_page_absent_without_rounds(tmp_path):
    (tmp_path / "runs" / "code_cad_arena").mkdir(parents=True)
    assert build_data.build_arena_page(tmp_path / "runs") is None


def test_committed_arena_json_is_sanitized_and_renders_rounds():
    """The checked-in site/data/arena.json is the page's source of truth:
    it must exist, pass the public-data audit, and carry publishable rounds."""
    path = ROOT / "site" / "data" / "arena.json"
    assert path.is_file(), "site/data/arena.json must be committed (#669)"
    page = json.loads(path.read_text(encoding="utf-8"))
    assert page["schema"] == "makerbench-site-arena-page-v1"
    build_data.audit_arena_page_public(page)
    assert page["rounds"], "committed arena.json publishes at least one round"
    for entry in page["rounds"]:
        assert entry["modality"]
        assert entry["scoreline"]
        for row in entry["scoreline"]:
            assert set(row) == {"entrant", "objective_pass_rate", "n_objective_trials"}


# --------------------------------------------------------------------------- #
# mb#671: machine-readable freshness stamp + prerendered freshness line
# --------------------------------------------------------------------------- #

def test_site_payload_emits_data_updated_from_newest_runtime_stamp(tmp_path):
    """data_updated is the newest per-row runtime stamp, normalized to UTC.

    Data-derived (never wall-clock), so a rebuild of an unchanged results tree
    is byte-identical — the property the drift guard depends on.
    """
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(
        results_dir / "old.json", "model-a", None, 4,
        row_fields={"runtime": {"finished_at": "2026-01-02T03:04:05Z"}},
    )
    # Newer row: offset-bearing stamp must be normalized to UTC (01:06:07Z).
    _write_run(
        results_dir / "new.json", "model-b", None, 3,
        row_fields={"runtime": {"started_at": "2026-03-04T03:06:07+02:00"}},
    )
    # A malformed finished_at must not hide a valid started_at fallback.
    _write_run(
        results_dir / "fallback.json", "model-c", None, 2,
        row_fields={
            "runtime": {
                "finished_at": "not-a-date",
                "started_at": "2026-04-05T06:07:08Z",
            }
        },
    )
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    payload = build_data.build_payload(results_dir, registry)
    assert payload["data_updated"] == "2026-04-05T06:07:08Z"
    # Deterministic for fixed inputs.
    again = build_data.build_payload(results_dir, registry)
    assert again["data_updated"] == payload["data_updated"]


def test_site_payload_data_updated_is_null_without_runtime_stamps(tmp_path):
    """Legacy bundles without runtime telemetry yield data_updated=None."""
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    _write_run(results_dir / "run.json", "model-a", None, 4)
    registry = tmp_path / "registry.json"
    _single_family_registry(registry)

    assert build_data.build_payload(results_dir, registry)["data_updated"] is None


def test_parse_result_timestamp_rejects_garbage():
    assert build_data._parse_result_timestamp(None) is None
    assert build_data._parse_result_timestamp("") is None
    assert build_data._parse_result_timestamp("not-a-date") is None
    assert build_data._parse_result_timestamp(1234) is None
    assert build_data._parse_result_timestamp("0001-01-01T00:00:00+23:59") is None
    assert build_data._parse_result_timestamp("9999-12-31T23:59:59-23:59") is None


def test_prerender_freshness_line_carries_version_date_and_counters():
    payload = {
        "benchmark_version": "0.1.0",
        "data_updated": "2026-06-13T20:42:10Z",
        "models": [{"identifier": "m1"}, {"identifier": "m2"}],
        "arena": {"runs": [{"run_id": "r1"}, {"run_id": "r2"}, {"run_id": "r3"}]},
    }
    line = build_data._prerender_freshness_html(payload)
    assert line == (
        "benchmark v0.1.0 · results as of 2026-06-13 · 2 model rows · 3 arena rounds"
    )
    # Missing pieces drop out instead of rendering placeholders.
    assert build_data._prerender_freshness_html({}) == ""
    assert (
        build_data._prerender_freshness_html({"data_updated": "2026-06-13T20:42:10Z"})
        == "results as of 2026-06-13"
    )


def test_inject_prerendered_fills_freshness_markers_everywhere():
    """Both the hero and footer freshness marker pairs get the same line."""
    template = (
        '<p id="freshness"><!-- prerender:freshness --><!-- /prerender:freshness --></p>'
        '<p id="headline"><!-- prerender:headline --><!-- /prerender:headline --></p>'
        '<dl><!-- prerender:hero-stats --><!-- /prerender:hero-stats --></dl>'
        '<div><!-- prerender:leaderboard --><!-- /prerender:leaderboard --></div>'
        '<div><!-- prerender:tracks --><!-- /prerender:tracks --></div>'
        '<p><!-- prerender:track-guardrail --><!-- /prerender:track-guardrail --></p>'
        '<span id="site-freshness"><!-- prerender:freshness --><!-- /prerender:freshness --></span>'
    )
    payload = {
        "benchmark_version": "0.1.0",
        "data_updated": "2026-06-13T20:42:10Z",
        "models": [],
        "headline": "h",
        "hero_stats": {"stats": []},
        "track_explainer": {"tracks": [], "guardrail": "g"},
    }
    out = build_data.inject_prerendered(template, payload)
    assert out.count("results as of 2026-06-13") == 2


# --------------------------------------------------------------------------- #
# mb#1021: plain-language labels for badges, legends, tooltips, and prerender
# --------------------------------------------------------------------------- #


def test_plain_label_helpers_map_internal_tokens_to_plain_language():
    assert build_data.plain_label("default_or_unset") == "Default effort"
    assert build_data.plain_label("legacy_unknown") == "Older harness"
    assert build_data.plain_label("legacy") == "Older harness"
    assert build_data.plain_label("codex_cli") == "Codex CLI"
    assert build_data.plain_label("claude_cli") == "Claude CLI"
    assert build_data.plain_label("agy_cli") == "Antigravity CLI"
    assert build_data.plain_label("openrouter_api") == "OpenRouter API"
    assert build_data.plain_label("gemini_api") == "Gemini API"
    assert build_data.plain_label("anthropic_api") == "Anthropic API"
    assert build_data.plain_label("n1") == "1 seed"
    assert build_data.plain_label("n3") == "3 seeds"
    assert build_data.plain_label("+1 infra") == "1 run hit an infrastructure error"
    assert build_data.plain_label("+2 infra") == "2 runs hit an infrastructure error"
    assert build_data.plain_effort_label(None) == "Default effort"
    assert build_data.plain_effort_label("default_or_unset") == "Default effort"
    assert build_data.plain_effort_label("high") == "High effort"
    assert build_data.plain_harness_label("legacy_unknown") == "Older harness"
    assert build_data.plain_harness_label("codex_cli") == "Codex CLI"
    assert (
        build_data.plain_display_model(
            {"identifier": "gemini-3-flash", "reasoning_level": "default_or_unset"}
        )
        == "gemini-3-flash [Default effort]"
    )


def test_prerender_leaderboard_and_charts_replace_default_or_unset():
    payload = {
        "models": [
            {
                "identifier": "gemini-3-flash",
                "reasoning_level": "default_or_unset",
                "model_page": "models/gemini-3-flash/",
                "tracks": {
                    "blind": {
                        "overall_mean": 2.75,
                        "n_families_scored": 4,
                        "level_histogram": {"0": 0, "1": 3, "2": 0, "3": 0, "4": 9},
                        "n_infra": 0,
                    }
                },
            }
        ]
    }
    lb_html = build_data._prerender_leaderboard_html(payload)
    assert "gemini-3-flash [Default effort]" in lb_html
    assert "default_or_unset" not in lb_html

    sections = build_data._prerender_sections(
        payload, supplemental={"arena": {}, "findings": {}, "landscape": {}}
    )
    assert "gemini-3-flash [Default effort]" in sections["charts"]
    assert "default_or_unset" not in sections["charts"]


def test_app_js_plain_labels_and_raw_attributes_preserved():
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("node is not available")

    script = r"""
const fs = require("fs");
const vm = require("vm");
const code = fs.readFileSync("site/assets/app.js", "utf8");
const noopEl = () => ({
  addEventListener() {},
  setAttribute() {},
  getAttribute() { return ""; },
  querySelectorAll() { return []; },
  querySelector() { return null; },
  appendChild() {},
  closest() { return { querySelector() { return null; } }; },
  style: {},
  parentNode: { appendChild() {}, querySelector() { return null; } },
  innerHTML: "",
  textContent: "",
  hidden: false,
  value: "",
});
const sandbox = {
  window: { addEventListener() {} },
  document: {
    documentElement: { setAttribute() {}, getAttribute() { return "light"; } },
    getElementById() { return noopEl(); },
    querySelectorAll() { return []; },
    querySelector() { return null; },
    createElement() { return noopEl(); },
  },
  localStorage: { getItem() { return null; }, setItem() {} },
  getComputedStyle() { return { getPropertyValue() { return ""; } }; },
  fetch() { return new Promise(() => {}); },
  Chart: function() { this.destroy = () => {}; },
  Object, Array, String, Number, Math, RegExp, Error, Promise, setTimeout,
};
vm.runInNewContext(code, sandbox);
const L = sandbox.window.MakerBenchLabels;
if (!L) throw new Error("MakerBenchLabels not exposed on window");

const assertEq = (actual, expected, msg) => {
  if (actual !== expected) {
    throw new Error(`${msg}: expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`);
  }
};

assertEq(L.plainLabel("default_or_unset"), "Default effort", "default_or_unset");
assertEq(L.plainLabel("legacy_unknown"), "Older harness", "legacy_unknown");
assertEq(L.plainLabel("codex_cli"), "Codex CLI", "codex_cli");
assertEq(L.plainLabel("claude_cli"), "Claude CLI", "claude_cli");
assertEq(L.plainLabel("agy_cli"), "Antigravity CLI", "agy_cli");
assertEq(L.plainLabel("openrouter_api"), "OpenRouter API", "openrouter_api");
assertEq(L.plainLabel("gemini_api"), "Gemini API", "gemini_api");
assertEq(L.plainLabel("anthropic_api"), "Anthropic API", "anthropic_api");
assertEq(L.plainLabel("n3"), "3 seeds", "n3");
assertEq(L.plainLabel("+1 infra"), "1 run hit an infrastructure error", "+1 infra");
assertEq(L.modelVariantText({ reasoning_level: "default_or_unset" }), "Default effort", "variant default_or_unset");
assertEq(L.modelVariantText({ reasoning_level: "high" }), "High effort", "variant high");
assertEq(L.modelText({ identifier: "m", reasoning_level: "default_or_unset" }), "m [Default effort]", "modelText");

const hBadge = L.harnessBadge({ agent_identifier: "codex_cli" });
if (!hBadge.includes(">Codex CLI<") || !hBadge.includes('data-harness="codex_cli"') || !hBadge.includes("codex_cli")) {
  throw new Error("Unexpected harnessBadge: " + hBadge);
}
const legBadge = L.harnessBadge({ agent_identifier: "legacy_unknown" });
if (!legBadge.includes(">Older harness<") || !legBadge.includes('data-harness="legacy_unknown"')) {
  throw new Error("Unexpected legacy harnessBadge: " + legBadge);
}
const mLabel = L.modelLabel({ identifier: "m", reasoning_level: "default_or_unset", agent_identifier: "gemini_api" });
if (!mLabel.includes(">Default effort<") || !mLabel.includes('data-effort="default_or_unset"') || !mLabel.includes(">Gemini API<")) {
  throw new Error("Unexpected modelLabel: " + mLabel);
}
const cell = L.cellHTML({ mean_score: 3.5, n_seeds: 3, n_infra: 1 });
if (!cell.includes('title="3 seeds"') || !cell.includes('data-seeds="n3"') ||
    !cell.includes('title="1 run hit an infrastructure error"') || !cell.includes('data-infra="+1 infra"')) {
  throw new Error("Unexpected cellHTML: " + cell);
}
"""
    proc = subprocess.run(
        [node, "-e", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout

