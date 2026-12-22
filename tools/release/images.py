"""Verify the tested manifests, sign them and pin the same bytes in Compose."""

import argparse
import os
import re
import subprocess
from pathlib import Path

IMAGES = ("backend", "frontend", "lightrays", "torrent", "usenet", "retro")
ISSUER = "https://token.actions.githubusercontent.com"
ROOT = Path(__file__).resolve().parents[2]
DEPLOY = ROOT / "deployment/docker"
MANIFEST = re.compile(r"sha256:[0-9a-f]{64}")


def digest(ref: str) -> str:
    value = subprocess.check_output(
        [
            "docker",
            "buildx",
            "imagetools",
            "inspect",
            "--format",
            "{{.Manifest.Digest}}",
            ref,
        ],
        text=True,
    ).strip()
    if not MANIFEST.fullmatch(value):
        raise ValueError(f"Missing registry digest for {ref}")
    return value


def verify(ref: str, identity: str, revision: str) -> None:
    subprocess.run(
        [
            "cosign",
            "verify",
            "--certificate-identity",
            identity,
            "--certificate-oidc-issuer",
            ISSUER,
            "--certificate-github-workflow-sha",
            revision,
            ref,
        ],
        stdout=subprocess.DEVNULL,
        check=True,
    )


def resolve(
    repo: str, revision: str, *, artifacts: Path | None = None
) -> dict[str, str]:
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise ValueError("Expected a complete source revision")
    ref = os.environ["GITHUB_REF"] if artifacts else "refs/heads/main"
    identity = f"https://github.com/{repo}/.github/workflows/images.yml@{ref}"
    registry = f"ghcr.io/{repo.split('/')[0].lower()}"
    targets = {}
    for image in IMAGES:
        base = f"{registry}/streamarr-{image}"
        if artifacts:
            expected = (artifacts / f"streamarr-{image}.digest").read_text().strip()
            candidate = f"{base}:build-{os.environ['GITHUB_RUN_ID']}"
            if not MANIFEST.fullmatch(expected) or digest(candidate) != expected:
                raise ValueError(f"Build output changed for {image}")
        else:
            expected = digest(f"{base}:sha-{revision}")
        targets[image] = f"{base}@{expected}"

    # No channel moves until every signature passes the same identity check.
    for target in targets.values():
        if artifacts:
            subprocess.run(["cosign", "sign", "--yes", target], check=True)
        verify(target, identity, revision)
    return targets


def promote(targets: dict[str, str], tags: list[str]) -> None:
    if not tags or any(
        not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", tag) for tag in tags
    ):
        raise ValueError("Invalid image tag")
    for target in targets.values():
        base, expected = target.split("@")
        args = ["docker", "buildx", "imagetools", "create", "--prefer-index=false"]
        for tag in tags:
            args.extend(["--tag", f"{base}:{tag}"])
        subprocess.run([*args, target], check=True)
        if digest(f"{base}:{tags[0]}") != expected:
            raise ValueError(f"Unexpected manifest after promotion of {base}")


def pin_compose(source: str, pins: dict[str, str]) -> str:
    def replace(match):
        return match[1] + pins[match[2]] + "}"

    return re.sub(r"(/streamarr-([\w-]+):\$\{IMAGE_TAG:-)[^}]+}", replace, source)


def write_files(targets: dict[str, str], tag: str, *, preview: bool) -> None:
    pins = {name: tag + "@" + target.split("@")[1] for name, target in targets.items()}
    for name in ("docker-compose.yml", "runner.yaml"):
        source = DEPLOY / name
        output = (
            source
            if preview
            else Path("compose.yaml" if name.endswith(".yml") else name)
        )
        output.write_text(pin_compose(source.read_text(), pins))

    if preview:
        values = ROOT / "deployment/helm/streamarr/values.yaml"
        source = values.read_text()
        source = re.sub(
            r'(repository: streamarr-([\w-]+)\n +tag: ")[^"]+"',
            lambda m: m[1] + pins[m[2]] + '"',
            source,
        )
        values.write_text(source)
    else:
        Path("streamarr.env.example").write_bytes(
            (DEPLOY / ".env.example").read_bytes()
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--preview",
        metavar="COMMIT",
        help="Update the checked-in preview after signature verification",
    )
    parser.add_argument("--publish", metavar="TAGS", help="Promote a tested CI build")
    args = parser.parse_args()
    if args.preview and not args.publish:
        targets = resolve("luebke-dev/streamarr", args.preview)
        write_files(targets, f"sha-{args.preview}", preview=True)
    elif (
        args.publish
        and not args.preview
        and os.environ.get("GITHUB_EVENT_NAME") == "push"
    ):
        sha = os.environ["GITHUB_SHA"]
        targets = resolve(
            os.environ["GITHUB_REPOSITORY"], sha, artifacts=Path("digests")
        )
        promote(targets, [f"sha-{sha}", *args.publish.split()])
        if os.environ["GITHUB_REF_TYPE"] == "tag":
            write_files(
                targets, os.environ["GITHUB_REF_NAME"].removeprefix("v"), preview=False
            )
    else:
        parser.error(
            "Use --preview <commit> locally or --publish <tags> from a trusted push"
        )


if __name__ == "__main__":
    main()
