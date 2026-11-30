"""#1197: splitting a scene into bodies must never fill holes or invent faces."""

from __future__ import annotations

from pathlib import Path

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


def test_no_grader_split_bypasses_split_bodies() -> None:
    """Every mesh split in the package goes through geometry.split_bodies (#1197).

    Syntax-aware: any ``.split(...)`` call passing trimesh's ``only_watertight`` or ``repair``
    keyword, on one line or several, outside geometry.py is an offender. A bare
    ``mesh.split()`` cannot be told apart from ``str.split()`` statically, so call sites
    are also exercised behaviourally by the open-shell and face-contact tests below.
    """
    import ast

    offenders = []
    for path in (REPO / "makerbench").rglob("*.py"):
        if path.name == "geometry.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "split"
                    and any(k.arg in {"only_watertight", "repair"} for k in node.keywords)):
                offenders.append(f"{path.relative_to(REPO)}:{node.lineno}")
    assert offenders == []


def _stacked_boxes() -> list[trimesh.Trimesh]:
    """Two parts that touch face to face (a soundboard on a hull): legitimate, both closed."""
    hull = trimesh.creation.box(bounds=[(0, 0, 0), (50, 20, 10)])
    board = trimesh.creation.box(bounds=[(0, 0, 10), (50, 20, 12)])
    return [hull, board]


def test_parts_touching_face_to_face_stay_two_closed_bodies(tmp_path: Path) -> None:
    path = tmp_path / "stacked.stl"
    trimesh.util.concatenate(_stacked_boxes()).export(path)
    loaded = trimesh.load(str(path), force="mesh")
    # The artefact being handled: split() peels the shared face off both parts.
    raw = loaded.split(only_watertight=False, repair=False)
    assert len(raw) == 4 and sum(b.is_watertight for b in raw) == 0
    bodies = geo.split_bodies(loaded)
    assert len(bodies) == 2 and all(b.is_watertight for b in bodies)
    assert sorted(round(float(b.volume), 6) for b in bodies) == [2000.0, 10000.0]
    parts = geo.load_scene(str(path))
    assert len(parts) == 2 and all(geo.is_watertight(p.mesh) for p in parts)


def test_an_open_part_is_not_closed_by_a_sheet_elsewhere() -> None:
    """A loose sheet only re-attaches where it exactly closes a boundary."""
    stray = trimesh.Trimesh(
        vertices=[[100, 0, 10], [110, 0, 10], [110, 10, 10], [100, 10, 10]],
        faces=[[0, 1, 2], [0, 2, 3]],
    )
    bodies = geo.split_bodies(trimesh.util.concatenate([_open_box(0.0), stray]))
    assert len(bodies) == 2 and not any(b.is_watertight for b in bodies)


def test_three_parts_stacked_face_to_face_stay_three_closed_bodies(tmp_path: Path) -> None:
    """#1202 review: a middle part with two shared interfaces must close too."""
    boxes = [trimesh.creation.box(bounds=[(0, 0, 10 * k), (50, 20, 10 * (k + 1))]) for k in range(3)]
    path = tmp_path / "three.stl"
    trimesh.util.concatenate(boxes).export(path)
    bodies = geo.split_bodies(trimesh.load(str(path), force="mesh"))
    assert len(bodies) == 3 and all(b.is_watertight and b.is_winding_consistent for b in bodies)
    assert [round(float(b.volume), 6) for b in bodies] == [10000.0] * 3


def test_touching_parts_are_never_fused_into_one_body(tmp_path: Path) -> None:
    """The two halves' open shells must not close each other: only twin sheets re-attach."""
    path = tmp_path / "stacked.stl"
    trimesh.util.concatenate(_stacked_boxes()).export(path)
    bodies = geo.split_bodies(trimesh.load(str(path), force="mesh"))
    assert sorted(round(float(b.volume), 6) for b in bodies) == [2000.0, 10000.0]

