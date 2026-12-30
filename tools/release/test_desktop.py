"""Check the release contract without publishing any files."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from . import desktop, flatpak, linux, version


class DesktopReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.builds = self.root / "builds"
        self.output = self.root / "signed"
        self.output.mkdir()
        self.release = "2026.12.0-rc.1"
        self.packages = desktop.package_names(self.release)
        for target, name in self.packages.items():
            parent = self.builds / f"streamarr-{target.split('-')[0]}" / "nested"
            parent.mkdir(parents=True, exist_ok=True)
            (parent / name).write_bytes(b"test installer " + target.encode())

    def test_native_packages_order_previews_before_the_final_release(self):
        self.assertEqual(
            linux.package_versions("2026.12.0-beta.10"),
            ("1:2026.12.0~beta.10", "2026.12.0", "0.beta.10"),
        )
        self.assertEqual(
            linux.package_versions("2026.12.0-rc.1"),
            ("1:2026.12.0~rc.1", "2026.12.0", "0.rc.1"),
        )
        self.assertEqual(
            linux.package_versions("2026.12.0"), ("1:2026.12.0", "2026.12.0", "1")
        )
        self.assertEqual(
            linux.package_versions("2027.1.1"), ("1:2027.1.1", "2027.1.1", "1")
        )

    def test_only_distribute_the_tested_packages(self):
        (self.builds / "unexpected.exe").touch()
        desktop.collect(self.builds, self.output, self.release)
        self.assertSetEqual(
            set(self.output.iterdir()),
            {self.output / name for name in self.packages.values()},
        )
        self.assertEqual(len(self.packages), 6)
        self.assertEqual(
            self.packages["linux-x86_64-appimage"],
            f"Streamarr_{self.release}_amd64.AppImage",
        )
        self.assertEqual(
            self.packages["linux-x86_64-flatpak"],
            f"Streamarr_{self.release}_x86_64.flatpak",
        )
        self.assertEqual(
            set(self.packages) - set(desktop.TARGETS), {"linux-x86_64-flatpak"}
        )
        self.assertEqual(set(desktop.package_names("2027.1.0")), set(self.packages))

    def test_flatpak_reuses_only_the_matching_executable(self):
        root = self.root / "flatpak-src"
        manifest = flatpak.prepare(self.builds, root, self.release)
        self.assertEqual(
            (root / "Streamarr").read_bytes(), b"test installer linux-x86_64-portable"
        )
        self.assertIn(
            self.release, (root / f"{flatpak.APP_ID}.metainfo.xml").read_text()
        )
        permissions = (
            manifest.read_text().split("cleanup:", 1)[0].split("finish-args:", 1)[1]
        )
        self.assertIn("--device=input", permissions)
        self.assertNotIn("--device=all", permissions)
        self.assertNotIn("--filesystem=host", permissions)
        self.assertNotIn("--filesystem=home", permissions)

    def test_unrelated_tag_never_reaches_signing(self):
        for ref in [
            "refs/heads/main",
            "refs/tags/desktop-preview",
            "refs/tags/v2000.1.0",
        ]:
            with (
                self.subTest(ref=ref),
                patch.dict(
                    os.environ, GITHUB_REF=ref, GITHUB_REPOSITORY=desktop.REPOSITORY
                ),
                self.assertRaisesRegex(ValueError, "version tag"),
            ):
                desktop.main()

    def test_reject_duplicate_missing_or_linked_files(self):
        name = self.packages["linux-x86_64-deb"]
        base = self.builds / "streamarr-linux"
        (base / name).write_text("duplicate")
        with self.assertRaisesRegex(ValueError, "Expected one"):
            desktop.collect(self.builds, self.output, self.release)
        (base / name).unlink()
        package = base / "nested" / name
        package.unlink()
        with self.assertRaisesRegex(ValueError, "Expected one"):
            desktop.collect(self.builds, self.output, self.release)
        if os.name == "posix":
            other = self.root / "external"
            other.write_text("test data")
            package.symlink_to(other)
            with self.assertRaisesRegex(ValueError, "Invalid installer"):
                desktop.collect(self.builds, self.output, self.release)

    def test_missing_credentials_never_publish_an_unsigned_manifest(self):
        with self.assertRaisesRegex(ValueError, "credentials"):
            desktop.sign(self.output, self.release, "", "", "")
        self.assertFalse((self.output / "latest.json").exists())

    def test_canonical_versions_only(self):
        self.assertIn(
            "linux-x86_64-portable", desktop.package_names(version.read_version())
        )
        for value in ("2027.1.0-beta.00", "v2027.1.0", "latest", "2027.1.0/dev"):
            with self.assertRaises(ValueError):
                desktop.package_names(value)

    @unittest.skipUnless(
        os.environ.get("STREAMARR_TEST_DESKTOP_UPGRADE") == "1"
        or (
            shutil.which("minisign")
            and (desktop.CLIENT / "node_modules/.bin/tauri").is_file()
        ),
        "requires the Tauri CLI and minisign from the desktop workflow",
    )
    def test_signing_round_trip(self):
        # Disposable fixture key only, with no access to the release environment.
        key = self.root / "fixture.key"
        password = "local-test-only"
        subprocess.run(
            [
                desktop.CLIENT / "node_modules/.bin/tauri",
                "signer",
                "generate",
                "-w",
                key,
                "-p",
                password,
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        public = (self.root / "fixture.key.pub").read_text().strip()
        desktop.collect(self.builds, self.output, self.release)
        desktop.sign(
            self.output, self.release, public, key.read_text().strip(), password
        )
        manifest = json.loads((self.output / "latest.json").read_text())
        self.assertEqual(manifest["version"], self.release)
        self.assertEqual(set(manifest["platforms"]), set(desktop.TARGETS))
        for target, name in self.packages.items():
            if target == "linux-x86_64-flatpak":
                desktop.verify(
                    self.output / name,
                    (self.output / f"{name}.sig").read_text().strip(),
                    public,
                    self.release,
                )
                continue
            platform = manifest["platforms"][target]
            self.assertEqual(
                platform["url"],
                f"https://github.com/{desktop.REPOSITORY}/releases/download/v{self.release}/{name}",
            )
            self.assertEqual(
                platform["signature"], (self.output / f"{name}.sig").read_text().strip()
            )
        if os.environ.get("STREAMARR_TEST_DESKTOP_UPGRADE") == "1":
            for target in ("linux-x86_64-portable", "linux-x86_64-appimage"):
                with self.subTest(target=target):
                    self.exercise_plugin(manifest, target)
        asset = manifest["platforms"]["linux-x86_64-deb"]
        package = self.output / self.packages["linux-x86_64-deb"]
        with self.assertRaisesRegex(ValueError, "version or filename"):
            desktop.verify(package, asset["signature"], public, "2026.12.0")
        package.write_bytes(b"unrelated data")
        with self.assertRaises(subprocess.CalledProcessError):
            desktop.verify(package, asset["signature"], public, self.release)

    def exercise_plugin(self, data, target):
        """Use a temporary HTTPS origin and a throwaway install path."""
        import http.server
        import ssl
        import threading
        from functools import partial

        key, cert = self.root / "tls.key", self.root / "tls.crt"
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-days",
                "1",
                "-subj",
                "/CN=localhost",
                "-addext",
                "subjectAltName=IP:127.0.0.1",
                "-keyout",
                key,
                "-out",
                cert,
            ],
            check=True,
            stderr=subprocess.DEVNULL,
        )
        handler = partial(http.server.SimpleHTTPRequestHandler, directory=self.output)
        with http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.load_cert_chain(cert, key)
            server.socket = context.wrap_socket(server.socket, server_side=True)
            origin = f"https://127.0.0.1:{server.server_port}"
            package = self.packages[target]
            entry = data["platforms"][target]
            (self.root / "installed").write_bytes(b"old")
            (self.output / "other").write_bytes((self.output / package).read_bytes())
            (self.output / "incomplete").write_bytes(b"incomplete")
            for case, name, release in [
                ("older", package, "2026.12.0-beta.1"),
                ("mismatch", package, "2026.12.0-beta.4"),
                ("corrupt", "incomplete", self.release),
                ("wrongTarget", "other", self.release),
                ("latest", package, self.release),
            ]:
                manifest = {
                    "version": release,
                    "platforms": {target: {**entry, "url": f"{origin}/{name}"}},
                }
                (self.output / f"{case}.json").write_text(json.dumps(manifest))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                subprocess.run(
                    [
                        "cargo",
                        "test",
                        "--locked",
                        "--lib",
                        "commands::update::integration::signed_upgrade",
                        "--",
                        "--ignored",
                        "--exact",
                    ],
                    cwd=desktop.SHELL,
                    env={
                        **os.environ,
                        "STREAMARR_UPDATE_TEST_URL": origin,
                        "STREAMARR_UPDATE_TEST_TARGET": target,
                        "STREAMARR_UPDATE_FIXTURE": str(self.root),
                        "SSL_CERT_FILE": str(cert),
                    },
                    check=True,
                )
            finally:
                server.shutdown()
                thread.join()
