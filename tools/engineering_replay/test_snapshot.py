import shutil
import tempfile
import unittest
from pathlib import Path

from snapshot import HERE, check, inventory


class SnapshotTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "fixture").mkdir()
        for item in inventory(HERE)["files"]:
            shutil.copyfile(HERE / item["path"], self.root / item["path"])
        self.pin = check(HERE, None)
        self.assertEqual(self.pin, check(self.root, None))

    def test_changed_code(self):
        (self.root / "turns.py").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            check(self.root, self.pin)

    def test_extra_data(self):
        (self.root / "fixture" / "extra.json").write_bytes(b"{}")
        with self.assertRaises(ValueError):
            check(self.root, self.pin)

    def test_cache(self):
        cache = self.root / "__pycache__"
        cache.mkdir()
        (cache / "example.pyc").write_bytes(b"temporary")
        self.assertEqual(check(self.root, self.pin), self.pin)

    def test_missing(self):
        (self.root / "runner.py").unlink()
        with self.assertRaises(FileNotFoundError):
            check(self.root, self.pin)
