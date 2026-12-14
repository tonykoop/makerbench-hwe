"""Content identity for a declared offline replay. No model calls or solver invocation."""

import argparse
import hashlib
import json
import re
import stat
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def inventory(root):
    """Use an explicit input set so machine-local cache files never enter the digest."""
    files = [
        "runner.py",
        "turns.py",
        "observations.py",
        "program.py",
        "snapshot.py",
        "recovery.py",
    ]
    fixture = root / "fixture"
    if not stat.S_ISDIR(fixture.lstat().st_mode):
        raise ValueError("expected fixture directory")
    files.extend("fixture/" + item.name for item in fixture.iterdir())
    result = []
    for name in sorted(files):
        if not re.fullmatch(r"(?:fixture/)?[a-z0-9_.-]+", name):
            raise ValueError("invalid file name")
        path = root / name
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError("expected regular input file")
        data = path.read_bytes()
        result.append(
            dict(path=name, size=len(data), sha256=hashlib.sha256(data).hexdigest())
        )
    return dict(schema="synthetic-replay-inputs-v1", files=result)


def check(root, expected):
    manifest = inventory(root)
    pin = hashlib.sha256(
        json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("ascii")
    ).hexdigest()
    if expected is not None and pin != expected:
        raise ValueError("input drift")
    return pin


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--expect", help="previously retained SHA-256 of the canonical inventory"
    )
    args = parser.parse_args()
    try:
        print(check(HERE, args.expect))
    except (ValueError, OSError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
