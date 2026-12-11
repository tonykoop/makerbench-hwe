"""Locks for the evaluator guide, site/run.html (S4).

The page gives three separate paths (smoke test, full public protocol, held-out
official submission), a "what is not final yet" box and a cite block. Every
version, count and image name on it is prerendered by site/build_data.py from
the suite manifest, pyproject.toml, CITATION.cff and challenges.json. Every
command block is either listed in VERIFIED_COMMANDS below (run verbatim in a
clean clone for the PR that added it) or marked data-not-run with a reason.
"""

from __future__ import annotations

import importlib.util
import json
import re
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
MANIFEST = ROOT / "suites" / "makerbench_verified_v1.json"

_spec = importlib.util.spec_from_file_location("site_build_data_s4", SITE / "build_data.py")
build_data = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build_data)

_nav_spec = importlib.util.spec_from_file_location("site_navigation_s4", SITE / "navigation.py")
navigation = importlib.util.module_from_spec(_nav_spec)
_nav_spec.loader.exec_module(navigation)

_links_spec = importlib.util.spec_from_file_location("site_check_links_s4", SITE / "check_links.py")
check_links = importlib.util.module_from_spec(_links_spec)
_links_spec.loader.exec_module(check_links)

# Command blocks run verbatim, in order, in a fresh clone (Python 3.12.3, local
# referee image build) for the PR that added this page. Source = what the block
# exercises; a new block must be run and added here, or carry data-not-run.
VERIFIED_COMMANDS = {
    "smoke-install": "git clone + venv + requirements.lock + editable install (docs/QUICKSTART.md rung 1)",
    "smoke-demo": "makerbench reproduce-demo (makerbench/cli.py)",
    "smoke-arena": "QUICKSTART rung 1, run by .github/workflows/quickstart-smoke.yml",
    "smoke-eval": "makerbench-eval --model stub (makerbench/eval_suite.py, pyproject console script)",
    "ref-pull": "docker pull by manifest digest + scripts/run_referee_docker.sh check-env",
    "ref-check": "scripts/run_referee_docker.sh eval-script on the stub candidate from smoke-eval",
    "inspect-mock": "inspect eval on makerbench/adapters/inspect_ai.py with Inspect's mockllm",
    "core-baseline": "makerbench run with agents/baseline_agent.py (no API key)",
    "cite-bibtex": "BibTeX rendered from CITATION.cff by site/build_data.py (not a command)",
}


def _page() -> str:
    return (SITE / "run.html").read_text(encoding="utf-8")


def _manifest() -> dict:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def _block(name: str, page: str | None = None) -> str:
    m = re.search(rf"<!-- prerender:{name} -->(.*?)<!-- /prerender:{name} -->", page or _page(), re.S)
    assert m, f"prerender block {name!r} missing from run.html"
    return m[1]


def _section(section_id: str, page: str | None = None) -> str:
    page = page or _page()
    m = re.search(rf'<section id="{section_id}"[^>]*>(.*?)</section>', page, re.S)
    assert m, section_id
    return m[1]


class _Blocks(HTMLParser):
    """Collect <pre class="code"> blocks with their data-cmd / data-not-run attributes."""

    def __init__(self) -> None:
        super().__init__()
        self.blocks: list[dict] = []
        self._cur: dict | None = None

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if tag == "pre" and "code" in a.get("class", "").split() and "run-output" not in a.get("class", "").split():
            self._cur = {"cmd": a.get("data-cmd"), "not_run": a.get("data-not-run"), "text": ""}

    def handle_data(self, data):
        if self._cur is not None:
            self._cur["text"] += data

    def handle_endtag(self, tag):
        if tag == "pre" and self._cur is not None:
            self.blocks.append(self._cur)
            self._cur = None


def _command_blocks(html: str | None = None) -> list[dict]:
    parser = _Blocks()
    parser.feed(html or _page())
    return parser.blocks


# --------------------------------------------------------------------- wiring

def test_run_page_exists_and_is_linked_from_homepage_button_nav_and_sitemap():
    assert (SITE / "run.html").is_file()
    hero = _index().split('<div class="hero">', 1)[1].split("<!-- ============ PUBLIC EXPERIMENTS", 1)[0]
    assert '<a class="btn btn-primary" href="run.html">Run the benchmark →</a>' in hero
    assert ("Run", "run.html") in navigation.PRIMARY
    assert 'href="run.html" aria-current="page">Run</a>' in _page()
    assert "<loc>https://tonykoop.github.io/makerbench-hwe/run.html</loc>" in (SITE / "sitemap.xml").read_text()


