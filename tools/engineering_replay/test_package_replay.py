import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

from package_replay import HERE, check, pack


class Bundle(unittest.TestCase):
    def test_clean_extraction(self):
        pin = check(HERE, None)
        with tempfile.TemporaryDirectory(prefix="test replay ") as tmp:
            workspace = Path(tmp)
            output = workspace / "lab.zip"
            self.assertEqual(
                pack(HERE, output, pin), pack(HERE, workspace / "again.zip", pin)
            )
            with self.assertRaises(FileExistsError):
                pack(HERE, output, pin)
            with ZipFile(output) as z:
                self.assertIsNone(z.testzip())
                self.assertTrue(
                    all(i.startswith("engineering_replay/") for i in z.namelist())
                )
                z.extractall(workspace)
            tree = workspace / "engineering_replay"
            self.assertEqual(pin, check(tree, None))
            for line in (tree / "SHA256SUMS").read_text().splitlines():
                digest, name = line.split("  ")
                self.assertEqual(
                    digest, hashlib.sha256((tree / name).read_bytes()).hexdigest()
                )
            subprocess.run(
                [sys.executable, "-I", "-B", "runner.py", "verify"],
                cwd=tree,
                check=True,
                capture_output=True,
            )

    def test_bad_pin(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "invalid.zip"
            with self.assertRaises(ValueError):
                pack(HERE, output, "0" * 64)
            self.assertFalse(output.exists())
