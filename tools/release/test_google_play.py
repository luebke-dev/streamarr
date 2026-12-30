"""Exercise release routing and edit cleanup without Google credentials."""

import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from . import google_play as play

CANDIDATE = "2026.12.0-rc.1"
BUNDLE = b"local-app-bundle"
SHA = hashlib.sha256(BUNDLE).hexdigest()


def manifest(name=CANDIDATE, code=522401010):
    return f"""<manifest xmlns:android="{play.ANDROID[1:-1]}"
        package="dev.luebke.streamarr" android:versionCode="{code}" android:versionName="{name}">
        <uses-sdk android:targetSdkVersion="36" />
        <application>
            <service android:name="media.streamarr.player.SessionMessagingService"/>
        </application>
    </manifest>""".encode()


class BundleTests(unittest.TestCase):
    def test_only_billing_free_web_assets_pass(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "sample.aab"
            for name, data, allowed in [
                ("index.js", b"streamarr", True),
                ("index.html", b"<html></html>", False),
                ("assets/MembershipPage-xyz.js", b"test", False),
                ("assets/PackagesPage-xyz.js", b"test", False),
                ("assets/VouchersPage-xyz.js", b"test", False),
                ("index.js", b"https://js.stripe.com", False),
                ("index.js", b"/api/billing/stripe", False),
            ]:
                with self.subTest(asset=name, data=data):
                    with zipfile.ZipFile(path, "w") as archive:
                        archive.writestr("base/assets/public/" + name, data)
                    if allowed:
                        play.check_play_assets(path)
                    else:
                        with self.assertRaises(ValueError):
                            play.check_play_assets(path)

    def test_prereleases_and_stable_have_different_destinations(self):
        for name, code, track in [
            ("2026.12.0-beta.99", 522400990, "alpha"),
            (CANDIDATE, 522401010, "alpha"),
            ("2026.12.0-rc.99", 522401990, "alpha"),
            ("2026.12.0", 522402000, "production"),
            ("2027.1.1", 540204000, "production"),
            ("2099.12.99", 1982600000, "production"),
        ]:
            with self.subTest(name=name):
                actual = play.check_bundle(manifest(name, code), name, "v" + name)
                self.assertEqual(play.Release(name, code, track), actual)

    def test_refuse_candidate_in_production_before_accessing_credentials(self):
        with (
            patch("sys.argv", ["google_play", "publish"]),
            patch.dict(
                "os.environ",
                {
                    "GITHUB_REF_NAME": "v" + CANDIDATE,
                    "PLAY_ENVIRONMENT": "play-production",
                },
                clear=True,
            ),
            patch.object(play, "check_play_assets"),
            patch.object(play.version, "read_version", return_value=CANDIDATE),
            patch.object(Path, "read_bytes", return_value=manifest()),
            self.assertRaisesRegex(ValueError, "play-closed"),
        ):
            play.main()

    def test_refuse_wrong_package_version_sdk_and_build_variants(self):
        for old, new in [
            (b"dev.luebke.streamarr", b"com.example"),
            (b"522401010", b"261199990"),
            (b"rc.1", b"beta.6"),
            (b'"36"', b'"35"'),
            (b"<application>", b'<application android:debuggable="true">'),
            (b"SessionMessagingService", b"DirectService"),
        ]:
            with self.subTest(field=old), self.assertRaises(ValueError):
                play.check_bundle(
                    manifest().replace(old, new), CANDIDATE, "v" + CANDIDATE
                )
        with self.assertRaises(ValueError):
            play.check_bundle(manifest(), CANDIDATE, "v2026.12.0")


class EditTests(unittest.TestCase):
    def setUp(self):
        self.api = Mock(spec=play.Publisher)
        self.release = play.check_bundle(manifest(), CANDIDATE, "v" + CANDIDATE)
        self.edit = play.EDITS + "/test"
        self.responses = [
            {"id": "test"},
            {
                "track": "alpha",
                "releases": [{"status": "completed", "versionCodes": ["261200060"]}],
            },
            {"versionCode": 522401010, "sha256": SHA},
            {},
            {},
            {},
        ]

    def run_edit(self):
        self.api.request.side_effect = self.responses
        play.publish(self.api, self.release, BUNDLE)

    def test_upload_and_verify_before_committing_only_the_requested_track(self):
        self.run_edit()
        calls = [call.args for call in self.api.request.call_args_list]
        track = self.edit + "/tracks/alpha"
        self.assertEqual(
            calls,
            [
                ("POST", play.EDITS, {}),
                ("GET", track),
                ("POST", "/upload" + self.edit + "/bundles?uploadType=media", BUNDLE),
                (
                    "PUT",
                    track,
                    {
                        "track": "alpha",
                        "releases": [
                            {
                                "name": CANDIDATE,
                                "versionCodes": ["522401010"],
                                "status": "completed",
                            }
                        ],
                    },
                ),
                ("POST", self.edit + ":validate"),
                (
                    "POST",
                    self.edit + ":commit?changesInReviewBehavior=ERROR_IF_IN_REVIEW",
                ),
            ],
        )

    def test_never_replace_a_newer_release_draft_or_staged_rollout(self):
        for status, code in [
            ("draft", "2"),
            ("inProgress", "2"),
            ("halted", "2"),
            ("completed", "522401010"),
            ("completed", "522401020"),
        ]:
            self.api.reset_mock()
            self.responses[1]["releases"] = [{"status": status, "versionCodes": [code]}]
            with self.subTest(status=status, code=code), self.assertRaises(ValueError):
                self.run_edit()
            self.assertEqual(3, self.api.request.call_count)
            self.api.request.assert_called_with("DELETE", self.edit)

    def test_reject_mismatches_and_discard_failed_edits(self):
        original = self.responses.copy()
        for index, value in [
            (1, {"track": "production"}),
            (2, {"versionCode": 261200060, "sha256": SHA}),
            (2, {"versionCode": 522401010, "sha256": "incorrect"}),
            (2, TimeoutError("upload")),
            (3, RuntimeError("update")),
            (4, RuntimeError("invalid")),
            (5, RuntimeError("review pending")),
        ]:
            self.api.reset_mock()
            self.responses = original.copy() + [{}]
            self.responses[index] = value
            with (
                self.subTest(step=index),
                self.assertRaises((ValueError, RuntimeError, TimeoutError)),
            ):
                self.run_edit()
            self.assertEqual(index + 2, self.api.request.call_count)
            self.api.request.assert_called_with("DELETE", self.edit)

    @patch.object(play, "HTTPSConnection")
    def test_transport_refuses_redirect_and_does_not_log_credentials(self, connect):
        connection = connect.return_value
        response = connection.getresponse.return_value
        response.status = 307
        response.read.return_value = b"private-response"
        api = play.Publisher("synthetic-value")
        with self.assertRaisesRegex(RuntimeError, "HTTP 307") as error:
            api.request("POST", "/upload", BUNDLE)
        self.assertNotIn("private-response", str(error.exception))
        self.assertNotIn("synthetic-value", str(error.exception))
        connect.assert_called_once_with("androidpublisher.googleapis.com", timeout=180)
        connection.request.assert_called_once()
        self.assertEqual(
            "application/octet-stream",
            connection.request.call_args.kwargs["headers"]["Content-Type"],
        )
        connection.close.assert_called_once()
