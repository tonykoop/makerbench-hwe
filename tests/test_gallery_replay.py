"""Keep the synthetic player separate from films and results."""

import json
from pathlib import Path
import re

SITE = Path(__file__).resolve().parents[1] / "site"
REPLAY = SITE / "replays"


def test_standalone_resources():
    assert {str(p.relative_to(REPLAY)) for p in REPLAY.rglob("*") if p.is_file()} == {
        "art.js",
        "catalog.js",
        "index.html",
        "replay.css",
        "replay.js",
    }
    page = (REPLAY / "index.html").read_text()
    assert 'href="../grand-challenges.html"' in page
    assert 'href="#read-stories"' in page
    assert '<details id="transcript" open>' in page
    assert '<summary id="read-stories">' in page
    assert 'class="workspace" hidden' in page
    assert not re.search(r"<(?:video|audio|iframe)|films/|#films", page)
    assert (
        page.index('src="catalog.js"') < page.index('src="art.js"') < page.index('src="replay.js"')
    )


def test_transcripts_match_player():
    catalog = json.loads(
        (REPLAY / "catalog.js")
        .read_text()
        .removeprefix("const catalog = ")
        .strip()
        .removesuffix(";")
    )
    page = (REPLAY / "index.html").read_text()
    items = catalog["missions"] + catalog["variants"]
    assert "score" not in catalog and catalog["performance"] is catalog["qualification"] is None
    assert catalog["synthetic"] is True
    assert len({item["id"] for item in items}) == 12
    gallery = json.loads((SITE / "grand-challenges.json").read_text())
    for group in ("missions", "variants"):
        by_id = {r["id"]: r for r in gallery[group]}
        for item in catalog[group]:
            assert {"qualification", "performance", "score"}.isdisjoint(item)
            for field in ("title", "change", "parent"):
                assert item.get(field) == by_id[item["id"]].get(field)
    captions = [caption for item in items for caption in item["frames"]]
    assert len(captions) == 48
    assert re.findall(r"<li>(.*?)</li>", page) == captions
