import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import runner

HERE = Path(__file__).resolve().parent
GOLD = "be2b4b5001bf6d08494b9e6087d7372a14d283ae73f71adb2e6f425fe5194b8c"


class RunnerTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=HERE)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.fixture = shutil.copytree(HERE / "fixture", self.root / "fixture")
        self.out = self.root / "run"
        self.state = self.out / runner.STATE
        self.card = self.out / "report.json"

    def cli(self, *args, code=0):
        p = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                str(HERE / "runner.py"),
                "--fixture",
                str(self.fixture),
                *map(str, args),
            ],
            capture_output=True,
            cwd=self.root,
        )
        self.assertEqual(p.returncode, code, p.stderr)
        if code:
            self.assertEqual(p.stdout, b"")
            self.assertTrue(p.stderr)
        return p.stdout

    def test_golden(self):
        for cmd in ("doctor", "verify"):
            self.assertEqual(json.loads(self.cli(cmd))["slots"], 6)
        self.cli("evaluate", self.out)
        data = self.cli("report", self.out)
        self.assertEqual(data, self.card.read_bytes())
        self.assertEqual(hashlib.sha256(data).hexdigest(), GOLD)
        self.assertEqual(json.loads(self.cli("replay", self.out))["report_sha256"], GOLD)
        first, reuse, *_ = json.loads(self.state.read_bytes())["body"]["receipts"]
        self.assertEqual(
            [first["cells"][v][c]["served_jobs"] for v in "AB" for c in ("original", "changed")],
            [100, 40, 70, 70],
        )
        self.assertEqual((first["gain_jobs"], first["regression_jobs"]), (30, 30))
        self.assertFalse(first["qualified"]["B"])
        self.assertTrue(reuse["unchanged"] and reuse["qualified"]["B"])
        self.assertEqual(runner.display(runner.Fraction(12345, 2)), "61.73")

    def test_interruptions(self):
        for n in range(1, 7):
            with self.subTest(n=n):
                dest = self.root / str(n)
                self.cli("evaluate", dest, "--stop-after", n, code=130)
                self.assertFalse((dest / "report.json").exists())
                self.assertEqual(
                    len(json.loads((dest / runner.STATE).read_bytes())["body"]["receipts"]), n
                )
                self.cli("report", dest, code=1)
                self.cli("replay", dest, code=1)
                (dest / ".pending-abc").write_bytes(b"{")
                self.cli("evaluate", dest, "--resume")
                self.assertEqual(
                    hashlib.sha256((dest / "report.json").read_bytes()).hexdigest(), GOLD
                )

    def test_replace_failure(self):
        self.cli("evaluate", self.out, "--stop-after", 1, code=130)
        before = self.state.read_bytes()
        with patch.object(runner.os, "replace", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                runner.publish(self.state, b"test")
        self.assertEqual(self.state.read_bytes(), before)
        self.cli("evaluate", self.out, "--resume")

    def test_inputs(self):
        for name in ("manifest.json", "shift-1.json"):
            path = self.fixture / name
            old = path.read_bytes()
            path.write_bytes(old + b" ")
            self.cli("evaluate", self.out, code=1)
            self.assertFalse(self.out.exists())
            path.unlink()
            self.cli("verify", code=1)
            path.write_bytes(old)
        (self.fixture / "extra.json").touch()
        self.cli("verify", code=1)

    def test_recomputed_checksum_cannot_bless_changed_measurement_or_slot(self):
        self.cli("evaluate", self.out, "--stop-after", 2, code=130)
        saved = json.loads(self.state.read_bytes())["body"]["receipts"]
        for altered in (saved[::-1], saved[:1] * 2, [dict(saved[0], delivery_bp=9999)]):
            data = runner.checkpoint(altered)
            self.state.write_bytes(data)
            self.cli("evaluate", self.out, "--resume", code=1)
            self.assertEqual(self.state.read_bytes(), data)
        self.state.write_bytes(b"{")
        self.cli("evaluate", self.out, "--resume", code=1)

    def test_completed_run(self):
        self.cli("evaluate", self.out)
        self.cli("evaluate", self.out, code=1)
        self.cli("evaluate", self.out, "--resume")
        self.card.write_bytes(b"{}")
        for args in (
            ("report", self.out),
            ("replay", self.out),
            ("evaluate", self.out, "--resume"),
        ):
            self.cli(*args, code=1)
        self.assertEqual(self.card.read_bytes(), b"{}")

    def test_paths(self):
        self.cli("evaluate", self.fixture / "run", code=1)
        self.cli("evaluate", self.out, "--resume", code=1)
        self.out.mkdir()
        try:
            self.state.symlink_to(self.fixture / "manifest.json")
        except OSError:
            self.skipTest("symlinks unavailable")
        self.cli("evaluate", self.out, "--resume", code=1)
        self.cli("verify")


if __name__ == "__main__":
    unittest.main()
