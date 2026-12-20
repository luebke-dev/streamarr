"""Exercise the same release decisions used by the image workflow."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

from . import version


class CalendarTests(unittest.TestCase):
    def test_calendar_and_canonical_spelling(self):
        for value in (
            "2026.0.0",
            "2026.13.1",
            "2026.01.0",
            "2026.2.00",
            "2026.1.0-beta.0",
            "2026.1.0-beta.100",
            "2026.1.100",
            "2026.2.0-rc.1",
            "2026.2.0b1",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                version.parse(value)

    def test_monthly_cycle(self):
        today = date(2027, 1, 1)
        current = "2026.12.3"
        for kind, expected in (
            ("beta", "2027.1.0-beta.1"),
            ("beta", "2027.1.0-beta.2"),
            ("stable", "2027.1.0"),
            ("patch", "2027.1.1"),
        ):
            current = version.next_version(current, kind, today)
            self.assertEqual(current, expected)
        with self.assertRaises(ValueError):
            version.next_version(current, "beta", today)

    def test_beta_then_final(self):
        self.assertEqual(
            version.channels("2026.12.0-beta.1", []), ["2026.12.0-beta.1", "beta"]
        )
        self.assertEqual(
            version.channels("2026.12.0", ["v2026.12.0-beta.1"]),
            ["2026.12.0", "2026.12", "stable", "latest", "beta"],
        )

    def test_no_skipped_release_or_late_beta(self):
        for name, previous in [
            ("2026.12.0", ["desktop-preview-2026.12.0"]),
            ("2026.12.2", ["v2026.12.0"]),
            ("2026.12.0-beta.2", ["v2026.12.0"]),
        ]:
            with self.assertRaises(ValueError):
                version.channels(name, previous)

    def test_patch_does_not_move_newer_channels_backwards(self):
        previous = ["v2026.12.0", "v2027.1.0-beta.1"]
        self.assertEqual(
            version.channels("2026.12.1", previous),
            ["2026.12.1", "2026.12", "stable", "latest"],
        )
        previous.append("v2027.1.0")
        self.assertEqual(
            version.channels("2026.12.1", previous), ["2026.12.1", "2026.12"]
        )
        previous.append("v2026.12.2")
        self.assertEqual(version.channels("2026.12.1", previous), ["2026.12.1"])

    def test_manifest_roundtrip_and_ci_tag(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for source in [
                Path(version.__file__),
                version.VERSION_FILE,
                version.CHART,
                *version.JSON_TARGETS,
                *version.TOML_TARGETS,
                *version.LOCKS,
            ]:
                target = root / source.relative_to(version.ROOT)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
            command = [sys.executable, str(root / "tools/release/version.py")]
            for name in ("2027.2.0-beta.11", "2027.2.0", "2027.2.1"):
                subprocess.run([*command, "set", name], check=True, capture_output=True)
                env = dict(os.environ, GITHUB_REF="refs/tags/v" + name)
                subprocess.run(
                    [*command, "check"], check=True, env=env, capture_output=True
                )
            self.assertNotEqual(
                subprocess.run(
                    [*command, "check", "v2027.2.0"], capture_output=True
                ).returncode,
                0,
            )
            (root / "apps/server/uv.lock").write_text("")
            self.assertNotEqual(
                subprocess.run(
                    [*command, "check"], env=env, capture_output=True
                ).returncode,
                0,
            )
