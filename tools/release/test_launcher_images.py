"""Verify the runtime build plan without contacting a registry."""

import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import yaml

from images.runners import build

from . import images


class RunnerImageTests(unittest.TestCase):
    def test_build_matrix_and_signing_cover_the_same_images(self):
        workflow = images.ROOT / ".github/workflows/images.yml"
        jobs = yaml.safe_load(workflow.read_text())["jobs"]
        matrix = jobs["build"]["strategy"]["matrix"]["include"]
        self.assertCountEqual(
            [x["name"] for x in matrix], ["streamarr-" + key for key in images.IMAGES]
        )
        self.assertEqual(
            {row["target"]: row["name"] for row in matrix if "target" in row},
            build.RUNNER_IMAGES,
        )
        for row in matrix:
            if "target" in row:
                self.assertEqual(row["file"], "runner-context/Containerfile")
                self.assertEqual(row["context"], "runner-context")

    def test_one_base_and_one_agent_for_all_runners(self):
        catalog = build.build_plan(["all"])
        self.assertEqual(len(catalog), len({row["image"] for row in catalog}))
        self.assertCountEqual(
            (key for row in catalog for key in row["launchers"]), build.BY_KEY
        )
        recipe = build.FILES["Containerfile"].read_text()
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
            build.build_plan(["steam", "heroic", "battlenet"]),
            build.build_plan(["linux", "wine"]),
        )
        self.assertEqual(build.build_plan(["switch"])[0]["launchers"], [])
        with self.assertRaises(ValueError):
            build.build_plan(["steam", "unknown"])

    def test_agent_packaging_is_reproducible_and_scoped(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / "build"
            folder.mkdir()
            build.make_context(folder)
            self.assertEqual(
                {p.name for p in folder.iterdir()}, {*build.FILES, "agent.pyz"}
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
                build.make_context(folder)
            shutil.rmtree(folder)
            folder.mkdir()
            build.make_context(folder)
            self.assertEqual(original, agent.read_bytes())
