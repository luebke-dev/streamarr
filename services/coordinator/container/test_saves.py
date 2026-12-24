import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from coordinator_saves import run


class SaveTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "game"
        self.home.mkdir()
        self.slot = self.home / "slot"
        self.slot.write_bytes(b"first")
        self.config = self.root / "config"
        profile = {"directory": str(self.home), "keep": 2, "max_bytes": 64}
        self.config.write_text(json.dumps({
            "vault": str(self.root / "vault"), "profiles": {"alice": {"game": profile}}
        }))
        self.args = (self.config, "alice", "game")

    def test_rotation_restore_and_isolation(self):
        first = run("backup", *self.args)
        self.assertEqual(first, run("backup", *self.args))
        self.assertIsNone(run("backup", self.config, "bob", "game"))
        self.slot.write_bytes(b"second")
        second = run("backup", *self.args)
        out = self.root / "restored"
        run("restore", *self.args, first, out)
        self.assertEqual((out / "slot").read_bytes(), b"first")
        self.assertEqual(self.slot.read_bytes(), b"second")
        with self.assertRaises(ValueError):
            run("restore", *self.args, first, self.home)
        self.slot.write_bytes(b"third")
        third = run("backup", *self.args)
        self.assertEqual(run("list", *self.args), [second, third])

    def test_bad_save_preserves_previous_version(self):
        first = run("backup", *self.args)
        self.slot.write_bytes(b"x" * 65)
        with self.assertRaises(ValueError):
            run("backup", *self.args)
        self.slot.unlink()
        self.slot.symlink_to(self.config)
        with self.assertRaises(ValueError):
            run("backup", *self.args)
        self.assertEqual(run("list", *self.args), [first])
        next((self.root / "vault").glob("*/*/files/slot")).write_bytes(b"tampered")
        with self.assertRaises(ValueError):
            run("restore", *self.args, first, self.root / "out")
        self.assertFalse((self.root / "out").exists())