def test_homepage_get_started_keeps_its_commands_and_links_to_the_full_guide():
    section = _index().split('<section id="get-started"', 1)[1].split("<details>", 1)[0]
    assert '<a href="run.html"><strong>Full evaluator guide →</strong></a>' in section


def test_run_page_links_resolve_with_the_link_checker():
    errors = [e for e in check_links.check_links(SITE) if e.startswith("run.html")]
    assert errors == []
    for frag in ("#smoke", "#public", "#official", "#not-final", "#cite"):
        assert f'href="{frag}"' in _page()


# ---------------------------------------------------------- three paths, apart

def test_three_paths_are_present_in_order_and_separate():
    page = _page()
    order = [page.index(f'<section id="{sid}"') for sid in ("smoke", "public", "official")]
    assert order == sorted(order)
    smoke, public, official = (_section(s) for s in ("smoke", "public", "official"))
    assert "<h2>Public smoke test</h2>" in smoke and "no API key" in smoke
    assert "<h2>Full public protocol</h2>" in public
    assert "<h2>Official held-out submission</h2>" in official
    smoke_cmds = {b["cmd"] for b in _command_blocks(smoke)}
    public_cmds = {b["cmd"] for b in _command_blocks(public)}
    assert smoke_cmds == {"smoke-install", "smoke-demo", "smoke-arena", "smoke-eval"}
    assert {"ref-pull", "ref-check", "eval-cli", "inspect-mock", "inspect-real", "core-baseline",
            "core-real"} == public_cmds
    # The smoke path never needs Docker, a model or a key; the official path has no commands.
    assert "$IMAGE" not in smoke and "docker" not in " ".join(b["text"] for b in _command_blocks(smoke))
    assert _command_blocks(official) == []
    assert "docs/LAB_SUBMISSION_PROTOCOL.md" in official


def test_every_command_block_is_verified_or_marked_not_run():
    blocks = _command_blocks()
    ids = [b["cmd"] for b in blocks]
    assert all(ids), "every command block needs a data-cmd id"
    assert len(ids) == len(set(ids))
    for b in blocks:
        if b["cmd"] in VERIFIED_COMMANDS:
            assert not b["not_run"], b["cmd"]
            assert "<" not in b["text"] or b["cmd"] == "cite-bibtex", f"{b['cmd']} has a placeholder"
        else:
            assert b["not_run"], f"{b['cmd']} is neither verified nor marked data-not-run"
            assert b["text"].lstrip().startswith("# Not run for this page:"), b["cmd"]
    assert set(VERIFIED_COMMANDS) <= set(ids), "a verified command was removed from the page"


def test_commands_match_the_code_they_call():
    text = "\n".join(b["text"] for b in _command_blocks())
    pyproject = (ROOT / "pyproject.toml").read_text()
    assert 'makerbench-eval = "makerbench.eval_suite:main"' in pyproject
    assert '"verified-v1-missions"' in (ROOT / "makerbench" / "eval_suite.py").read_text()
    adapter = (ROOT / "makerbench" / "adapters" / "inspect_ai.py").read_text()
    for task in re.findall(r"inspect_ai\.py@(\w+)", text):
        assert f"def {task}(" in adapter, task
    for agent in re.findall(r"agents/(\w+\.py)", text):
        assert (ROOT / "agents" / agent).is_file(), agent
    script = (ROOT / "scripts" / "run_referee_docker.sh").read_text()
    for sub in re.findall(r"run_referee_docker\.sh (\S+)", text):
        assert re.search(rf"^\s*{re.escape(sub)}(\|[\w-]+)*\)", script, re.M) or f"|{sub})" in script, sub
    # The referee script is not executable in git, so the page calls it through bash.
    assert "bash scripts/run_referee_docker.sh" in text
    assert re.search(r"(?<!bash )scripts/run_referee_docker\.sh", text) is None
    # One-line image swap: IMAGE is assigned once and every Referee call uses it.
    ref = _manifest()["referee_container"]
    pull_ref = f"{ref['image']}@{ref['pinned_digest']}"
    assert text.count(f"IMAGE={pull_ref}\ndocker pull \"$IMAGE\"") == 1
    assert pull_ref in (ROOT / "docs/LAB_SUBMISSION_PROTOCOL.md").read_text()
    assert text.count('"$IMAGE"') >= 5


# ----------------------------------------------------------- values from data

