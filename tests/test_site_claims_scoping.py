"""Locks for homepage / leaderboard claim scoping and deep links.

Every headline figure must say what it counts and which snapshot it comes from,
the Verified panel must not imply official rows exist while there are none, and
evidence tiles must link to the mission they show.
"""

from __future__ import annotations

import importlib.util
import json
import re
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"

_spec = importlib.util.spec_from_file_location("site_build_data_claims", SITE / "build_data.py")
build_data = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build_data)


class _ProofCards(HTMLParser):
    """Collect (href, img src) for each homepage evidence tile."""

    def __init__(self) -> None:
        super().__init__()
        self.cards: list[dict] = []
        self._open: dict | None = None
        self.links: dict[str, str] = {}
        self._card_id: str | None = None

    def handle_starttag(self, tag, attrs):
        attr = {k: v or "" for k, v in attrs}
        if tag == "div" and attr.get("id") == "field-map-card":
            self._card_id = "field-map-card"
        if tag == "a" and "proof-card" in attr.get("class", "").split():
            self._open = {"href": attr.get("href", ""), "img": ""}
        elif tag == "a" and self._card_id and self._card_id not in self.links:
            self.links[self._card_id] = attr.get("href", "")
        elif tag == "img" and self._open is not None:
            self._open["img"] = attr.get("src", "")

    def handle_endtag(self, tag):
        if tag == "a" and self._open is not None:
            self.cards.append(self._open)
            self._open = None


def _index() -> str:
    return (SITE / "index.html").read_text(encoding="utf-8")


def _prerendered(page: str, name: str) -> str:
    match = re.search(
        rf"<!-- prerender:{name} -->(.*?)<!-- /prerender:{name} -->", page, re.S
    )
    assert match, f"prerender block {name!r} missing"
    return match[1]


def test_evidence_tiles_deep_link_to_the_mission_they_show():
    parser = _ProofCards()
    parser.feed(_index())
    published = {
        c["challenge_id"]
        for c in json.loads((SITE / "data" / "challenges.json").read_text())["challenges"]
    }
    assert len(parser.cards) == 4
    for card in parser.cards:
        mission = card["img"].split("assets/challenges/", 1)[1].split("/", 1)[0]
        assert mission in published
        assert card["href"] == f"challenge.html#{mission}", card


def test_field_map_card_links_to_the_landscape_page():
    parser = _ProofCards()
    parser.feed(_index())
    assert parser.links["field-map-card"] == "landscape.html"


def test_hero_stats_are_scoped_to_the_public_snapshot():
    models = [
        {
            "identifier": "broad",
            "tracks": {
                "blind": {
                    "overall_mean": 3.0,
                    "n_families_scored": 4,
                    "level_histogram": {"1": 1, "4": 1},
                }
            },
        }
    ]
    stats = {
        s["key"]: s
        for s in build_data.build_hero_stats(
            models, [{"id": "a"}, {"id": "b"}], "2026-09-30T12:00:00Z"
        )["stats"]
    }
    assert "leaderboard" not in stats["top_score"]["label"]
    assert "public-experiment" in stats["top_score"]["label"]
    assert stats["top_score"]["detail"].endswith("not an official ranking")
    assert "blind-track scores" in stats["models"]["detail"]
    dfm = stats["dfm_pass_rate"]["detail"]
    assert "all graded blind runs" in dfm
    assert "2026-09-30 snapshot" in dfm

    # The committed homepage carries the same scoping.
    strip = _prerendered(_index(), "hero-stats")
    assert "not an official ranking" in strip
    assert re.search(r"all graded blind runs · 20\d\d-\d\d-\d\d snapshot", strip)


def test_row_counters_say_what_they_count():
    models = [
        {"identifier": "m1"},
        {"identifier": "m2"},
        {"identifier": "control", "is_control": True},
    ]
    assert build_data._freshness_rows_label(models) == "2 model rows + 1 reference row"
    assert build_data._freshness_rows_label(models[:1]) == "1 model row"

    page = _index()
    payload = json.loads((SITE / "data" / "leaderboard.json").read_text())
    n_ref = sum(1 for m in payload["models"] if build_data.is_reference_row(m))
    n_models = len(payload["models"]) - n_ref
    assert f"{n_models} model rows" in _prerendered(page, "freshness")
    # The track card counts the same competitor rows, with the same noun.
    autonomous = next(
        t for t in payload["track_explainer"]["tracks"] if t.get("league_id") == "autonomous"
    )
    assert autonomous["row_count"] == n_models
    assert f"{n_models} model rows</span>" in _prerendered(page, "tracks")
    # Mirrored client-side so hydration does not undo the labels.
    app_js = (SITE / "assets" / "app.js").read_text(encoding="utf-8")
    assert '" reference row"' in app_js
    assert '" model row"' in app_js


def test_findings_cards_show_detail_and_measurement_scope():
    cards = _prerendered(_index(), "findings")
    assert "Published write-up. See the dated article" not in cards
    assert "score 0% on the hardest engineering tier" not in cards
    findings = json.loads((SITE / "data" / "findings.json").read_text())["findings"]
    assert cards.count('class="finding-scope"') == len(findings)
    for finding in findings:
        assert re.search(r"20\d\d-\d\d-\d\d", finding["scope"]), finding["key"]
    app_js = (SITE / "assets" / "app.js").read_text(encoding="utf-8")
    assert "finding-scope" in app_js


def test_verified_panel_states_release_candidate_and_pending_results():
    manifest = json.loads(
        (ROOT / "suites" / "makerbench_verified_v1.json").read_text(encoding="utf-8")
    )
    summary = build_data.build_verified_suite_summary()
    assert summary["suite_version"] == manifest["suite_version"]
    assert summary["status"] == manifest["status"]
    assert summary["n_core_tasks"] == len(manifest["core_dfm_tasks"])
    assert summary["n_mission_challenges"] == len(manifest["mission_challenges"])

    payload = json.loads((SITE / "data" / "leaderboard.json").read_text())
    assert payload["verified_suite"] == summary

    app_js = (SITE / "assets" / "app.js").read_text(encoding="utf-8")
    assert "official results pending" in app_js
    assert "DATA.verified_suite" in app_js

    # While no verified rows exist, the lede must not describe them as present.
    if payload["leaderboard_tiers"]["verified"]["n_models"] == 0:
        lede = (SITE / "leaderboard.html").read_text(encoding="utf-8")
        assert "official rows use held-out maintainer seeds" not in lede
        assert "none are published yet" in lede


def test_missing_manifest_yields_no_verified_summary(tmp_path):
    assert build_data.build_verified_suite_summary(tmp_path / "absent.json") is None


def test_link_checker_accepts_published_mission_fragments_only(tmp_path):
    spec = importlib.util.spec_from_file_location("site_links_claims", SITE / "check_links.py")
    checker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(checker)
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "challenges.json").write_text(
        json.dumps({"challenges": [{"challenge_id": "real_mission"}]})
    )
    (tmp_path / "challenge.html").write_text("<h1>Missions</h1>")
    (tmp_path / "index.html").write_text(
        '<a href="challenge.html#real_mission">ok</a>'
        '<a href="challenge.html#no_such_mission">bad</a>'
    )
    errors = checker.check_links(tmp_path)
    assert errors == ["index.html: missing fragment challenge.html#no_such_mission"]
