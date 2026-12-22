"""Local release tests. Never push to a registry."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from . import images

SHA = "1" * 40
DIGEST = "sha256:" + "2" * 64
REPO = "example/studio"


class ManifestTests(unittest.TestCase):
    def test_refuse_different_or_malformed_manifest_before_signing(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, GITHUB_REF="refs/heads/main", GITHUB_RUN_ID="42"),
            patch.object(images, "digest", return_value=DIGEST),
            patch.object(images.subprocess, "run") as run,
        ):
            for name in images.IMAGES:
                (Path(tmp) / f"streamarr-{name}.digest").write_text(DIGEST)
            for value in ("not-a-digest", "sha256:" + "3" * 64):
                (Path(tmp) / "streamarr-retro.digest").write_text(value)
                with self.assertRaises(ValueError):
                    images.resolve(REPO, SHA, artifacts=Path(tmp))
            run.assert_not_called()

    def test_all_signatures_checked_against_source_commit(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, GITHUB_REF="refs/heads/main", GITHUB_RUN_ID="42"),
            patch.object(images, "digest", return_value=DIGEST),
            patch.object(images.subprocess, "run") as run,
        ):
            for name in images.IMAGES:
                (Path(tmp) / f"streamarr-{name}.digest").write_text(DIGEST)
            targets = images.resolve(REPO, SHA, artifacts=Path(tmp))
            self.assertEqual(len(targets), len(images.IMAGES))
            self.assertEqual(run.call_count, len(targets) * 2)
            for idx, target in enumerate(targets.values()):
                sign, verify = run.call_args_list[idx * 2 : idx * 2 + 2]
                self.assertEqual(sign.args[0], ["cosign", "sign", "--yes", target])
                self.assertIn(
                    f"https://github.com/{REPO}/.github/workflows/images.yml@refs/heads/main",
                    verify.args[0],
                )
                self.assertIn(SHA, verify.args[0])
                self.assertIn(images.ISSUER, verify.args[0])
                self.assertEqual(verify.args[0][-1], target)
                self.assertTrue(verify.kwargs["check"])

    def test_local_pin_cannot_sign_or_publish(self):
        with (
            patch.object(images, "digest", return_value=DIGEST),
            patch.object(images.subprocess, "run") as run,
        ):
            images.resolve(REPO, SHA)
            self.assertEqual(run.call_count, len(images.IMAGES))
            for call in run.call_args_list:
                self.assertEqual(call.args[0][:2], ["cosign", "verify"])

    def test_release_bundles_pin_all_app_images_and_allow_an_explicit_override(self):
        for name, count in (("docker-compose.yml", 5), ("runner.yaml", 1)):
            with self.subTest(file=name):
                template = (images.DEPLOY / name).read_text()
                pins = {key: "2026.1.0@" + DIGEST for key in images.IMAGES}
                result = images.pin_compose(template, pins)
                self.assertEqual(
                    result.count("${IMAGE_TAG:-2026.1.0@" + DIGEST + "}"), count
                )
                self.assertEqual(images.pin_compose(result, pins), result)

    def test_promotion_uses_manifest_digest_and_checks_registry_result(self):
        target = "ghcr.io/example/streamarr-backend@" + DIGEST
        with (
            patch.object(images.subprocess, "run") as run,
            patch.object(images, "digest", return_value="sha256:" + "3" * 64),
        ):
            with self.assertRaises(ValueError):
                images.promote({"backend": target}, ["sha-" + SHA, "main"])
            self.assertEqual(run.call_args.args[0][-1], target)
            self.assertTrue(run.call_args.kwargs["check"])
