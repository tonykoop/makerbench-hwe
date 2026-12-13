import hashlib
import json
from pathlib import Path

import pytest

from scripts.stage_pages import stage


def test_pinned_stage(tmp_path):
    src = tmp_path / "site"
    src.mkdir()
    index = src / "index.html"
    index.write_bytes(b"OK")
    (src / "private.py").write_text("private")
    (src / "report.json").write_text("unreviewed")
    manifest = dict(inherited={}, overlay={"site/index.html": hashlib.sha256(b"OK").hexdigest()})
    out = tmp_path / "public"
    assert stage(tmp_path, out, manifest) == 1
    assert list(out.iterdir()) == [out / "index.html"]
    with pytest.raises(ValueError):
        stage(tmp_path, out, manifest)
    index.write_text("change")
    with pytest.raises(ValueError):
        stage(tmp_path, tmp_path / "changed", manifest)
    assert not (tmp_path / "changed").exists()
    index.unlink()
    index.symlink_to("report.json")
    with pytest.raises(ValueError):
        stage(tmp_path, tmp_path / "linked", manifest)


@pytest.mark.parametrize(
    "name", ["site/a.py", "site/../x", "site/a.stl", "/tmp/file", "site/.hidden"]
)
def test_invalid(tmp_path, name):
    with pytest.raises(ValueError):
        stage(tmp_path, tmp_path / "out", dict(inherited={}, overlay={name: "x"}))


def test_real_snapshot(tmp_path):
    root = Path(__file__).resolve().parents[1]
    cfg = json.loads((root / "scripts/pages-preview.json").read_text())
    out = tmp_path / "out"
    assert len(cfg["overlay"]) == 61
    from scripts.stage_pages import regenerated_stage

    regenerated_stage(root, out, cfg)
    assert not list(out.rglob("*.py"))
    assert not list(out.rglob("*.stl"))
    for folder in ("models", "tasks"):
        for page in (out / folder).glob("*/index.html"):
            assert "data-mesh=" not in page.read_text(encoding="utf-8")
    for path in ["grand-challenges.html", "replays/index.html", "data/leaderboard.json"]:
        assert (out / path).read_bytes() == (root / "site" / path).read_bytes()


def test_clean_generated_set_and_static_boundary(tmp_path):
    from scripts.stage_pages import refreshed, shell_digest

    root = tmp_path / "work"
    clean = tmp_path / "clean"
    home = b"<html><!-- prerender:headline -->old<!-- /prerender:headline --></html>"
    cfg = {
        "inherited": {},
        "overlay": {"site/index.html": "frozen"},
        "shells": {"site/index.html": shell_digest(home)},
    }
    for dest in (clean, root / "site"):
        (dest / "data" / "models").mkdir(parents=True)
        (dest / "index.html").write_bytes(home.replace(b"old", b"new"))
        (dest / "data" / "models" / "new.json").write_text('{"model":{"name":"demo"}}')
    plan = refreshed(root, cfg, clean)
    assert stage(root, tmp_path / "out", plan) == 2
    assert (tmp_path / "out/data/models/new.json").is_file()
    (root / "site/data/models/stray.json").write_text("{}")
    with pytest.raises(ValueError, match="stale"):
        refreshed(root, cfg, clean)
    (root / "site/data/models/stray.json").unlink()
    (clean / "index.html").write_bytes(home + b"<script>")
    with pytest.raises(ValueError, match="shell"):
        refreshed(root, cfg, clean)
    (clean / "index.html").write_bytes(home)
    (clean / "data/models/new.json").write_text('{"model":{"solution_code":"dummy"}}')
    with pytest.raises(ValueError, match="unsafe"):
        refreshed(root, cfg, clean)


def test_real_regeneration(tmp_path):
    from scripts.stage_pages import regenerated_stage

    root = Path(__file__).resolve().parents[1]
    cfg = json.loads((root / "scripts/pages-preview.json").read_text())
    out = tmp_path / "fresh"
    regenerated_stage(root, out, cfg)
    for folder in ["models", "tasks", "data/models", "data/tasks", "data/badges", "assets/og"]:
        for item in (root / "site" / folder).rglob("*"):
            if item.is_file():
                assert (out / item.relative_to(root / "site")).read_bytes() == item.read_bytes()


