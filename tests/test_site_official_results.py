"""Official MakerBench Verified view, regrade badge and phone-width leaderboard (S5).

Zero verified rows are published today, so the official table is exercised only
with synthetic fixture rows built here. The committed page must keep the honest
"official results pending" empty state.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import os
import re
import runpy
import shutil
import subprocess
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from makerbench.verified_suite import (
    compute_verified_v1_composite_score,
    live_verified_v1_mission_challenges,
    load_verified_v1_manifest,
    validate_verified_v1_manifest,
    verified_v1_core_dfm_task_ids,
)

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
SPEC = importlib.util.spec_from_file_location("s5_official_builder", SITE / "build_data.py")
builder = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(builder)

MANIFEST = load_verified_v1_manifest(ROOT / "suites" / "makerbench_verified_v1.json")
CORE = list(verified_v1_core_dfm_task_ids(MANIFEST))
MISSION = list(live_verified_v1_mission_challenges(MANIFEST))


def _record(core_rate=0.5, mission_rate=0.25, *, infra=(), run_date="2026-12-01", **over):
    core = {t: round(min(1.0, core_rate + 0.02 * (i % 3)), 4) for i, t in enumerate(CORE)}
    mission = {t: round(min(1.0, mission_rate + 0.05 * (i % 2)), 4) for i, t in enumerate(MISSION)}
    for task_id in infra:
        (core if task_id in core else mission)[task_id] = None
    rec = {"suite_version": MANIFEST["suite_version"], "run_date": run_date,
           "core_task_pass_rates": core, "mission_challenge_pass_rates": mission}
    rec.update(over)
    return rec


def _row(identifier, record, *, tier="verified", harness="autonomous", agent="claude_cli",
         status="official-heldout-verified"):
    return {
        "row_id": json.dumps([identifier, None, "official", agent]),
        "identifier": identifier, "model_family": identifier, "reasoning_level": None,
        "result_provenance": "official", "verification_status": status,
        "reporting_tier": tier, "harness_class": harness,
        "league": "autonomous" if harness == "autonomous" else "assisted-workflow",
        "agent_identifier": agent, "model_page": f"models/{identifier}/",
        "is_control": False, "is_human_baseline": False,
        "tracks": {"blind": {"has_data": True, "overall_mean": 2.0, "n_families_scored": 5,
                             "families": {}}},
        "verified_v1": record,
    }


def fixture_models():
    return [
        _row("fixture-low", _record(0.30, 0.10)),
        _row("fixture-high", _record(0.70, 0.40)),
        _row("fixture-infra", _record(0.60, 0.30, infra=(CORE[0], MISSION[-1]))),
        _row("fixture-workflow", _record(0.80, 0.50), tier="self_reported",
             harness="assisted-workflow", status="public-regrade-verified"),
        _row("fixture-selfrep", _record(0.90, 0.90), tier="self_reported", status="unverified"),
    ]


# ---------------------------------------------------------------- data contract

def test_frozen_verified_manifest_still_validates():
    assert validate_verified_v1_manifest(MANIFEST, repo_root=ROOT) == []


def test_official_rows_use_the_suite_bootstrap_and_split_infra_and_other_harnesses():
    models = fixture_models()
    original = copy.deepcopy(models)
    out = builder.build_official_results(models, MANIFEST)
    assert models == original
    assert [e["identifier"] for e in out["rows"]] == ["fixture-high", "fixture-low"]
    assert [e["rank"] for e in out["rows"]] == [1, 2]
    assert [e["identifier"] for e in out["infra_failures"]] == ["fixture-infra"]
    assert [e["identifier"] for e in out["other_harness_rows"]] == ["fixture-workflow"]
    assert "fixture-selfrep" not in json.dumps(out)

    top = out["rows"][0]
    core = [models[1]["verified_v1"]["core_task_pass_rates"][t] for t in CORE]
    mission = [models[1]["verified_v1"]["mission_challenge_pass_rates"][t] for t in MISSION]
    expected = compute_verified_v1_composite_score(
        core_dfm_pass_rate=sum(core) / len(core), mission_challenges_pass_rate=sum(mission) / len(mission),
        core_task_pass_rates=core, mission_challenge_pass_rates=mission, manifest=MANIFEST)
    assert top["composite_pct"] == expected["headline_score_pct"]
    assert top["core_pct"] == expected["core_dfm_pass_rate_pct"]
    assert top["mission_pct"] == expected["mission_challenges_pass_rate_pct"]
    ci = expected["headline_bootstrap_ci95"]
    assert top["composite_ci95"]["low"] == ci["low"] and top["composite_ci95"]["high"] == ci["high"]
    assert top["composite_ci95"]["low"] <= top["composite_pct"] <= top["composite_ci95"]["high"]
    assert top["n_assigned"] == top["n_completed"] == len(CORE) + len(MISSION)
    assert top["run_date"] == "2026-12-01"

    infra = out["infra_failures"][0]
    assert infra["n_completed"] == infra["n_assigned"] - 2
    assert infra["infra_failed_task_ids"] == [CORE[0], MISSION[-1]]
    assert "composite_pct" not in infra


def test_equal_composites_share_a_rank():
    rows = [_row("tie-b", _record(0.5, 0.5)), _row("tie-a", _record(0.5, 0.5)), _row("third", _record(0.1, 0.1))]
    out = builder.build_official_results(rows, MANIFEST)
    assert [(e["identifier"], e["rank"]) for e in out["rows"]] == [("tie-a", 1), ("tie-b", 1), ("third", 3)]


@pytest.mark.parametrize("mutate, message", [
    (lambda r: r["core_task_pass_rates"].pop(CORE[0]), "do not match the suite manifest"),
    (lambda r: r["mission_challenge_pass_rates"].update(extra_task=0.5), "do not match the suite manifest"),
    (lambda r: r["core_task_pass_rates"].update({CORE[1]: 1.5}), "pass rate must be"),
    (lambda r: r["core_task_pass_rates"].update({CORE[1]: True}), "pass rate must be"),
    (lambda r: r.update(run_date="2026-13-01"), "run_date"),
    (lambda r: r.update(run_date="yesterday"), "run_date"),
    (lambda r: r.update(suite_version="0.0.1"), "suite_version"),
])
def test_malformed_official_records_fail_the_build(mutate, message):
    record = _record()
    mutate(record)
    with pytest.raises(ValueError, match=message):
        builder.build_official_results([_row("bad", record)], MANIFEST)


def test_verified_row_without_suite_record_is_listed_unscored():
    out = builder.build_official_results([_row("bare", None), _row("plain", None, tier="self_reported")], MANIFEST)
    assert out["rows"] == [] and [e["identifier"] for e in out["no_suite_record"]] == ["bare"]
    html = builder._official_results_html(out)
    assert "Verified rows without a suite record · unscored" in html and "composite" not in html.split("unscored")[1].lower()


def test_self_reported_board_never_blends_verified_rows():
    payload = json.loads((SITE / "data/leaderboard.json").read_text())
    models = payload["models"] + fixture_models()[:2]
    for league in ("autonomous",):
        groups = builder.select_leaderboard_entries(models, league)
        names = {m["identifier"] for group in groups for e in group for m in [e[0], *e[1]]}
        assert not names & {"fixture-low", "fixture-high"}
        verified = builder.select_leaderboard_entries(models, league, tier="verified")
        assert {e[0]["identifier"] for e in verified[0]} == {"fixture-low", "fixture-high"}


def test_run_level_verified_record_reaches_the_model_row(tmp_path):
    helpers = runpy.run_path(str(ROOT / "tests/test_site_build_data.py"))
    results = tmp_path / "results"
    results.mkdir()
    registry = tmp_path / "registry.json"
    helpers["_single_family_registry"](registry)
    record = _record()
    helpers["_write_run"](results / "a.json", "suite-model", None, 3,
                          run_fields={"verified_v1": record})
    helpers["_write_run"](results / "b.json", "plain-model", None, 2)
    rows = {m["identifier"]: m for m in builder.build_payload(results, registry)["models"]}
    assert rows["suite-model"]["verified_v1"] == record
    assert "verified_v1" not in rows["plain-model"]
    helpers["_write_run"](results / "c.json", "suite-model", None, 3,
                          run_fields={"verified_v1": _record(0.1, 0.1)})
    with pytest.raises(ValueError, match="different verified_v1 records"):
        builder.build_payload(results, registry)


def test_committed_data_keeps_the_honest_empty_state():
    payload = json.loads((SITE / "data/leaderboard.json").read_text())
    official = payload["official_results"]
    assert official["rows"] == [] and official["infra_failures"] == [] and official["other_harness_rows"] == []
    assert official["no_suite_record"] == []
    assert official["suite_version"] == MANIFEST["suite_version"]
    assert official["n_assigned"] == len(CORE) + len(MISSION)
    html = (SITE / "leaderboard.html").read_text()
    assert "lb-official-view" not in html
    assert "official results</h3>" not in html


def test_regrade_count_and_badges_are_derived_from_data():
    payload = json.loads((SITE / "data/leaderboard.json").read_text())
    n = sum(m.get("verification_status") == "public-regrade-verified" for m in payload["models"])
    assert n > 0
    html = (SITE / "leaderboard.html").read_text()
    block = re.search(r"<!-- prerender:regrade-count -->(.*?)<!-- /prerender:regrade-count -->", html, re.S)[1]
    assert block.startswith(f"{n} of {len(payload['models'])} published rows")
    assert "badge-regrade" in block
    board = re.search(r"<!-- prerender:leaderboard -->(.*?)<!-- /prerender:leaderboard -->", html, re.S)[1]
    shown = []
    for league in payload["leagues"]:
        for group in builder.select_leaderboard_entries(
                payload["models"], league["id"], payload["overall_ranking_min_families"]):
            for primary, variants in group:
                shown += [primary, *variants]
    assert board.count('class="badge badge-regrade"') == sum(
        m.get("verification_status") == "public-regrade-verified" for m in shown)
    assert board.count('class="lb-provenance"') == len(shown)
    assert board.count('class="lb-more"') == len(shown)


def test_official_prerender_renders_fixture_sections():
    official = builder.build_official_results(fixture_models(), MANIFEST)
    html = builder._official_results_html(official)
    assert html.count('class="lb-official-row"') == 4
    for text in ("Composite (95% CI)", "Core", "Mission", "Completed / assigned", "Run date",
                 "Agent / harness", "Infrastructure failures · unscored",
                 "Other harnesses · not ranked with official rows", "95% CI "):
        assert text in html
    assert builder._official_results_html(builder.build_official_results([], MANIFEST)) == ""


def test_app_js_official_helpers_execute_in_node():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    official = builder.build_official_results(fixture_models(), MANIFEST)
    script = """
