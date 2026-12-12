"""Offline checks of the wrapper's argument handling before any container call."""

import subprocess
import sys
from pathlib import Path

import pytest

WRAPPER = Path(__file__).resolve().parents[1] / "scripts" / "run_referee_docker.sh"


@pytest.fixture(params=["grade", "eval-script"])
def shell_run(request, tmp_path):
    # A PATH sentinel also intercepts the grade branch's final exec.
    sentinel = tmp_path / "docker"
    sentinel.write_text("#!/bin/sh\nexit 77\n")
    sentinel.chmod(0o700)
    (tmp_path / "spec.json").write_text(r'{"challenge\u005fid": "second\u005fgrowth"}')
    (tmp_path / "link.json").symlink_to("spec.json")
    (tmp_path / "other.json").write_text('{"challenge_id":"other"}')
    (tmp_path / "bom.json").touch()
    (tmp_path / "candidate.stl").touch()
    source = "--model" if request.param == "grade" else "--script"

    def run(challenge, split="public-dev", seed="0"):
        return subprocess.run(
            [
                "bash",
                str(WRAPPER),
                request.param,
                "--challenge",
                challenge,
                source,
                "candidate.stl",
                "--bom",
                "bom.json",
                "--out",
                "out",
                "--split",
                split,
                "--seed",
                seed,
            ],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            env={
                "PATH": f"{tmp_path}:{Path(sys.executable).parent}:/usr/bin:/bin",
                "TMPDIR": str(tmp_path),
                "MAKERBENCH_OFFICIAL_SEEDS_FILE": str(tmp_path / "absent"),
            },
        )

    return run


@pytest.mark.parametrize(
    "challenge", ["second_growth", "./second_growth/", "spec.json", "link.json"]
)
def test_growth_shell_checks_before_staging(tmp_path, shell_run, challenge):
    for split, seed in [("official-heldout", "0"), ("public-dev", "5")]:
        result = shell_run(challenge, split, seed)
        assert result.returncode == 2 and "public-dev" in result.stderr, result
        assert not (tmp_path / "out").exists()
    assert shell_run(challenge, seed="4").returncode == 77


def test_shell_symlink_bom_and_unrelated_seed(tmp_path, shell_run):
    (tmp_path / "bom.json").rename(tmp_path / "real.json")
    (tmp_path / "bom.json").symlink_to("real.json")
    rejected = shell_run("spec.json")
    assert rejected.returncode == 2 and "regular" in rejected.stderr
    assert shell_run("other.json", seed="5").returncode == 77
