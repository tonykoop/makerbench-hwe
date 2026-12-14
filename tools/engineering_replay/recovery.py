"""Run from anywhere. Keep the runner and fixture together."""

import hashlib
import sys
import tempfile
import subprocess
from pathlib import Path


def invoke(*args, code=0):
    p = subprocess.run(
        [sys.executable, "-I", "-B", str(Path(__file__).parent / "runner.py"), *args],
        capture_output=True,
    )
    if p.returncode != code:
        raise RuntimeError((args, p.returncode, p.stderr))
    return p.stdout


def drill():
    invoke("doctor")
    invoke("verify")
    with tempfile.TemporaryDirectory(prefix="MakerBench offline ") as tmp:
        base = Path(tmp) / "reference"
        invoke("evaluate", base)
        result = invoke("report", base)
        for slot in range(1, 7):
            folder = Path(tmp) / str(slot)
            invoke("evaluate", folder, "--stop-after", str(slot), code=130)
            invoke("report", folder, code=1)
            invoke("evaluate", folder, "--resume")
            invoke("replay", folder)
            if invoke("report", folder) != result:
                raise ValueError(slot)
            (folder / "report.json").write_bytes(result + b" ")
            invoke("replay", folder, code=1)
        print(
            "6/6 checkpoints recovered, 6/6 altered reports refused.",
            hashlib.sha256(result).hexdigest(),
        )


if __name__ == "__main__":
    drill()
