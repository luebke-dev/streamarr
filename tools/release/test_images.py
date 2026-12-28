"""Local release tests. Never push to a registry."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from . import images

SHA = "1" * 40
DIGEST = "sha256:" + "2" * 64
REPO = "example/studio"


class ManifestTests(unittest.TestCase):
    def test_wait_only_for_a_newly_published_signature(self):
        no_bundle = subprocess.CalledProcessError(
            1, ["cosign"], stderr="Error: no valid bundles exist in registry"
        )
        no_signature = subprocess.CalledProcessError(
            1,
            ["cosign"],
            stderr="Error: no signatures found\nerror during command execution: no signatures found\n",
        )
        with (
            patch.object(images.time, "sleep") as pause,
            patch.object(
                images.subprocess, "run", side_effect=[no_signature, no_bundle, None]
            ) as run,
        ):
            images.verify(DIGEST, REPO, SHA, just_signed=True)
            self.assertEqual([item.args[0] for item in pause.call_args_list], [2, 4])
            self.assertEqual(run.call_args_list, [run.call_args_list[0]] * 3)

    def test_fail_closed_on_unverified_manifests(self):
        missing = "no valid bundles exist in registry"
        for message, signed, attempts in (
            (missing, True, 6),
            (missing, False, 1),
            ("no signatures found", True, 6),
            ("no signatures found", False, 1),
            ("Error: no signatures found\ncertificate identity mismatch", True, 1),
            ("no signatures found for expected identity", True, 1),
            ("certificate identity mismatch", True, 1),
        ):
            failure = subprocess.CalledProcessError(1, ["cosign"], stderr=message)
            with (
                self.subTest(message=message, signed=signed),
                patch.object(images.time, "sleep") as pause,
                patch.object(images.subprocess, "run", side_effect=failure) as run,
                patch("builtins.print"),
            ):
                with self.assertRaises(subprocess.CalledProcessError):
                    images.verify(DIGEST, REPO, SHA, just_signed=signed)
                self.assertEqual(run.call_count, attempts)
                self.assertEqual(pause.call_count, attempts - 1)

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
        for name, count in (
            ("docker-compose.yml", len(images.IMAGES) - 1),
            ("runner.yaml", 1),
        ):
            with self.subTest(file=name):
                template = (images.DEPLOY / name).read_text()
                pins = {key: "2026.1.0@" + DIGEST for key in images.IMAGES}
                result = images.pin_compose(template, pins)
                self.assertEqual(
                    result.count("${IMAGE_TAG:-2026.1.0@" + DIGEST + "}"), count
                )
                self.assertEqual(images.pin_compose(result, pins), result)
                if name == "docker-compose.yml":
                    self.assertEqual(result.count("\n  ytdlp-downloader:"), 1)
                    self.assertIn(
                        "/streamarr-ytdlp:${IMAGE_TAG:-2026.1.0@" + DIGEST + "}", result
                    )
                    self.assertIn(
                        "/streamarr-retro:${IMAGE_TAG:-2026.1.0@" + DIGEST + "}",
                        result,
                    )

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

    def test_release_preserves_the_main_workflow_signature_at_the_commit_tag(self):
        for ref, channels, expected in (
            ("branch", "dev main", [f"sha-{SHA}", "dev", "main"]),
            ("tag", "2026.1.0-beta.1 beta", ["2026.1.0-beta.1", "beta"]),
        ):
            with (
                self.subTest(ref=ref),
                patch.dict(
                    os.environ,
                    GITHUB_EVENT_NAME="push",
                    GITHUB_SHA=SHA,
                    GITHUB_REPOSITORY=REPO,
                    GITHUB_REF_TYPE=ref,
                    GITHUB_REF_NAME="v2026.1.0-beta.1" if ref == "tag" else "main",
                ),
                patch("sys.argv", ["images.py", "--publish", channels]),
                patch.object(images, "resolve", return_value={"backend": DIGEST}),
                patch.object(images, "promote") as publish,
                patch.object(images, "write_files") as write,
            ):
                images.main()
                publish.assert_called_once_with({"backend": DIGEST}, expected)
                self.assertEqual(write.called, ref == "tag")
