"""Contract & UI tests for lab-grade leaderboard tiers, 95% CIs, and failure taxonomy."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"


def test_app_js_stats_helpers_execute_cleanly_in_node():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = """
const fs = require("fs");
const vm = require("vm");
const code = fs.readFileSync(process.argv[1], "utf8");
const sandbox = {
  window: { addEventListener(){}, dispatchEvent(){} },
  document: {
    documentElement: { getAttribute(){ return "light"; } },
    getElementById(){ return null; },
    querySelector(){ return null; },
    querySelectorAll(){ return []; },
  },
  fetch: () => new Promise(() => {}),
  Event: function(){},
  getComputedStyle: () => ({ getPropertyValue(){ return ""; } }),
};
vm.runInNewContext(code, sandbox);
const S = sandbox.window.MakerBenchStats;
if (!S) throw new Error("MakerBenchStats missing");
if (S.modelTier({ reporting_tier: "verified" }) !== "verified") throw new Error("verified fail");
if (S.modelTier({ reporting_tier: "self_reported" }) !== "self_reported") throw new Error("self fail");
if (S.modelTier({}) !== "self_reported") throw new Error("default fail");
const ci = S.ciBandHTML({ status: "estimated", low: 1.75, high: 3.75, n_resamples: 2000 });
if (!ci.includes("95% CI 1.75–3.75")) throw new Error("ci fail: " + ci);
if (S.ciBandHTML({ status: "insufficient_samples" }) !== "") throw new Error("ci insufficient fail");
const exp = S.seedPolicyBadgeHTML({ exploratory: true, n_seeds: 3, min_seeds_non_exploratory: 5 });
if (!exp.includes("exploratory · min n=3")) throw new Error("exp fail: " + exp);
if (S.seedPolicyBadgeHTML({ exploratory: false, n_seeds: 5 }) !== "") throw new Error("non-exp fail");
const tax = S.taxonomyDetailsHTML({
  failure_profile: {
    n_trials: 10, n_failed_trials: 4, dominant_category: "manufacturability",
    counts: { manufacturability: 4, tolerance_miss: 2 },
    rates: { manufacturability: 0.4, tolerance_miss: 0.2 },
  },
});
if (!tax.includes("4/10 failed runs") || !tax.includes("66.67%") || !tax.includes("40.0%")) {
  throw new Error("tax fail: " + tax);
}
const clean = S.taxonomyDetailsHTML({ failure_profile: { n_trials: 5, n_failed_trials: 0, counts: {}, rates: {} } });
if (!clean.includes("0 / 5 failed runs")) throw new Error("clean tax fail: " + clean);
"""
    proc = subprocess.run(
        [node, "-e", script, str(SITE / "assets" / "app.js")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_leaderboard_html_exposes_tier_toggle_and_policy_note():
    html = (SITE / "leaderboard.html").read_text(encoding="utf-8")
    assert 'id="tier-toggle"' in html
    assert 'data-tier="verified"' in html
    assert 'data-tier="self_reported"' in html
    assert 'id="tier-policy-note"' in html


def test_app_js_loads_stats_taxonomy_and_keeps_tiers_separate():
    js = (SITE / "assets" / "app.js").read_text(encoding="utf-8")
    assert 'fetch("data/stats_taxonomy.json"' in js
    assert "modelTier(m) === TIER" in js
    assert "capability_axis_bootstrap_ci95" in js
    assert "seedPolicyBadgeHTML" in js
    assert "taxonomyDetailsHTML" in js


def test_stats_taxonomy_sidecar_covers_all_leaderboard_models():
    lb = json.loads((SITE / "data" / "leaderboard.json").read_text(encoding="utf-8"))
    stax = json.loads((SITE / "data" / "stats_taxonomy.json").read_text(encoding="utf-8"))
    assert lb["leaderboard_tiers"]["policy"]
    missing = [m["row_id"] for m in lb["models"] if m.get("row_id") not in stax["models"]]
    assert missing == []


def test_leaderboard_browser_renders_tiers_cis_badges_and_taxonomy():
    playwright = pytest.importorskip("playwright.sync_api")

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=str(SITE)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with playwright.sync_playwright() as runtime:
            browser = runtime.chromium.launch(
                args=os.environ.get("ARENA_STUDIO_BROWSER_ARGS", "").split()
            )
            page = browser.new_page(viewport={"width": 1440, "height": 1000})
            errors: list[str] = []
            page.on("pageerror", lambda err: errors.append(str(err)))
            base = f"http://127.0.0.1:{server.server_port}/"
            page.goto(base + "leaderboard.html", wait_until="networkidle")

            # Default tier reflects published data (self_reported when 0 verified rows exist).
            self_btn = page.locator('#tier-toggle button[data-tier="self_reported"]')
            ver_btn = page.locator('#tier-toggle button[data-tier="verified"]')
            assert self_btn.get_attribute("aria-pressed") == "true"
            assert ver_btn.get_attribute("aria-pressed") == "false"

            # 95% bootstrap CIs, exploratory badges, and failure-taxonomy drawers render.
            assert page.locator("#lb-container .ci-band").count() > 0
            assert page.locator("#lb-container .badge-exploratory").count() > 0
            assert page.locator("#lb-container .lb-taxonomy").count() > 0

            # Expanding a failure taxonomy drawer displays stacked segments and rates.
            first_tax = page.locator("#lb-container .lb-taxonomy").first
            first_tax.locator("summary").click()
            assert first_tax.locator(".taxonomy-bar .taxonomy-seg").count() > 0
            assert first_tax.locator(".taxonomy-legend .taxonomy-chip").count() > 0

            # Switching to Verified (Held-Out) never blends self-reported rows.
            ver_btn.click()
            assert ver_btn.get_attribute("aria-pressed") == "true"
            assert page.locator("#lb-container tr.lb-primary").count() == 0
            assert page.locator("#lb-container .empty-tier-panel").count() == 1

            # Empty-panel button switches cleanly back to Self-Reported.
            page.locator('#lb-container button[data-switch-tier="self_reported"]').click()
            assert self_btn.get_attribute("aria-pressed") == "true"
            assert page.locator("#lb-container tr.lb-primary").count() > 0
            assert not errors
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
