"""Locks for commands the docs tell people to run.

- Every ``scripts/run_referee_docker.sh <command>`` shown in the docs is one the
  script accepts, and the script is committed executable.
- No doc or runner uses the ``makerbench/<task>`` Inspect form: with inspect-ai
  0.3.295 it finds no task. The entry point registers the bare task name.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "run_referee_docker.sh"
DOC_GLOBS = ("docs/*.md", "challenges/*/README.md", "README.md")


def _docs() -> dict[str, str]:
    return {
        str(p.relative_to(ROOT)): p.read_text(encoding="utf-8")
        for pattern in DOC_GLOBS
        for p in sorted(ROOT.glob(pattern))
    }


def _script_commands() -> set[str]:
    text = SCRIPT.read_text(encoding="utf-8")
    block = text.split('case "${CMD}" in', 1)[1]
    commands: set[str] = set()
    for label in re.findall(r"^  ([a-z|-]+)\)$", block, re.M):
        commands.update(label.split("|"))
    return commands


def test_every_documented_docker_command_exists():
    accepted = _script_commands()
    assert {"build", "check-env", "grade", "eval-script", "build-baseline"} <= accepted
    used: dict[str, set[str]] = {}
    for name, text in _docs().items():
        for command in re.findall(r"scripts/run_referee_docker\.sh\s+([a-z-]+)", text):
            used.setdefault(command, set()).add(name)
    assert "build-baseline" in used
    missing = {c: sorted(files) for c, files in used.items() if c not in accepted}
    assert not missing, f"docs use commands the script does not accept: {missing}"


def test_docker_script_is_committed_executable():
    mode = subprocess.run(
        ["git", "ls-files", "-s", "scripts/run_referee_docker.sh"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()[0]
    assert mode == "100755"


def test_build_baseline_only_takes_a_known_challenge_id():
    text = SCRIPT.read_text(encoding="utf-8")
    block = text.split("  build-baseline)", 1)[1].split("\n    ;;\n", 1)[0]
    # Read-only challenge mount, offline, and an id check before anything is mounted.
    assert "/work/challenges:ro" in block
    assert "--network=none" in block
    assert block.index("unknown challenge id") < block.index("docker run")


def test_no_prefixed_inspect_task_names():
    sources = dict(_docs())
    for path in (ROOT / "makerbench").rglob("*.py"):
        sources[str(path.relative_to(ROOT))] = path.read_text(encoding="utf-8")
    offenders = sorted(name for name, text in sources.items() if "makerbench/makerbench_" in text)
    assert not offenders, f"prefixed Inspect task name (finds no task) in: {offenders}"


def test_runner_task_names_are_defined_in_the_adapter():
    adapter = (ROOT / "makerbench" / "adapters" / "inspect_ai.py").read_text(encoding="utf-8")
    runner = (ROOT / "makerbench" / "eval_suite.py").read_text(encoding="utf-8")
    names = set(re.findall(r'"(makerbench_[a-z0-9_]+)"', runner.split("inspect_task_name", 1)[1]))
    assert names == {"makerbench_core_suite", "makerbench_verified_v1_missions"}
    for name in names:
        assert re.search(rf"@task\s*\ndef {name}\(", adapter), name


class _Stop(Exception):
    pass


def _stub_inspect(monkeypatch):
    """Minimal stand-ins so the task bodies run up to sample building without inspect-ai."""
    import sys
    import types

    names = {
        "inspect_ai": ["Task"],
        "inspect_ai.dataset": ["MemoryDataset", "Sample"],
        "inspect_ai.model": ["ChatMessageUser"],
        "inspect_ai.scorer": ["CORRECT", "INCORRECT", "Score", "accuracy", "scorer"],
        "inspect_ai.solver": ["generate", "solver"],
    }
    for module_name, attrs in names.items():
        module = types.ModuleType(module_name)
        for attr in attrs:
            setattr(module, attr, object())
        monkeypatch.setitem(sys.modules, module_name, module)


def test_inspect_tasks_accept_list_args_from_the_inspect_cli(monkeypatch):
    # `inspect eval ... -T seeds=0,1,2` (what makerbench-eval --harness inspect sends)
    # hands the task a list, not a comma string.
    from makerbench.adapters import inspect_ai as adapter

    _stub_inspect(monkeypatch)
    calls: list[dict] = []

    def capture(**kwargs):
        calls.append(kwargs)
        raise _Stop

    monkeypatch.setattr(adapter, "build_core_suite_samples", capture)
    try:
        adapter.makerbench_core_suite(
            challenges=["wrf_freeway_aero_pod", "wrf_hikers_pack_clip"], seeds=[0, 1]
        )
    except _Stop:
        pass
    assert calls[-1]["challenges"] == ["wrf_freeway_aero_pod", "wrf_hikers_pack_clip"]
    assert calls[-1]["seeds"] == "0,1"

    try:
        adapter.makerbench_verified_v1_missions(seeds=[0, 1, 2, 3, 4])
    except _Stop:
        pass
    assert calls[-1]["seeds"] == "0,1,2,3,4"
