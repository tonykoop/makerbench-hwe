"""Gallery contract. No build machinery or replay clicks may add result rows."""

import importlib.util
import json
from pathlib import Path

import pytest

SITE = Path(__file__).resolve().parents[1] / "site"
spec = importlib.util.spec_from_file_location("gallery_builder", SITE / "build_data.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)
gallery = builder.GALLERY
source = SITE / "grand-challenges.json"


@pytest.fixture
def catalog():
    return json.loads(source.read_text(encoding="utf-8"))


def test_static_gallery_and_replay_joins(catalog):
    path = Path("grand-challenges.html")
    rendered = gallery.render(source, builder.ROBOTS_META_TAG)
    assert builder.NAV.decorate_html(rendered, path) == (SITE / path).read_text(encoding="utf-8")
    replay = (SITE / "replays/catalog.js").read_text(encoding="utf-8")
    data = json.loads(replay.removeprefix("const catalog = ").strip().removesuffix(";"))
    assert data["synthetic"] is True and data["qualification"] is data["performance"] is None
    assert len(catalog["missions"]) == 5 and len(catalog["variants"]) == 7
    assert rendered.count('data-domain="Planetary Engineering"') == 3
    for group, items in catalog.items():
        by_id = {item["id"]: item for item in data[group]}
        assert by_id.keys() == {item["id"] for item in items}
        for item in items:
            story = item["id"]
            assert rendered.count(f'<article id="{story}"') == 1
            assert rendered.count(f'href="replays/index.html?story={story}"') == 1
            assert by_id[story].get("parent", by_id[story].get("code")) == item["concept_id"]
            if group == "variants":
                assert f"{item['title']} · {item['change']}" in rendered
    assert "docs/CONTRIBUTING_MISSIONS.md" in rendered
    home = (SITE / "index.html").read_text(encoding="utf-8")
    assert 'href="grand-challenges.html">Explore Grand Challenges' in home
    assert 'href="grand-challenges.html#planetary-engineering"' in home


@pytest.mark.parametrize(
    "field", ["score", "qualification", "performance", "solution", "issue_url"]
)
def test_unknown_fields_rejected(catalog, field):
    catalog["missions"][0][field] = "dummy"
    with pytest.raises(ValueError):
        gallery.validate(catalog)


@pytest.mark.parametrize(
    "field, value",
    [
        ("id", "fire_below"),
        ("id", "unknown"),
        ("concept_id", "E5"),
        ("domain", "Other"),
        ("issue", '1" onclick="dummy'),
        ("frames", ["one"]),
        ("strategies", ["first", {"payload": "second"}]),
    ],
)
def test_malformed_missions_rejected(catalog, field, value):
    catalog["missions"][0][field] = value
    with pytest.raises(ValueError):
        gallery.validate(catalog)


def test_missing_and_misrelated_variants_rejected(catalog):
    catalog["variants"][0]["parent"] = "onehand"
    with pytest.raises(ValueError, match="parent"):
        gallery.validate(catalog)
    catalog["variants"].pop(0)
    with pytest.raises(ValueError, match="missing"):
        gallery.validate(catalog)


def test_prose_and_attributes_are_escaped(catalog, tmp_path):
    row = catalog["variants"][0]
    sentinel = 'A <i>"B" & C</i>'
    for key in ("title", "change", "brief", "gate", "measure", "domain"):
        row[key] = sentinel
    row["frames"][0] = row["strategies"][0] = sentinel
    path = tmp_path / "example.json"
    path.write_text(json.dumps(catalog), encoding="utf-8")
    page = gallery.render(path, builder.ROBOTS_META_TAG)
    escaped = "A &lt;i&gt;&quot;B&quot; &amp; C&lt;/i&gt;"
    assert sentinel not in page
    assert f'data-domain="{escaped}"' in page
    assert f"<option>{escaped}</option>" in page
    assert f'aria-label="Open synthetic replay for {escaped} · {escaped}"' in page
    assert f"<li>{escaped}</li>" in page
    assert f"<p>{escaped}</p>" in page
