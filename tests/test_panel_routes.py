"""Offline controls at the public runner boundary. No provider or Docker calls."""

import json
from pathlib import Path
import subprocess

import pytest

from makerbench import eval_suite as suite, mission_competition as competition, referee_cli
from makerbench.adapters import inspect_ai as adapter

LEGACY = "wrf_freeway_aero_pod"


def test_list_and_export_honor_turns(tmp_path, capsys):
    args = ["--challenges", LEGACY, "--max-turns", "2"]
    dest = tmp_path / "dataset"
    suite.main([*args, "--export-inspect-jsonl", str(dest)])
    capsys.readouterr()
    suite.main([*args, "--list-samples"])
    listed = json.loads(capsys.readouterr().out)
    exported = [json.loads(line) for line in dest.read_text().splitlines()]
    assert len(listed) == len(exported) == 3
    assert {s["metadata"]["max_turns"] for s in listed + exported} == {2}


def test_raw_reply_format_is_explicit():
    entrant = competition.CompetitionEntrant("test", "test", "agy")
    args = (entrant, "arbitrary wording", "dummy", ".", 60)
    assert "fenced blocks" in competition._build_entrant_cmd(*args)[2]
    prompt = competition._build_entrant_cmd(*args, reply_format="raw-json")[2]
    assert "raw JSON" in prompt and "fenced" not in prompt
    with pytest.raises(ValueError):
        competition._build_entrant_cmd(*args, reply_format="unknown")


def test_resolve_challenge_directory():
    spec = adapter.CHALLENGES_ROOT / LEGACY / "challenge.json"
    for selector in (LEGACY, str(spec), str(spec.parent)):
        assert referee_cli._resolve_challenge_json(selector) == spec


@pytest.mark.parametrize("selector", ["last_voyage", "renamed.json", "folder"])
def test_script_boundary_refuses_data_before_launch(tmp_path, monkeypatch, selector):
    def forbidden(*args, **kwargs):
        pytest.fail("attempted script dispatch")

    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    path = tmp_path / selector
    if selector == "folder":
        path.mkdir()
    if selector != "last_voyage":
        (path / "challenge.json" if path.is_dir() else path).write_text(
            json.dumps({"domain": "toy-ship-recovery"})
        )
    with pytest.raises(ValueError, match="JSON"):
        competition.compile_and_grade_in_docker(
            selector if selector == "last_voyage" else str(path),
            Path("dummy"),
            Path("dummy"),
            tmp_path / "out",
        )
    assert not (tmp_path / "out").exists()


def test_shell_guard_for_data_ids_and_renamed_specs(tmp_path):
    from makerbench.mission_routes import DOMAINS

    wrapper = Path(__file__).resolve().parents[1] / "scripts/run_referee_docker.sh"
    guard = wrapper.read_text().split("reject_data_only_challenge() {", 1)[1].split("\n}", 1)[0]
    script = "reject_data_only_challenge() {" + guard + '\n}\nreject_data_only_challenge "$1"'

    def check(selector):
        return subprocess.run(["bash", "-c", script, "test", str(selector)]).returncode

    assert check(LEGACY) == 0
    for cid, domain in DOMAINS.items():
        assert check(cid) == 2
        for key, value in [("challenge_id", cid), ("domain", domain)]:
            (tmp_path / "challenge.json").write_text(json.dumps({key: value}))
            assert check(tmp_path) == 2
            assert check(tmp_path / "challenge.json") == 2
