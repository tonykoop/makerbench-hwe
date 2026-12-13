#!/usr/bin/env python3
"""Fail when committed ``site/data`` outputs drift from ``site/build_data.py``.

The check builds the site-data payloads into a temporary directory and compares
only the files owned by ``build_data.py``. Curated inputs such as
``failure_gallery.json`` and separately generated reports are left alone.
"""

from __future__ import annotations

import argparse
import filecmp
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
SITE_DATA_DIR = Path("site/data")

GENERATED_TOP_LEVEL = frozenset(
    {
        "domains.json",
        "explorer.json",
        "findings.json",
        "get_started.json",
        "inspect.json",
        "leaderboard.json",
        "matchups.json",
        "run-library.json",
        "stats_taxonomy.json",
    }
)
GENERATED_DIRS = ("archive", "badges", "models", "tasks")
BUILD_DATA_INPUTS = ("meshes.json", "opportunity-matrix.json")

# Generated *HTML page* trees, the source of truth for which is commit-and-check
# (same as site/data): build_data.py renders one index.html per model and per
# task, and the committed pages must match a fresh build. Pages.yml rebuilds on
# deploy, which masks committed staleness — so without this guard the repo (and
# any non-Pages mirror) can show wrong/missing model+task pages (#224).
GENERATED_PAGE_TREES = ("models", "tasks")

# The landing page carries prerendered static leaderboard/hero/track blocks
# between `<!-- prerender:* -->` markers (mb#670). It is commit-and-check like
# the trees above: the committed file must byte-match a fresh build, so the
# static no-JS fallback can never drift from data/leaderboard.json.
PRERENDERED_INDEX = "index.html"


@dataclass(frozen=True)
class DriftReport:
    changed: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    extra: tuple[str, ...] = ()

    @property
    def has_drift(self) -> bool:
        return bool(self.changed or self.missing or self.extra)

    def format(self) -> str:
        if not self.has_drift:
            return "site/data and site/{models,tasks} are current with site/build_data.py."
        lines = [
            "Committed site outputs drifted from site/build_data.py.",
            "Run `python site/build_data.py` and commit the regenerated files.",
        ]
        if self.changed:
            lines.append("Changed files:")
            lines.extend(f"  - {path}" for path in self.changed)
        if self.missing:
            lines.append("Missing committed files:")
            lines.extend(f"  - {path}" for path in self.missing)
        if self.extra:
            lines.append("Stale committed files:")
            lines.extend(f"  - {path}" for path in self.extra)
        return "\n".join(lines)


def _copy_build_inputs(
    source_data: Path, generated_data: Path, *, copy_archive: bool = True
) -> None:
    for name in BUILD_DATA_INPUTS:
        src = source_data / name
        if src.exists():
            dst = generated_data / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    archive_src = source_data / "archive"
    if copy_archive and archive_src.exists():
        shutil.copytree(archive_src, generated_data / "archive", dirs_exist_ok=True)


def _run_build_data(repo_root: Path, generated_site: Path, *, copy_archive: bool = True) -> None:
    generated_data = generated_site / "data"
    source_site = repo_root / "site"
    source_data = source_site / "data"
    _copy_build_inputs(source_data, generated_data, copy_archive=copy_archive)
    cmd = [
        sys.executable,
        str(source_site / "build_data.py"),
        "--results-dir",
        str(repo_root / "results"),
        "--registry",
        str(repo_root / "tasks" / "registry.json"),
        "--out",
        str(generated_data / "leaderboard.json"),
        "--badge-dir",
        str(generated_data / "badges"),
        "--og-dir",
        str(generated_site / "assets" / "og"),
        "--archive-dir",
        str(generated_data / "archive"),
        "--model-pages-dir",
        str(generated_site / "models"),
        "--task-pages-dir",
        str(generated_site / "tasks"),
        "--data-models-dir",
        str(generated_data / "models"),
        "--data-tasks-dir",
        str(generated_data / "tasks"),
        "--blog-dir",
        str(source_site / "blog"),
        "--gallery",
        str(source_data / "failure_gallery.json"),
        "--findings-out",
        str(generated_data / "findings.json"),
        "--index-html",
        str(source_site / PRERENDERED_INDEX),
        "--index-html-out",
        str(generated_site / PRERENDERED_INDEX),
    ]
    subprocess.run(cmd, cwd=repo_root, check=True)


def generated_site_data_files(data_dir: Path) -> set[str]:
    """Return ``site/data``-relative files owned by ``site/build_data.py``."""
    files: set[str] = set()
    for name in GENERATED_TOP_LEVEL:
        path = data_dir / name
        if path.exists():
            files.add(name)
    for dirname in GENERATED_DIRS:
        root = data_dir / dirname
        if not root.exists():
            continue
        for path in root.rglob("*"):
            if path.is_file():
                files.add(path.relative_to(data_dir).as_posix())
    return files