def test_build_then_stage_new_entrant(tmp_path):
    """Reproduce Pages ordering with a new synthetic result in disposable input."""
    import runpy
    import shutil
    import subprocess
    import sys

    repo = Path(__file__).resolve().parents[1]
    for sub in (
        "site",
        "suites",
        "results",
        "tasks",
        "scripts",
        "docs",
        "challenges",
        "makerbench",
    ):
        shutil.copytree(
            repo / sub,
            tmp_path / sub,
            ignore=shutil.ignore_patterns("__pycache__", ".git", "*.pyc"),
        )
    make = runpy.run_path(str(repo / "tests/test_site_build_data.py"))["_write_run"]
    name = "synthetic-new-model"
    folder = tmp_path / "results" / name
    folder.mkdir()
    make(folder / "run.json", name, "high", 0.51)
    subprocess.run([sys.executable, "-B", "site/build_data.py"], cwd=tmp_path, check=True)
    subprocess.run(
        [sys.executable, "-B", "scripts/stage_pages.py", "published"], cwd=tmp_path, check=True
    )
    out = tmp_path / "published"
    for d in ("data/models", "models", "data/badges", "assets/og/models"):
        assert list((out / d).glob(name + "*")), d
    assert name in (out / "data/leaderboard.json").read_text()
    assert (out / "grand-challenges.html").read_bytes() == (
        repo / "site/grand-challenges.html"
    ).read_bytes()


def test_pages_excludes_even_pinned_legacy_mesh(tmp_path):
    src = tmp_path / "site" / "assets" / "meshes" / "example.stl"
    src.parent.mkdir(parents=True)
    src.write_bytes(b"test")
    oid = hashlib.sha1(b"blob 4\0test", usedforsecurity=False).hexdigest()
    cfg = {"inherited": {"site/assets/meshes/example.stl": oid}, "overlay": {}}
    with pytest.raises(ValueError, match="unexpected inherited type"):
        stage(tmp_path, tmp_path / "public", cfg)
    assert not (tmp_path / "public").exists()


def test_archive_rollover_preserves_reviewed_history(tmp_path):
    """A fresh generator knows only the new version. Pages must retain both."""
    import runpy

    from scripts.stage_pages import refreshed

    build = runpy.run_path(str(Path(__file__).resolve().parents[1] / "site/build_data.py"))
    root, clean = tmp_path / "work", tmp_path / "clean"
    site = root / "site"
    archive = site / "data/archive"
    build["write_archive"]({"benchmark_version": "0.1.0"}, archive)
    old = archive / "0.1.0.json"
    old_bytes = old.read_bytes()
    cfg = {
        "inherited": {},
        "overlay": {},
        "shells": {},
        "archive_snapshots": {"0.1.0.json": hashlib.sha256(old_bytes).hexdigest()},
    }
    for folder in (site, clean):
        payload = {"benchmark_version": "0.2.0", "benchmark_profile": "core"}
        build["write_archive"](payload, folder / "data/archive")
        build["write_json"](folder / "data/leaderboard.json", payload)
    out = tmp_path / "out"
    stage(root, out, refreshed(root, cfg, clean))
    published = out / "data/archive"
    index = json.loads((published / "index.json").read_bytes())
    assert index["latest"] == "0.2.0"
    assert [v["slug"] for v in index["versions"]] == ["0.2.0", "0.1.0"]
    assert (published / old.name).read_bytes() == old_bytes
    assert (published / "0.2.0.json").read_bytes() == (archive / "0.2.0.json").read_bytes()

    old.write_bytes(old_bytes + b" ")
    with pytest.raises(ValueError):
        stage(root, tmp_path / "changed", refreshed(root, cfg, clean))
    old.write_bytes(old_bytes)
    (archive / "0.3.0.json").write_bytes(old_bytes)
    with pytest.raises(ValueError):
        refreshed(root, cfg, clean)
