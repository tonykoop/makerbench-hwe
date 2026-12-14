"""Synthetic fixtures only. Run with python3 -B -m unittest -v."""

from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from observations import Invalid, read_json, validate


class Intake(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        # Fixed SHA-256 vectors independent of the implementation.
        (self.root / "raw.txt").write_bytes(b"abc")
        (self.root / "cal.txt").write_bytes(b"hello")
        meta = dict(quantity="offset", unit="mm", sampling_unit="fixture")
        self.plan = dict(meta, schema="sampling-plan/v1", expected_ids=["a", "b"])
        self.row = dict(
            id="a",
            state="observed",
            value=0,
            standard_uncertainty=0.1,
            reason=None,
            raw=dict(
                file="raw.txt",
                sha256="ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
            ),
            calibration=dict(
                file="cal.txt",
                sha256="2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824",
            ),
        )
        self.absent = dict(
            id="b",
            state="missing",
            reason="no reading",
            value=None,
            standard_uncertainty=None,
            raw=None,
            calibration=None,
        )
        self.batch = dict(
            meta, schema="observations/v1", records=[self.row, self.absent]
        )

    def check(self):
        return validate(self.plan, self.batch, self.root)

    def reject(self):
        with self.assertRaises(Invalid):
            self.check()

    def mutations(self, obj, key, values):
        original = obj[key]
        for value in values:
            with self.subTest(key=key, value=value):
                obj[key] = value
                self.reject()
        del obj[key]
        self.reject()
        obj[key] = original

    def test_coverage(self):
        self.assertEqual(
            self.check(),
            dict(expected=2, observed=1, missing={"b": "no reading"}, complete=False),
        )
        self.batch["records"] = [dict(self.absent, id="a"), self.absent]
        self.assertEqual(self.check()["observed"], 0)

    def test_plan(self):
        for obj in (self.plan, self.batch):
            self.mutations(obj, "schema", [1, "v2"])
            for key in ("quantity", "unit", "sampling_unit"):
                self.mutations(obj, key, ["", None, "other"])
        self.mutations(self.plan, "expected_ids", [[], ["a", "a", "b"], ["a"], "ab"])
        self.mutations(self.absent, "id", ["a", "c", True, []])
        self.mutations(self.batch, "records", [[], [self.row], None])

    def test_numbers(self):
        for key in ("value", "standard_uncertainty"):
            self.mutations(self.row, key, [None, True, "1", float("nan"), float("inf")])
        self.mutations(self.row, "standard_uncertainty", [-0.1])
        self.row.update(value=-2, standard_uncertainty=0)
        self.check()

    def test_state(self):
        self.mutations(self.row, "state", ["missing", "unknown"])
        self.mutations(self.row, "reason", ["failed"])
        self.mutations(self.absent, "reason", ["  ", None])
        for key in ("value", "standard_uncertainty", "raw", "calibration"):
            self.mutations(self.absent, key, [self.row[key]])
        self.row["extra"] = 1
        self.reject()

    def test_bindings(self):
        for role in ("raw", "calibration"):
            self.mutations(self.row, role, [None, {}])
            ref = self.row[role]
            self.mutations(ref, "file", ["../abc", "/abc", "absent", "a\\b"])
            self.mutations(ref, "sha256", ["", "0" * 64, None])
            path = self.root / ref["file"]
            original = path.read_bytes()
            path.write_bytes(original + b"x")
            self.reject()
            path.write_bytes(original)
        self.row["calibration"] = self.row["raw"]
        self.reject()

    def test_symlink(self):
        try:
            (self.root / "alias").symlink_to("raw.txt")
        except OSError as exc:
            self.skipTest(str(exc))
        self.row["raw"]["file"] = "alias"
        self.reject()

    def test_duplicate_json_key(self):
        path = self.root / "duplicate.json"
        path.write_text('{"records":[{"value":1,"value":2}]}')
        with self.assertRaises(Invalid):
            read_json(path)

    def test_numeric_range(self):
        path = self.root / "range.json"
        for token in ("-1e-999", "1e999", "NaN", "Infinity"):
            path.write_text(token)
            with self.subTest(token=token), self.assertRaises(Invalid):
                read_json(path)

    def test_cli(self):
        plan, batch = self.root / "plan.json", self.root / "batch.json"
        plan.write_text(json.dumps(self.plan))

        def run(code):
            batch.write_text(json.dumps(self.batch))
            result = subprocess.run(
                [sys.executable, "-B", "observations.py", plan, batch, self.root],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, code, result.stderr)
            return result.stdout

        self.assertFalse(json.loads(run(1))["complete"])
        self.batch["records"] = [dict(deepcopy(self.row), id="b"), self.row]
        self.assertEqual(json.loads(run(0))["observed"], 2)
        self.batch["records"].pop()
        self.assertEqual(run(2), "")
