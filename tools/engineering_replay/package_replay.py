"""Create a byte-reproducible ZIP of the synthetic replay lab only."""

import argparse
import hashlib
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from snapshot import HERE, check, inventory

EXTRAS = (
    "README.md",
    "package_replay.py",
    "test_package_replay.py",
    "test_runner.py",
    "test_program.py",
    "test_observations.py",
    "test_turns.py",
    "test_snapshot.py",
)


def pack(root, target, pin):
    check(root, pin)
    entries = {row["path"]: row for row in inventory(root)["files"]}
    check(root, pin)
    contents = {}
    for name in sorted((*entries, *EXTRAS)):
        file = root / name
        if file.is_symlink() or not file.is_file():
            raise ValueError("expected regular file: " + name)
        blob = file.read_bytes()
        if (
            name in entries
            and hashlib.sha256(blob).hexdigest() != entries[name]["sha256"]
        ):
            raise ValueError("input drift")
        contents[name] = blob
    check(root, pin)
    contents["SHA256SUMS"] = "".join(
        hashlib.sha256(blob).hexdigest() + "  " + name + "\n"
        for name, blob in contents.items()
    ).encode()
    with ZipFile(target, "x", compression=ZIP_STORED) as z:
        for name, blob in contents.items():
            info = ZipInfo("engineering_replay/" + name, (1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            z.writestr(info, blob)
    return hashlib.sha256(target.read_bytes()).hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    parser.add_argument("--expect", required=True)
    args = parser.parse_args()
    print(pack(HERE, args.target, args.expect))