def _diff_trees(
    committed_root: Path,
    generated_root: Path,
    listing,
    *,
    prefix: str,
) -> tuple[list[str], list[str], list[str]]:
    """Compare a committed vs freshly-built file set, returning (changed, missing, extra)."""
    committed = listing(committed_root)
    generated = listing(generated_root)
    common = committed & generated
    changed = [
        f"{prefix}{path}"
        for path in common
        if not filecmp.cmp(committed_root / path, generated_root / path, shallow=False)
    ]
    missing = [f"{prefix}{path}" for path in (generated - committed)]
    extra = [f"{prefix}{path}" for path in (committed - generated)]
    return changed, missing, extra


def _page_tree_files(root: Path) -> set[str]:
    """Return ``root``-relative HTML page files (one index.html per model/task)."""
    if not root.exists():
        return set()
    return {p.relative_to(root).as_posix() for p in root.rglob("*.html") if p.is_file()}


def compare_site_data(committed_data: Path, generated_data: Path) -> DriftReport:
    changed, missing, extra = _diff_trees(
        committed_data, generated_data, generated_site_data_files, prefix="site/data/"
    )
    return DriftReport(
        changed=tuple(sorted(changed)),
        missing=tuple(sorted(missing)),
        extra=tuple(sorted(extra)),
    )


def compare_site_pages(committed_site: Path, generated_site: Path) -> DriftReport:
    changed: list[str] = []
    missing: list[str] = []
    extra: list[str] = []
    for tree in GENERATED_PAGE_TREES:
        c, m, e = _diff_trees(
            committed_site / tree,
            generated_site / tree,
            _page_tree_files,
            prefix=f"site/{tree}/",
        )
        changed += c
        missing += m
        extra += e
    return DriftReport(
        changed=tuple(sorted(changed)),
        missing=tuple(sorted(missing)),
        extra=tuple(sorted(extra)),
    )


def compare_prerendered_index(committed_site: Path, generated_site: Path) -> DriftReport:
    """Fail if the committed landing page's static prerender blocks are stale.

    build_data.py rewrites site/index.html in place between the prerender
    markers (mb#670); the drift build re-renders it from the committed file
    into a temp tree, so any divergence from data/leaderboard.json shows up
    as a byte mismatch here.
    """
    committed = committed_site / PRERENDERED_INDEX
    generated = generated_site / PRERENDERED_INDEX
    label = f"site/{PRERENDERED_INDEX}"
    if not generated.exists():
        return DriftReport(changed=(), missing=(label,), extra=())
    if not filecmp.cmp(committed, generated, shallow=False):
        return DriftReport(changed=(label,), missing=(), extra=())
    return DriftReport(changed=(), missing=(), extra=())


REQUIRED_DETAIL_PAGES = (
    "matchups.html",
    "landscape.html",
    "tasks.html",
    "arena.html",
    "charts.html",
    "leaderboard.html",
    "run.html",
)


def compare_static_pages(committed_site: Path, generated_site: Path) -> DriftReport:
    """Check shared headers and detect missing required detail templates."""
    expected = set(REQUIRED_DETAIL_PAGES)
    for root in (committed_site, generated_site):
        expected.update(p.relative_to(root).as_posix() for p in root.glob("*.html"))
        for folder in ("blog", "replays"):
            expected.update(p.relative_to(root).as_posix() for p in (root / folder).glob("*.html"))
    expected.discard(PRERENDERED_INDEX)  # Compared separately for compatibility.
    changed, missing = [], []
    for name in sorted(expected):
        committed, generated = committed_site / name, generated_site / name
        label = f"site/{name}"
        if not committed.is_file() or not generated.is_file():
            missing.append(label)
        elif not filecmp.cmp(committed, generated, shallow=False):
            changed.append(label)
    return DriftReport(changed=tuple(changed), missing=tuple(missing))


def check_build_data_drift(repo_root: Path = REPO_ROOT) -> DriftReport:
    repo_root = repo_root.resolve()
    with tempfile.TemporaryDirectory(prefix="makerbench-site-data-") as tmp:
        generated_site = Path(tmp) / "site"
        _run_build_data(repo_root, generated_site)
        data = compare_site_data(
            repo_root / SITE_DATA_DIR,
            generated_site / "data",
        )
        pages = compare_site_pages(repo_root / "site", generated_site)
        index = compare_prerendered_index(repo_root / "site", generated_site)
        navigation = compare_static_pages(repo_root / "site", generated_site)
        return DriftReport(
            changed=tuple(
                sorted(data.changed + pages.changed + index.changed + navigation.changed)
            ),
            missing=tuple(
                sorted(data.missing + pages.missing + index.missing + navigation.missing)
            ),
            extra=tuple(sorted(data.extra + pages.extra + index.extra + navigation.extra)),
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=REPO_ROOT,
        help="Repository root to check (default: inferred from this script).",
    )
    args = parser.parse_args(argv)

    report = check_build_data_drift(args.repo_root)
    print(report.format())
    return 1 if report.has_drift else 0


if __name__ == "__main__":
    raise SystemExit(main())
