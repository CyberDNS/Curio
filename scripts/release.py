#!/usr/bin/env python3
"""Version and release helpers for the CI workflows (see RELEASE.md).

    release.py check-version [--tag vX.Y.Z]
        VERSION and frontend/package.json must agree; with --tag, the tag must
        name that version too. Fails with a message otherwise.

    release.py dev-version [REF]
        The version of a dev build: the patch after the newest release tag,
        then "-dev." and the commit's time in UTC, e.g. 1.10.1-dev.20261226153012.

    release.py promote VERSION --published FILE [--released] [--dry-run]
        Points the stable tags (latest, X, X.Y) of every image at the existing
        X.Y.Z image, by digest, without a rebuild. FILE lists the tags of the
        published, non-pre-release GitHub releases, one per line. A tag only
        moves when VERSION is the highest of those releases in its range, so
        publishing an older release never moves it backwards. --released says
        that VERSION was just published as a full release (the release event),
        in case the list does not show it yet. When an X.Y.Z image is missing,
        nothing moves.

Only the standard library, so it runs on any runner without a setup step.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Iterable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = "ghcr.io/cyberdns"
IMAGES = ("curio", "curio-backend", "curio-frontend")

VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")

Version = tuple[int, int, int]
Runner = Callable[[list[str]], str]


class ReleaseError(Exception):
    """A check failed; the message says what to do."""


def parse_version(text: str) -> Version:
    match = VERSION_RE.match(text.strip())
    if not match:
        raise ReleaseError(f"'{text.strip()}' is not a version of the form X.Y.Z")
    return tuple(int(part) for part in match.groups())  # type: ignore[return-value]


def parse_tag(tag: str) -> Version | None:
    """X.Y.Z of a release tag vX.Y.Z; None for any other tag."""
    match = TAG_RE.match(tag.strip())
    return tuple(int(p) for p in match.groups()) if match else None  # type: ignore[return-value]


def fmt(version: Version) -> str:
    return ".".join(str(part) for part in version)


# --- check-version ----------------------------------------------------------


def read_versions(root: Path = ROOT) -> tuple[str, str]:
    """The version in VERSION and in frontend/package.json."""
    version_file = (root / "VERSION").read_text().strip()
    package = json.loads((root / "frontend" / "package.json").read_text())
    return version_file, str(package.get("version", ""))


def check_version(root: Path = ROOT, tag: str | None = None) -> str:
    """The checked version; raises ReleaseError on any mismatch."""
    version_file, package = read_versions(root)
    parse_version(version_file)
    if version_file != package:
        raise ReleaseError(
            f"VERSION says {version_file} but frontend/package.json says {package}; "
            "set both to the same version"
        )
    if tag is not None:
        if parse_tag(tag) is None:
            raise ReleaseError(f"Tag {tag} is not a release tag of the form vX.Y.Z")
        if tag != f"v{version_file}":
            raise ReleaseError(
                f"Tag {tag} does not match VERSION and frontend/package.json "
                f"({version_file}); bump both and tag v{version_file}, or delete the tag"
            )
    return version_file


# --- dev-version ------------------------------------------------------------


def git(args: list[str], cwd: Path) -> str:
    env = dict(os.environ, TZ="UTC")
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True
    ).stdout.strip()


def dev_version(root: Path = ROOT, ref: str = "HEAD") -> str:
    """The patch after the newest release tag, then -dev.<commit time in UTC>.

    The commit time grows from commit to commit, and the base after the last
    release keeps dev builds above it. Needs the tags (fetch-depth: 0).
    """
    releases = [
        v for t in git(["tag", "--list", "v*"], root).split() if (v := parse_tag(t))
    ]
    major, minor, patch = max(releases, default=(0, 0, 0))
    stamp = git(
        ["log", "-1", "--format=%cd", "--date=format-local:%Y%m%d%H%M%S", ref], root
    )
    return f"{major}.{minor}.{patch + 1}-dev.{stamp}"


# --- promote ----------------------------------------------------------------


def stable_tags(version: Version, published: Iterable[Version]) -> list[str]:
    """The stable tags that may point at version, given the published releases.

    latest: the highest of all; X: the highest of major X; X.Y: the highest of
    minor X.Y. Equal counts as highest, so running it again changes nothing.
    """
    published = set(published) | {version}
    major, minor, _ = version
    tags = []
    if version == max(published):
        tags.append("latest")
    if version == max(v for v in published if v[0] == major):
        tags.append(f"{major}")
    if version == max(v for v in published if v[:2] == (major, minor)):
        tags.append(f"{major}.{minor}")
    return tags


def read_published(lines: Iterable[str]) -> set[Version]:
    """Release versions of a list of tags; other tags are ignored."""
    return {v for line in lines if (v := parse_tag(line))}


def docker(args: list[str]) -> str:
    result = subprocess.run(
        ["docker", "buildx", "imagetools", *args], capture_output=True, text=True
    )
    if result.returncode != 0:
        raise ReleaseError(result.stderr.strip() or result.stdout.strip())
    return result.stdout.strip()


def digest_of(ref: str, run: Runner) -> str:
    """The digest the reference points at."""
    out = run(["inspect", ref, "--format", "{{json .Manifest}}"])
    digest = json.loads(out).get("digest", "")
    if not digest.startswith("sha256:"):
        raise ReleaseError(f"No digest for {ref}")
    return digest


def promote(
    version_text: str,
    published: set[Version],
    released: bool = False,
    dry_run: bool = False,
    run: Runner = docker,
    log: Callable[[str], None] = print,
    registry: str = REGISTRY,
    images: Iterable[str] = IMAGES,
) -> list[str]:
    """Move the stable tags of all images to the X.Y.Z image; returns the tags moved."""
    version = parse_version(version_text)
    name = fmt(version)
    if released:
        published = published | {version}
    elif version not in published:
        raise ReleaseError(
            f"v{name} is not a published release, or it is a pre-release: "
            "publish it as a full release first"
        )

    tags = stable_tags(version, published)
    if not tags:
        log(f"A newer release is published in every range of {name}: no tag moves")
        return []

    # Every image first, so a missing one stops the run before any tag moves
    digests = {}
    missing = []
    for image in images:
        ref = f"{registry}/{image}:{name}"
        try:
            digests[image] = digest_of(ref, run)
        except (ReleaseError, ValueError) as error:
            missing.append(f"{ref} ({error})")
    if missing:
        raise ReleaseError(
            "These images do not exist, so no stable tag was moved:\n  "
            + "\n  ".join(missing)
        )

    for image, digest in digests.items():
        targets = [f"{registry}/{image}:{tag}" for tag in tags]
        log(f"{image}: {', '.join(tags)} -> {name} ({digest})")
        if dry_run:
            continue
        # --prefer-index=false copies a single-platform image as it is; by
        # default buildx wraps it in a new index, which has another digest.
        args = ["create", "--prefer-index=false"]
        for target in targets:
            args += ["--tag", target]
        run([*args, f"{registry}/{image}@{digest}"])
        for target in targets:
            moved = digest_of(target, run)
            if moved != digest:
                raise ReleaseError(f"{target} points at {moved}, expected {digest}")
    return tags


# --- command line -----------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)

    check = commands.add_parser("check-version")
    check.add_argument("--tag")

    dev = commands.add_parser("dev-version")
    dev.add_argument("ref", nargs="?", default="HEAD")

    stable = commands.add_parser("promote")
    stable.add_argument("version")
    stable.add_argument("--published", type=Path, required=True)
    stable.add_argument("--released", action="store_true")
    stable.add_argument("--dry-run", action="store_true")

    args = parser.parse_args(argv)
    try:
        if args.command == "check-version":
            print(check_version(tag=args.tag))
        elif args.command == "dev-version":
            print(dev_version(ref=args.ref))
        else:
            published = read_published(args.published.read_text().splitlines())
            tags = promote(args.version, published, args.released, args.dry_run)
            summary = os.environ.get("GITHUB_STEP_SUMMARY")
            if summary:
                moved = ", ".join(tags) if tags else "nothing (a newer release exists)"
                with open(summary, "a") as out:
                    out.write(f"### Stable tags for {args.version}\nMoved: {moved}\n")
    except ReleaseError as error:
        print(
            f"::error::{error}" if os.environ.get("GITHUB_ACTIONS") else error,
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
