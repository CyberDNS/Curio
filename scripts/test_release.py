"""Tests of release.py: python3 -m unittest discover -s scripts"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import release
from release import ReleaseError


def versions(*texts):
    return {release.parse_version(t) for t in texts}


class CheckVersionTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        (self.root / "frontend").mkdir()
        self.write("1.10.0", "1.10.0")

    def write(self, version_file, package):
        (self.root / "VERSION").write_text(version_file + "\n")
        (self.root / "frontend" / "package.json").write_text(
            json.dumps({"name": "curio-frontend", "version": package})
        )

    def test_matching_files_pass(self):
        self.assertEqual(release.check_version(self.root), "1.10.0")

    def test_matching_tag_passes(self):
        self.assertEqual(release.check_version(self.root, "v1.10.0"), "1.10.0")

    def test_files_that_differ_fail(self):
        self.write("1.10.0", "1.9.1")
        with self.assertRaisesRegex(ReleaseError, "package.json says 1.9.1"):
            release.check_version(self.root)

    def test_tag_of_another_version_fails(self):
        with self.assertRaisesRegex(ReleaseError, "Tag v1.10.1 does not match"):
            release.check_version(self.root, "v1.10.1")

    def test_tag_without_v_or_with_suffix_fails(self):
        for tag in ("1.10.0", "v1.10.0-rc1", "v1.10"):
            with self.subTest(tag=tag), self.assertRaises(ReleaseError):
                release.check_version(self.root, tag)

    def test_version_that_is_not_semver_fails(self):
        self.write("1.10", "1.10")
        with self.assertRaises(ReleaseError):
            release.check_version(self.root)

    def test_repository_files_agree(self):
        release.check_version()


class DevVersionTest(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        self.git("init", "-q")

    def git(self, *args, date="2026-12-26T15:30:12+01:00"):
        env = dict(
            os.environ,
            GIT_AUTHOR_NAME="t",
            GIT_AUTHOR_EMAIL="t@example.com",
            GIT_COMMITTER_NAME="t",
            GIT_COMMITTER_EMAIL="t@example.com",
            GIT_AUTHOR_DATE=date,
            GIT_COMMITTER_DATE=date,
        )
        subprocess.run(
            ["git", "-c", "tag.gpgSign=false", "-c", "commit.gpgSign=false", *args],
            cwd=self.repo,
            env=env,
            check=True,
            capture_output=True,
        )

    def commit(self, **kwargs):
        self.git("commit", "-q", "--allow-empty", "-m", "c", **kwargs)

    def test_patch_after_newest_release_and_commit_time_in_utc(self):
        self.commit(date="2026-01-01T00:00:00Z")
        for tag in ("v1.9.1", "v1.10.0", "v1.2.9", "v2.0.0-rc1", "latest"):
            self.git("tag", tag)
        self.commit()
        self.assertEqual(release.dev_version(self.repo), "1.10.1-dev.20261226143012")

    def test_without_release_tags(self):
        self.commit()
        self.assertEqual(release.dev_version(self.repo), "0.0.1-dev.20261226143012")

    def test_dev_version_ranks_above_the_release(self):
        self.commit()
        self.git("tag", "v1.10.0")
        dev = release.dev_version(self.repo)
        self.assertTrue(dev.startswith("1.10.1-dev."))


class StableTagsTest(unittest.TestCase):
    published = versions("1.8.0", "1.9.0", "1.9.1", "1.10.0")

    def tags(self, version, published=None):
        return release.stable_tags(
            release.parse_version(version),
            self.published if published is None else published,
        )

    def test_newest_release_moves_all_tags(self):
        self.assertEqual(self.tags("1.10.0"), ["latest", "1", "1.10"])

    def test_new_release_above_all(self):
        self.assertEqual(self.tags("1.10.1"), ["latest", "1", "1.10"])

    def test_older_minor_moves_only_its_minor(self):
        # 1.9.2 after 1.10.0 may move 1.9 but never 1 or latest
        self.assertEqual(self.tags("1.9.2"), ["1.9"])

    def test_older_patch_in_same_minor_moves_nothing(self):
        self.assertEqual(self.tags("1.9.0"), [])

    def test_new_major_after_old_major_fix(self):
        published = versions("1.10.0", "2.0.0")
        self.assertEqual(self.tags("1.10.1", published), ["1", "1.10"])

    def test_first_release(self):
        self.assertEqual(self.tags("1.0.0", set()), ["latest", "1", "1.0"])


class FakeRegistry:
    """Image tags with digests, answering like docker buildx imagetools."""

    def __init__(self, tags):
        self.tags = dict(tags)
        self.calls = []

    def __call__(self, args):
        self.calls.append(args)
        if args[0] == "inspect":
            ref = args[1]
            if "@" in ref:
                return json.dumps({"digest": ref.split("@")[1]})
            if ref not in self.tags:
                raise ReleaseError(f"{ref}: not found")
            return json.dumps({"digest": self.tags[ref]})
        if args[0] == "create":
            source = args[-1].split("@")[1]
            # Like buildx: a single-platform image is wrapped in a new index
            # (another digest) unless told to copy it as it is.
            digest = source if "--prefer-index=false" in args else f"{source}-index"
            for i, arg in enumerate(args):
                if arg == "--tag":
                    self.tags[args[i + 1]] = digest
            return ""
        raise AssertionError(args)

    def creates(self):
        return [c for c in self.calls if c[0] == "create"]


def registry_with(version, images=release.IMAGES, missing=()):
    return FakeRegistry(
        {
            f"{release.REGISTRY}/{image}:{version}": f"sha256:{image}-{version}"
            for image in images
            if image not in missing
        }
    )


class PromoteTest(unittest.TestCase):
    published = versions("1.9.1", "1.10.0")

    def promote(self, version, registry, **kwargs):
        kwargs.setdefault("published", self.published)
        return release.promote(version, run=registry, log=lambda _: None, **kwargs)

    def test_moves_all_tags_of_all_images_by_digest(self):
        registry = registry_with("1.10.1")
        tags = self.promote("1.10.1", registry, released=True)
        self.assertEqual(tags, ["latest", "1", "1.10"])
        for image in release.IMAGES:
            for tag in tags:
                self.assertEqual(
                    registry.tags[f"{release.REGISTRY}/{image}:{tag}"],
                    f"sha256:{image}-1.10.1",
                )
        self.assertEqual(len(registry.creates()), 3)

    def test_copies_the_image_unchanged(self):
        registry = registry_with("1.10.1")
        self.promote("1.10.1", registry, released=True)
        for call in registry.creates():
            self.assertIn("--prefer-index=false", call)

    def test_rerun_over_wrapped_tags_restores_the_digest(self):
        registry = registry_with("1.10.1")
        for tag in ("latest", "1", "1.10"):
            registry.tags[f"{release.REGISTRY}/curio:{tag}"] = "sha256:wrapped"
        self.promote("1.10.1", registry, released=True)
        for image in release.IMAGES:
            for tag in ("latest", "1", "1.10"):
                self.assertEqual(
                    registry.tags[f"{release.REGISTRY}/{image}:{tag}"],
                    f"sha256:{image}-1.10.1",
                )

    def test_older_release_moves_only_its_minor(self):
        registry = registry_with("1.9.2")
        self.promote("1.9.2", registry, released=True)
        moved = {
            ref.rsplit(":", 1)[1]
            for ref, digest in registry.tags.items()
            if digest.endswith("1.9.2")
        }
        self.assertEqual(moved, {"1.9.2", "1.9"})

    def test_nothing_moves_when_newer_exists(self):
        registry = registry_with("1.9.0")
        self.assertEqual(
            self.promote("1.9.0", registry, published=versions("1.9.0", "1.9.1")), []
        )
        self.assertEqual(registry.calls, [])

    def test_missing_image_moves_no_tag_of_any_image(self):
        registry = registry_with("1.10.1", missing=("curio-frontend",))
        with self.assertRaisesRegex(ReleaseError, "curio-frontend:1.10.1"):
            self.promote("1.10.1", registry, released=True)
        self.assertEqual(registry.creates(), [])

    def test_by_hand_needs_a_published_full_release(self):
        # A pre-release or draft is not in the published list
        registry = registry_with("1.10.1")
        with self.assertRaisesRegex(ReleaseError, "not a published release"):
            self.promote("1.10.1", registry)
        self.assertEqual(registry.calls, [])

    def test_by_hand_for_a_published_release(self):
        registry = registry_with("1.10.0")
        self.assertEqual(self.promote("1.10.0", registry), ["latest", "1", "1.10"])

    def test_dry_run_checks_images_but_moves_nothing(self):
        registry = registry_with("1.10.1")
        self.promote("1.10.1", registry, released=True, dry_run=True)
        self.assertEqual(registry.creates(), [])

    def test_version_with_v_is_refused(self):
        with self.assertRaises(ReleaseError):
            self.promote("v1.10.1", registry_with("1.10.1"), released=True)

    def test_read_published_ignores_other_tags(self):
        self.assertEqual(
            release.read_published(["v1.10.0", "v2.0.0-rc1", "", "nightly", "v1.9.1"]),
            versions("1.10.0", "1.9.1"),
        )


if __name__ == "__main__":
    unittest.main()
