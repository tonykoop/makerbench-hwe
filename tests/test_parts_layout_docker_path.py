"""The stock render and grade steps accept a multi-part (``parts/*.stl``) submission.

MED-UAV-01's output contract is ``parts/airframe.stl`` + ``parts/payload_hatch.stl`` +
``manifest.json`` with no top-level model. The render step and
``compile_and_grade_in_docker`` only looked for a top-level file, so the mission's own
reference baseline was rejected before it reached the Referee.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

import makerbench.mission_competition as mc
from makerbench.referee_cli import execute_candidate_script_isolated, locate_parts_layout_model

REPO_ROOT = Path(__file__).resolve().parents[1]
UAV_DIR = REPO_ROOT / "challenges" / "medical_headwind_delivery_uav"
UAV_BASELINE = UAV_DIR / "reference_baseline.py"
REFEREE_IMAGE = os.environ.get("MAKERBENCH_REFEREE_IMAGE_WITH_UAV", "")


def test_render_step_accepts_the_uav_reference_baseline(tmp_path):
    exported = execute_candidate_script_isolated(UAV_BASELINE, tmp_path / "build")
    model = Path(exported["model"])
    assert model == (tmp_path / "build" / "parts" / "airframe.stl").resolve()
    assert model.is_file() and (tmp_path / "build" / "parts" / "payload_hatch.stl").is_file()


def test_manifest_order_picks_the_model_and_top_level_layout_is_untouched(tmp_path):
    parts = tmp_path / "parts"
    parts.mkdir()
    for name in ("a_first_by_name.stl", "main_body.stl"):
        (parts / name).write_text("solid x\nendsolid x\n", encoding="utf-8")
    assert locate_parts_layout_model(tmp_path) == parts / "a_first_by_name.stl"
    (tmp_path / "manifest.json").write_text(
        json.dumps({"parts": {"body": "parts/main_body.stl", "lid": "parts/a_first_by_name.stl"}}), encoding="utf-8"
    )
    assert locate_parts_layout_model(tmp_path) == parts / "main_body.stl"
    (tmp_path / "manifest.json").write_text("not json", encoding="utf-8")
    assert locate_parts_layout_model(tmp_path) == parts / "a_first_by_name.stl"
    assert locate_parts_layout_model(tmp_path / "missing") is None
    empty = tmp_path / "empty"
    (empty / "parts").mkdir(parents=True)
    (empty / "parts" / "notes.txt").write_text("x", encoding="utf-8")
    assert locate_parts_layout_model(empty) is None


def test_symlinked_parts_are_never_followed(tmp_path):
    outside = tmp_path / "outside.stl"
    outside.write_text("solid x\nendsolid x\n", encoding="utf-8")
    build = tmp_path / "build"
    (build / "parts").mkdir(parents=True)
    (build / "parts" / "link.stl").symlink_to(outside)
    assert locate_parts_layout_model(build) is None
    linked = tmp_path / "linked"
    linked.mkdir()
    (linked / "parts").symlink_to(build / "parts", target_is_directory=True)
    assert locate_parts_layout_model(linked) is None


def _fake_docker(recorded: list, *, layout: str):
    class _Ok:
        returncode = 0
        stdout = "{}"
        stderr = ""

    def fake_run(cmd, **_kw):
        recorded.append(list(cmd))
        if "render-script" in cmd:
            stage = Path(next(a for a in cmd if a.endswith(":/work/artifacts")).split(":/work/artifacts")[0])
            if layout == "parts":
                (stage / "parts").mkdir()
                (stage / "parts" / "airframe.stl").write_text("solid x\nendsolid x\n", encoding="utf-8")
                (stage / "parts" / "payload_hatch.stl").write_text("solid x\nendsolid x\n", encoding="utf-8")
                (stage / "manifest.json").write_text(
                    json.dumps({"parts": {"airframe": "parts/airframe.stl", "payload_hatch": "parts/payload_hatch.stl"}}),
                    encoding="utf-8",
                )
            elif layout == "both":
                (stage / "parts").mkdir()
                (stage / "parts" / "airframe.stl").write_text("solid x\nendsolid x\n", encoding="utf-8")
                (stage / "candidate.stl").write_text("solid x\nendsolid x\n", encoding="utf-8")
            elif layout == "top":
                (stage / "candidate.step").write_text("ISO-10303-21;", encoding="utf-8")
        elif "grade" in cmd:
            out = Path(next(a for a in cmd if a.endswith(":/work/out")).split(":/work/out")[0])
            (out / "referee_report.json").write_text('{"verdict": "PASS", "mission_score": 100.0}\n', encoding="utf-8")
        return _Ok()

    return fake_run


def _grade(tmp_path, monkeypatch, layout: str) -> list[str]:
    cand = tmp_path / "candidate.py"
    cand.write_text("def build_candidate(out_dir):\n    pass\n", encoding="utf-8")
    bom = tmp_path / "bom.json"
    bom.write_text("{}\n", encoding="utf-8")
    recorded: list = []
    monkeypatch.setattr(mc.subprocess, "run", _fake_docker(recorded, layout=layout))
    rep = mc.compile_and_grade_in_docker(
        "medical_headwind_delivery_uav", cand, bom, tmp_path / "out", challenge_path=UAV_DIR / "challenge.json"
    )
    assert rep["verdict"] == "PASS"
    grade_cmd = recorded[-1]
    return grade_cmd


def test_grade_step_is_pointed_at_the_parts_model(tmp_path, monkeypatch):
    grade_cmd = _grade(tmp_path, monkeypatch, "parts")
    assert grade_cmd[grade_cmd.index("--model") + 1] == "/work/in_artifacts/parts/airframe.stl"


@pytest.mark.parametrize("layout,expected", [("top", "/work/in_artifacts/candidate.step"),
                                             ("both", "/work/in_artifacts/candidate.stl")])
def test_a_top_level_model_still_wins(tmp_path, monkeypatch, layout, expected):
    """Missions with a top-level model (every other mission) take exactly the path they did before."""
    grade_cmd = _grade(tmp_path, monkeypatch, layout)
    assert grade_cmd[grade_cmd.index("--model") + 1] == expected


def test_no_model_at_all_is_still_an_error(tmp_path, monkeypatch):
    with pytest.raises(RuntimeError, match="produced no .step, .stl, or .dxf"):
        _grade(tmp_path, monkeypatch, "none")


@pytest.mark.skipif(
    not REFEREE_IMAGE or shutil.which("docker") is None,
    reason="set MAKERBENCH_REFEREE_IMAGE_WITH_UAV to a local referee image built from this checkout",
)
def test_uav_reference_baseline_is_graded_through_the_stock_docker_path(tmp_path):
    """End to end in the real two-container flow: the reference baseline reaches the Referee and passes."""
    assert subprocess.run(["docker", "image", "inspect", REFEREE_IMAGE], capture_output=True).returncode == 0
    build = tmp_path / "host_build"
    execute_candidate_script_isolated(UAV_BASELINE, build)  # only to obtain the baseline's own bom.json
    rep = mc.compile_and_grade_in_docker(
        "medical_headwind_delivery_uav",
        UAV_BASELINE,
        build / "bom.json",
        tmp_path / "out",
        challenge_path=UAV_DIR / "challenge.json",
        docker_image=REFEREE_IMAGE,
    )
    assert rep["isolation_mode"] == "two-container-ro"
    assert set(rep["gates"]) == {"geometry_cots_cg", "flight_mission_energy", "wing_spar_fea", "payload_drop_bom"}
    assert all(g["status"] == "pass" for g in rep["gates"].values()), rep["failures"]
    assert (rep["verdict"], rep["mission_score"]) == ("PASS", 100.0)
