"""Check launcher build selection without a container engine or registry."""

import tempfile
import unittest
import zipfile
from pathlib import Path

from images.launchers import build


class LauncherImageTests(unittest.TestCase):
    def test_every_profile_maps_to_one_pinned_runtime(self):
        plan = build.build_plan(["all"])
        self.assertEqual(len(plan), len({row["image"] for row in plan}))
        self.assertEqual(len(plan), len({row["base"] for row in plan}))
        self.assertCountEqual(
            (key for row in plan for key in row["profiles"]), build.BY_KEY
        )
        for row in plan:
            self.assertRegex(row["base"], r"@sha256:[0-9a-f]{64}$")
            for key in row["profiles"]:
                launcher = build.BY_KEY[key]
                self.assertEqual(launcher.image, row["runtime"])
                self.assertEqual(launcher.preset()["docker_image"], row["image"])

    def test_store_aliases_do_not_trigger_duplicate_builds(self):
        stores = build.build_plan(["battlenet", "ea-app", "lutris", "battlenet"])
        self.assertEqual(stores, build.build_plan(["lutris"]))
        self.assertEqual(len(stores), 1)
        with self.assertRaises(ValueError):
            build.build_plan(["steam", "unknown"])

    def test_agent_packaging_is_reproducible_and_scoped(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            build.make_context(folder)
            self.assertEqual(
                {p.name for p in folder.iterdir()},
                {"Containerfile", "start.sh", "prism.sh", "agent.pyz"},
            )
            agent = folder / "agent.pyz"
            original = agent.read_bytes()
            with zipfile.ZipFile(agent) as archive:
                self.assertCountEqual(
                    archive.namelist(),
                    ["__main__.py", "inventory/__init__.py"]
                    + ["inventory/" + path for path in build.SOURCES],
                )
            build.make_context(folder)
            self.assertEqual(original, agent.read_bytes())