const fs = require("fs"); const vm = require("vm");
const code = fs.readFileSync(process.argv[1], "utf8");
const official = JSON.parse(process.argv[2]);
const sandbox = { window: { addEventListener(){}, dispatchEvent(){} },
  document: { documentElement: { getAttribute(){ return "light"; } }, getElementById(){ return null; },
    querySelector(){ return null; }, querySelectorAll(){ return []; } },
  fetch: () => new Promise(() => {}), Event: function(){},
  getComputedStyle: () => ({ getPropertyValue(){ return ""; } }) };
vm.runInNewContext(code, sandbox);
const S = sandbox.window.MakerBenchStats;
const html = S.officialResultsHTML(official);
const rows = (html.match(/class="lb-official-row"/g) || []).length;
if (rows !== 4) throw new Error("rows " + rows);
for (const t of ["Infrastructure failures · unscored", "Other harnesses · not ranked with official rows", "95% CI "]) {
  if (!html.includes(t)) throw new Error("missing " + t);
}
if (!S.provenanceHTML({ verification_status: "public-regrade-verified" }).includes("badge-regrade")) throw new Error("badge");
if (S.provenanceHTML({ verification_status: "unverified" }).includes("badge-regrade")) throw new Error("no badge");
if (S.countRegradeVerified([{ verification_status: "public-regrade-verified" }, {}]) !== 1) throw new Error("count");
"""
    proc = subprocess.run([node, "-e", script, str(SITE / "assets/app.js"), json.dumps(official)],
                          capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr or proc.stdout


# ------------------------------------------------------------------ browser

@pytest.fixture()
def site_server():
    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=str(SITE)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _browser(runtime):
    playwright = pytest.importorskip("playwright.sync_api")
    try:
        return runtime.chromium.launch(args=os.environ.get("ARENA_STUDIO_BROWSER_ARGS", "").split())
    except playwright.Error:
        pytest.skip("Chromium is not installed")


def _no_page_overflow(page):
    return page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")


@pytest.mark.parametrize("javascript", [True, False])
def test_leaderboard_at_390px_is_cards_with_expander(site_server, javascript):
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as runtime:
        browser = _browser(runtime)
        page = browser.new_page(java_script_enabled=javascript, viewport={"width": 390, "height": 900})
        errors: list[str] = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.goto(site_server + "/leaderboard.html", wait_until="networkidle")
        if javascript:
            page.locator("#lb-note").filter(has_text="public regrade verified").wait_for()
        card = page.locator("#lb-container tr.lb-primary").first
        assert card.evaluate("el => getComputedStyle(el).display") == "grid"
        for selector in (".model-col", ".cell-overall", ".lb-coverage", ".lb-provenance"):
            assert card.locator(selector).first.is_visible(), selector
        extras = card.locator("td.lb-extra")
        assert extras.count() >= 3
        assert all(not cell.is_visible() for cell in extras.all())
        more = page.locator("#lb-container tr.lb-detail-row").first.locator("details.lb-more")
        assert more.is_visible() and not more.get_attribute("open")
        assert not more.locator("dl").is_visible()
        more.locator("summary").click()
        assert more.locator("dt").filter(has_text="Cost").first.is_visible()
        assert more.locator("dt").count() == extras.count()
        assert page.locator("#lb-container .badge-regrade").first.is_visible()
        assert page.locator("#regrade-count .badge-regrade").is_visible()
        assert _no_page_overflow(page)
        if javascript:
            page.locator('#tier-toggle button[data-tier="verified"]').click()
            title = page.locator("#lb-container .empty-tier-panel h4").inner_text()
            assert "release candidate · official results pending" in title
            assert page.locator("#lb-container .lb-official-view").count() == 0
        assert not errors
        browser.close()


def test_leaderboard_at_1440px_keeps_full_columns(site_server):
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as runtime:
        browser = _browser(runtime)
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.goto(site_server + "/leaderboard.html", wait_until="networkidle")
        page.locator("#lb-note").filter(has_text="public regrade verified").wait_for()
        card = page.locator("#lb-container tr.lb-primary").first
        assert card.evaluate("el => getComputedStyle(el).display") == "table-row"
        assert all(cell.is_visible() for cell in card.locator("td.lb-extra").all())
        assert not page.locator("#lb-container details.lb-more").first.is_visible()
        assert page.locator("#lb-container .lb-provenance").first.is_visible()
        browser.close()


@pytest.mark.parametrize("width", [390, 1440])
@pytest.mark.parametrize("javascript", [True, False])
def test_fixture_official_table_renders_at_phone_and_desktop(site_server, width, javascript):
    playwright = pytest.importorskip("playwright.sync_api")
    payload = json.loads((SITE / "data/leaderboard.json").read_text())
    fixtures = fixture_models()
    payload["models"] = payload["models"] + fixtures[:3]
    payload["official_results"] = builder.build_official_results(fixtures, MANIFEST)
    html = (SITE / "leaderboard.html").read_text()
    html = re.sub(r"(<!-- prerender:leaderboard -->).*?(<!-- /prerender:leaderboard -->)",
                  lambda m: m[1] + builder._prerender_leaderboard_html(payload) + m[2], html, flags=re.S)
    with playwright.sync_playwright() as runtime:
        browser = _browser(runtime)
        page = browser.new_page(java_script_enabled=javascript, viewport={"width": width, "height": 1000})
        errors: list[str] = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.route(site_server + "/leaderboard.html",
                   lambda route: route.fulfill(content_type="text/html", body=html))
        page.route("**/data/leaderboard.json", lambda route: route.fulfill(
            content_type="application/json", body=json.dumps(payload)))
        page.goto(site_server + "/leaderboard.html", wait_until="networkidle")
        if javascript:
            page.locator("#lb-note").filter(has_text="official rows").wait_for()
            assert page.locator('#tier-toggle button[data-tier="verified"]').get_attribute("aria-pressed") == "true"
        view = page.locator("#lb-container .lb-official-view")
        assert view.count() == 1
        ranked = view.locator('table[aria-label="Official results"] tr.lb-official-row')
        assert ranked.count() == 2
        assert "fixture-high" in ranked.first.inner_text()
        assert ranked.first.locator(".ci-band").is_visible()
        for label in ("Core", "Mission", "Completed / assigned", "Run date", "Agent / harness"):
            assert ranked.first.locator(f'td[data-label="{label}"]').is_visible(), label
        assert view.locator('table[aria-label="Infrastructure failures"] tr.lb-official-row').count() == 1
        assert view.locator('table[aria-label="Other harnesses"] tr.lb-official-row').count() == 1
        expected = "grid" if width == 390 else "table-row"
        assert ranked.first.evaluate("el => getComputedStyle(el).display") == expected
        # The rank field spans its grid column (a 5% desktop width wrapped it letter by letter).
        if width == 390:
            assert ranked.first.locator(".lb-rank").evaluate("el => el.getBoundingClientRect().width > 100")
        assert _no_page_overflow(page)
        shot = os.environ.get("S5_SCREENSHOT_DIR")
        if shot and javascript:
            view.screenshot(path=str(Path(shot) / f"s5-fixture-official-{width}.png"))
        assert not errors
        browser.close()


def test_challenge_page_fits_390px(site_server):
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as runtime:
        browser = _browser(runtime)
        page = browser.new_page(viewport={"width": 390, "height": 900})
        page.goto(site_server + "/challenge.html", wait_until="networkidle")
        assert page.locator("main").first.is_visible()
        assert _no_page_overflow(page)
        browser.close()
