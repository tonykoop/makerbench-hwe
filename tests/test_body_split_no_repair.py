"""#1197: splitting a scene into bodies must never fill holes or invent faces."""

from __future__ import annotations

from pathlib import Path
import re

import numpy as np
import trimesh

from makerbench import geometry as geo

REPO = Path(__file__).resolve().parents[1]


def _open_box(offset: float) -> trimesh.Trimesh:
    """A closed box with its +Z cap removed (a one-quad hole)."""
    box = trimesh.creation.box(extents=(10.0, 10.0, 10.0))
    keep = box.face_normals[:, 2] < 0.9
    opened = trimesh.Trimesh(box.vertices, box.faces[keep], process=True)
    opened.apply_translation([offset, 0.0, 0.0])
    assert not opened.is_watertight
    return opened


def _two_body_scene() -> trimesh.Trimesh:
    closed = trimesh.creation.box(extents=(10.0, 10.0, 10.0))
    sheet = trimesh.Trimesh(
        vertices=[[0, 0, 0], [5, 0, 0], [5, 5, 0], [0, 5, 0]],
        faces=[[0, 1, 2], [0, 2, 3]],
    )
    sheet.apply_translation([60.0, 0.0, 0.0])
    return trimesh.util.concatenate([closed, _open_box(30.0), sheet])


def test_split_bodies_keeps_open_shells_open() -> None:
    bodies = geo.split_bodies(_two_body_scene())
    assert len(bodies) == 3
    assert sorted(b.is_watertight for b in bodies) == [False, False, True]
    # The default trimesh behaviour this guards against: repair fills the quad holes.
    repaired = _two_body_scene().split(only_watertight=False)
    assert sum(b.is_watertight for b in repaired) > 1


def test_load_scene_reports_open_bodies_as_not_watertight(tmp_path: Path) -> None:
    path = tmp_path / "scene.stl"
    _two_body_scene().export(path)
    parts = geo.load_scene(str(path))
    assert len(parts) == 3
    assert sum(geo.is_watertight(p.mesh) for p in parts) == 1


def test_split_bodies_preserves_closed_multi_body_assemblies() -> None:
    a = trimesh.creation.box(extents=(10.0, 10.0, 10.0))
    b = trimesh.creation.icosphere(subdivisions=2, radius=4.0)
    b.apply_translation([30.0, 0.0, 0.0])
    bodies = geo.split_bodies(trimesh.util.concatenate([a, b]))
    assert len(bodies) == 2 and all(x.is_watertight for x in bodies)
    assert np.isclose(sum(abs(x.volume) for x in bodies), a.volume + b.volume, rtol=1e-6)


def test_no_grader_split_uses_trimesh_repair_default() -> None:
    """Every body split in the package must pass repair=False explicitly."""
    offenders = []
    for path in (REPO / "makerbench").rglob("*.py"):
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"\.split\(\s*only_watertight\s*=", line) and "repair=False" not in line:
                offenders.append(f"{path.relative_to(REPO)}:{lineno}")
    assert offenders == []
