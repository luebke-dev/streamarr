"""Publish the Firebase bundle from a successful Streamarr tag workflow."""

import argparse
import hashlib
import json
import os
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from http.client import HTTPException, HTTPSConnection
from pathlib import Path
from urllib.parse import quote

from . import version

PACKAGE = "dev.luebke.streamarr"
ANDROID = "{http://schemas.android.com/apk/res/android}"
EDITS = f"/androidpublisher/v3/applications/{PACKAGE}/edits"


@dataclass(frozen=True)
class Release:
    name: str
    code: int
    track: str


def check_bundle(manifest: bytes, release: str, tag: str) -> Release:
    """Check the compiled manifest before using the upload key or API token."""
    year, month, patch, sequence = version.parse(release)
    code = (
        (((year - 2000) * 100 + month) * 100 + patch) * version.FINAL + sequence
    ) * 10
    root = ET.fromstring(manifest)
    if (
        tag != f"v{release}"
        or root.get("package") != PACKAGE
        or root.get(ANDROID + "versionName") != release
        or root.get(ANDROID + "versionCode") != str(code)
    ):
        raise ValueError("Bundle package, version or release tag mismatch")
    sdk = root.find("uses-sdk")
    if sdk is None or int(sdk.get(ANDROID + "targetSdkVersion", "0")) < 36:
        raise ValueError("Play builds must target API 36 or newer")
    app = root.find("application")
    if (
        app is None
        or app.get(ANDROID + "debuggable", "false") != "false"
        or not any(
            service.get(ANDROID + "name")
            == "media.streamarr.player.SessionMessagingService"
            for service in app.findall("service")
        )
    ):
        raise ValueError("Expected the release Firebase build")
    return Release(release, code, "alpha" if sequence < version.FINAL else "production")


def check_play_assets(bundle: Path) -> None:
    """Reject the regular Firebase build before signing or sending a bundle."""
    excluded = (
        "MembershipPage-",
        "EditPackagePage-",
        "PackagesPage-",
        "VouchersPage-",
        "PaymentMethodDialog-",
    )
    with zipfile.ZipFile(bundle) as archive:
        scripts = [
            f
            for f in archive.namelist()
            if f.startswith("base/assets/public/") and f.endswith(".js")
        ]
        if not scripts:
            raise ValueError("Bundle has no Streamarr web assets")
        for path in scripts:
            if any(name in path for name in excluded):
                raise ValueError("Bundle includes a subscription management page")
            source = archive.read(path)
            if b"js.stripe.com" in source or b"/api/billing/stripe" in source:
                raise ValueError("Bundle includes checkout code")


class Publisher:
    """Use only the Android Publisher host and never follow a redirect with credentials."""

    def __init__(self, token: str):
        if not token:
            raise ValueError("Missing Play access token")
        self.token = token

    def request(self, method: str, path: str, data=None) -> dict:
        headers = {"Authorization": f"Bearer {self.token}"}
        body = None
        if isinstance(data, bytes):
            body = data
            headers["Content-Type"] = "application/octet-stream"
        elif data is not None:
            body = json.dumps(data).encode()
            headers["Content-Type"] = "application/json"

        connection = HTTPSConnection("androidpublisher.googleapis.com", timeout=180)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            result = response.read()
            if response.status // 100 != 2:
                raise RuntimeError(
                    f"Play rejected {method} {path} (HTTP {response.status})"
                )
            return json.loads(result) if result else {}
        finally:
            connection.close()


def publish(api: Publisher, release: Release, bundle: bytes) -> None:
    edit_id = api.request("POST", EDITS, {})["id"]
    edit = f"{EDITS}/{quote(edit_id, safe='')}"
    track = f"{edit}/tracks/{release.track}"
    try:
        current = api.request("GET", track)
        if current.get("track") != release.track:
            raise ValueError("Unexpected Google Play track")
        for entry in current.get("releases", []):
            if entry["status"] != "completed":
                raise ValueError("Resolve the existing draft or staged rollout first")
            if any(int(code) >= release.code for code in entry["versionCodes"]):
                raise ValueError(
                    "The track already contains this version or a newer one"
                )

        uploaded = api.request(
            "POST", f"/upload{edit}/bundles?uploadType=media", bundle
        )
        if (
            uploaded["versionCode"] != release.code
            or uploaded["sha256"] != hashlib.sha256(bundle).hexdigest()
        ):
            raise ValueError("Google Play received an unexpected bundle")
        target = {
            "name": release.name,
            "versionCodes": [str(release.code)],
            "status": "completed",
        }
        api.request("PUT", track, {"track": release.track, "releases": [target]})
        api.request("POST", f"{edit}:validate")
        # The API default would cancel an earlier review.
        api.request("POST", f"{edit}:commit?changesInReviewBehavior=ERROR_IF_IN_REVIEW")
    except Exception:
        try:
            api.request("DELETE", edit)
        except (OSError, HTTPException, RuntimeError, ValueError) as cleanup:
            print(f"Could not discard the pending Play edit ({type(cleanup).__name__})")
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["check", "publish"])
    args = parser.parse_args()
    bundle = Path(
        "play/upload.aab" if args.command == "publish" else "play/streamarr-play.aab"
    )
    check_play_assets(bundle)
    release = check_bundle(
        Path("play/manifest.xml").read_bytes(),
        version.read_version(),
        os.environ["GITHUB_REF_NAME"],
    )
    expected = "play-closed" if release.track == "alpha" else "play-production"
    if os.environ.get("PLAY_ENVIRONMENT") != expected:
        raise ValueError(f"Expected {expected} for {release.name}")
    print(f"{PACKAGE} {release.name} ({release.code}) -> {release.track}")
    if args.command == "publish":
        publish(
            Publisher(os.environ["PLAY_ACCESS_TOKEN"]),
            release,
            bundle.read_bytes(),
        )


if __name__ == "__main__":
    main()
