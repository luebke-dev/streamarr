"""Verify the runtime build plan without contacting a registry."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from images.runners import build

from . import images


class RunnerImageTests(unittest.TestCase):
    def test_published_runners_have_release_images(self):
        plan = build.build_plan(["all"])
        self.assertCountEqual([row["runner"] for row in plan], build.RUNNER_IMAGES)
        for row in plan:
            name = build.RUNNER_IMAGES[row["runner"]]
            self.assertIn(name.removeprefix("streamarr-"), images.IMAGES)
            self.assertEqual(row["image"], f"ghcr.io/luebke-dev/{name}:dev")

    def test_one_base_and_one_agent_for_all_runners(self):
        catalog = build.build_plan(["all"])
        self.assertEqual(len(catalog), len({row["image"] for row in catalog}))
        self.assertCountEqual(
            (key for row in catalog for key in row["launchers"]), build.BY_KEY
        )
        recipe = (build.HERE / "base/Containerfile").read_text()
        self.assertRegex(recipe, r"@sha256:[0-9a-f]{64} AS base")
        for row in catalog:
            for key in row["launchers"]:
                launcher = build.BY_KEY[key]
                self.assertEqual(launcher.preset()["runner"], row["runner"])
                self.assertNotIn("docker_image", launcher.preset())
        self.assertEqual(recipe.count("COPY --chmod=644 agent.pyz "), 1)

    def test_store_aliases_do_not_trigger_duplicate_builds(self):
        self.assertEqual(
            build.build_plan(["battlenet", "ea-app", "wine", "battlenet"]),
            build.build_plan(["wine"]),
        )
        self.assertEqual(
            build.build_plan(["steam", "epic", "gog", "amazon", "battlenet"]),
            build.build_plan(["linux", "wine"]),
        )
        self.assertEqual(build.build_plan(["switch"])[0]["launchers"], [])
        with self.assertRaises(ValueError):
            build.build_plan(["steam", "unknown"])

    def test_each_runner_has_its_own_context_and_manifest(self):
        for row in build.build_plan([]):
            with (
                self.subTest(runner=row["runner"]),
                tempfile.TemporaryDirectory() as root,
            ):
                folder = Path(root)
                build.make_context(folder, row["runner"])
                manifest = json.loads((folder / "runner.json").read_text())
                self.assertEqual(row["runner"], manifest["id"])
                recipe = (folder / "Containerfile").read_text()
                self.assertIn("runner.json /opt/streamarr/runner.json", recipe)
                if row["runner"] != "base":
                    self.assertIn("FROM ${RUNNER_BASE}", recipe)
                    self.assertFalse((folder / "agent.pyz").exists())
                    self.assertTrue(manifest["platforms"])
                    self.assertNotIn('CMD ["base"]', recipe)
                if row["runner"] == "retro":
                    self.assertEqual(sorted(manifest["cores"]), manifest["platforms"])
                    self.assertEqual(["saves", "states"], manifest["save_folders"])

    def test_agent_packaging_is_reproducible_and_scoped(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / "build"
            folder.mkdir()
            build.make_context(folder, "base")
            self.assertEqual(
                {p.name for p in folder.iterdir()},
                {*build.ASSETS["base"], "Containerfile", "agent.pyz", "runner.json"},
            )
            agent = folder / "agent.pyz"
            original = agent.read_bytes()
            with zipfile.ZipFile(agent) as archive:
                self.assertCountEqual(
                    archive.namelist(),
                    ["__main__.py", "inventory/__init__.py"]
                    + ["inventory/" + path for path in build.SOURCES],
                )
            subprocess.run(
                [sys.executable, "-I", "-B", "-S", str(agent), "check"],
                check=True,
                stdout=subprocess.PIPE,
            )
            with self.assertRaises(ValueError):
                build.make_context(folder, "base")
            shutil.rmtree(folder)
            folder.mkdir()
            build.make_context(folder, "base")
            self.assertEqual(original, agent.read_bytes())