def test_versions_counts_and_image_come_from_manifest_and_pyproject():
    manifest = _manifest()
    facts = _block("run-facts")
    assert f"<code>{manifest['suite_id']}</code> v{manifest['suite_version']}" in facts
    assert manifest["status"].replace("_", " ") in facts
    assert f"{len(manifest['core_dfm_tasks'])} core tasks + {len(manifest['mission_challenges'])} mission challenges" in facts
    assert f"<code>{manifest['referee_container']['image']}</code>" in facts
    py = build_data.read_pyproject_facts()
    assert py["version"] and f"<code>{py['name']}</code> {py['version']}" in facts
    assert f"Python {py['requires-python'].replace('>', '&gt;')}" in facts
    assert re.search(r'^version = "' + re.escape(py["version"]) + '"', (ROOT / "pyproject.toml").read_text(), re.M)
    for t in manifest["core_dfm_tasks"]:
        assert f"<code>{t['id']}</code>" in _block("run-core-tasks")
    live = [m["id"] for m in manifest["mission_challenges"] if m["status"] == "live"]
    assert re.findall(r"<code>([^<]+)</code>", _block("run-missions")) == live
    seeds = ", ".join(str(s) for s in manifest["seed_policy"]["public_dev_seeds"])
    assert f"<code>{seeds}</code>" in _block("run-seeds")


def test_committed_blocks_equal_a_fresh_render():
    payload = json.loads((SITE / "data" / "leaderboard.json").read_text())
    for name, html in build_data.run_page_blocks(payload).items():
        assert _block(name) == html, name


def test_not_final_box_states_the_pinned_digest_status_from_the_manifest():
    manifest = _manifest()
    box = _block("run-not-final")
    ref = manifest["referee_container"]
    if ref.get("pinned_digest") is None:
        assert "Referee image not pinned" in box and "<code>pinned_digest: null</code>" in box
        assert "digest-pin" in box
    else:
        assert ref["pinned_digest"] in box and "Referee image pinned" in box
    assert manifest["status"].replace("_", " ") in box and manifest["suite_version"] in box

    payload = {"leaderboard_tiers": {"verified": {"n_models": 0}}}
    unpinned = dict(manifest, referee_container=dict(ref, pinned_digest=None))
    unpinned_blocks = build_data.run_page_blocks(payload, manifest=unpinned, challenges={}, pyproject={}, citation=None)
    assert unpinned_blocks["run-image-ref"] == ref["image"]
    assert "pulls the tag" in unpinned_blocks["run-not-final"]
    pinned = dict(manifest, referee_container=dict(ref, image="ghcr.io/x/referee:v1.0.0",
                                                    pinned_digest="sha256:" + "a" * 64),
                  status="frozen", suite_version="1.0.0")
    html = build_data.run_page_blocks(payload, manifest=pinned, challenges={}, pyproject={}, citation=None)
    box = html["run-not-final"]
    assert "Referee image pinned" in box and "sha256:" + "a" * 64 in box
    assert "not pinned" not in box and "pinned_digest: null" not in box
    assert "Suite status: frozen" in box and "v1.0.0" in box
    assert "sha256:" + "a" * 64 in html["run-facts"] and "no pinned digest" not in html["run-facts"]


def test_not_final_box_and_official_path_never_imply_official_results():
    payload = json.loads((SITE / "data" / "leaderboard.json").read_text())
    n = payload["leaderboard_tiers"]["verified"]["n_models"]
    if n == 0:
        assert "No official results yet" in _block("run-not-final")
        assert "No official results are published yet." in _block("run-official-status")
    with_rows = build_data.run_page_blocks({"leaderboard_tiers": {"verified": {"n_models": 2}}},
                                           challenges={}, citation=None)
    assert "2 official rows published" in with_rows["run-official-status"]
    assert "No official" not in with_rows["run-not-final"]


def test_limitations_come_from_published_frontier_rows():
    fm = build_data.build_frontier_missions(json.loads((SITE / "data" / "challenges.json").read_text()))
    box = _block("run-not-final")
    if fm["missions"]:
        assert "one run per cell" in box
        assert f"seed{'s' if len(fm['seeds']) != 1 else ''} {', '.join(map(str, fm['seeds']))}" in box
    for model, evidence in fm["model_evidence"].items():
        if evidence != "declared_and_reported":
            assert f"Model id not reported back</strong> for {model}" in box or model in box


def test_cite_block_comes_from_citation_cff():
    cff = build_data.read_citation_cff()
    assert cff is not None, "CITATION.cff exists in the repo"
    raw = (ROOT / "CITATION.cff").read_text()
    assert f'version: "{cff["version"]}"' in raw
    cite = _block("run-cite")
    assert f"version = {{{cff['version']}}}" in cite
    assert "author  = {Koop, Tony}" in cite
    assert cff["url"] in cite
    assert build_data.run_page_blocks({}, challenges={}, citation=None)["run-cite"].startswith(
        '<p class="muted-note">No CITATION.cff')


def _index() -> str:
    return (SITE / "index.html").read_text(encoding="utf-8")
