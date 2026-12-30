"""Exercise the same release decisions used by the image workflow."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from itertools import pairwise
from pathlib import Path

from . import version


class CalendarTests(unittest.TestCase):
    def test_release_notes_use_exact_tag_and_keep_upgrade_steps(self):
        body = (
            "### Upgrade notes\n\n[Steps](docs/setup.md#backup)\n\n"
            "### Added\n\n[Guide](https://example.org/)\n"
        )
        entry = "## [2026.12.0-beta.3] - 2026-12-23\n\n" + body
        log = (
            "## [Unreleased]\nNew work\n\n" + entry + "\n## [2026.12.0-beta.2]\nOlder\n"
        )
        self.assertEqual(
            version.release_notes("2026.12.0-beta.3", log),
            body.strip().replace(
                "(docs/",
                "(https://github.com/luebke-dev/streamarr/blob/v2026.12.0-beta.3/docs/",
            ),
        )
        for invalid in (
            entry + entry,
            entry.replace("Upgrade notes", "Changes"),
            entry.replace("beta.3", "beta.30"),
        ):
            with self.assertRaises(ValueError):
                version.release_notes("2026.12.0-beta.3", invalid)

    def test_calendar_and_canonical_spelling(self):
        for value in (
            "2026.0.0",
            "2026.13.1",
            "2026.01.0",
            "2026.2.00",
            "2026.1.0-beta.0",
            "2026.1.0-beta.100",
            "2026.1.100",
            "2026.2.0-rc.0",
            "2026.2.0-rc.01",
            "2026.2.0-rc.100",
            "2026.2.0-rc1",
            "2026.2.0-alpha.1",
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
            ("rc", "2027.1.0-rc.1"),
            ("rc", "2027.1.0-rc.2"),
            ("stable", "2027.1.0"),
            ("patch", "2027.1.1"),
        ):
            current = version.next_version(current, kind, today)
            self.assertEqual(current, expected)
        with self.assertRaises(ValueError):
            version.next_version(current, "beta", today)

    def test_candidate_order_and_channels(self):
        names = [
            "2026.12.0-beta.99",
            "2026.12.0-rc.1",
            "2026.12.0-rc.10",
            "2026.12.0-rc.99",
            "2026.12.0",
        ]
        for previous, current in pairwise(names):
            self.assertLess(version.parse(previous), version.parse(current))
        self.assertEqual(
            version.channels(names[1], ["v" + names[0]]), [names[1], "beta"]
        )
        self.assertEqual(version.channels(names[1], ["v" + names[2]]), [names[1]])
        for name, kind in [(names[1], "beta"), (names[3], "rc"), (names[4], "rc")]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                version.next_version(name, kind, date(2026, 12, 31))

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
            for name in ("2027.2.0-beta.11", "2027.2.0-rc.2", "2027.2.0", "2027.2.1"):
                subprocess.run([*command, "set", name], check=True, capture_output=True)
                env = dict(os.environ, GITHUB_REF="refs/tags/v" + name)
                subprocess.run(
                    [*command, "check"], check=True, env=env, capture_output=True
                )
            self.assertNotEqual(
                subprocess.run(
                    [*command, "check", "v2027.2.0"], check=False, capture_output=True
                ).returncode,
                0,
            )
            (root / "apps/server/uv.lock").write_text("")
            self.assertNotEqual(
                subprocess.run(
                    [*command, "check"], env=env, check=False, capture_output=True
                ).returncode,
                0,
            )
