"""Tests of compose_install.py: python3 -m unittest discover -s scripts"""

import unittest

import compose_install
from compose_install import ReadmeError

README = """\
# Curio

## Installation

### Option 1: Docker Compose (Recommended)

1. **Download:**

   ```bash
   curl -fsSLO https://example.org/compose.yaml
   ```

   ```yaml
   services:
     db:
       image: pgvector/pgvector:pg17
   ```

2. **Create a `.env` file:**

   ```bash
   # Sessions
   SECRET_KEY=the-output-of-openssl-rand-hex-32
   OPENAI_API_KEY=sk-your-api-key
   CORS_ORIGINS=https://curio.example.com
   ```

3. **Start:**

   ```bash
   docker compose up -d
   ```

### Option 2: Unraid

```bash
docker network create curio
```

## Updating

```bash
docker compose pull
docker compose up -d
```
"""


class ReadmeTest(unittest.TestCase):
    def test_block_by_section_and_content(self):
        self.assertEqual(
            compose_install.block(README, "Updating", "pull"),
            "docker compose pull\ndocker compose up -d\n",
        )
        self.assertEqual(
            compose_install.block(README, "Option 1", "up -d"), "docker compose up -d\n"
        )

    def test_section_ends_at_next_heading(self):
        with self.assertRaises(ReadmeError):
            compose_install.block(README, "Option 1", "network create")

    def test_missing_section(self):
        with self.assertRaises(ReadmeError):
            compose_install.block(README, "Option 9", "up")

    def test_compose_block_must_equal_the_file(self):
        same = "services:\n  db:\n    image: pgvector/pgvector:pg17\n"
        self.assertEqual(compose_install.check_readme(README, same), [])
        diff = compose_install.check_readme(README, same.replace("pg17", "pg16"))
        self.assertTrue(any("pg16" in line for line in diff))

    def test_env_replaces_and_adds(self):
        text = compose_install.env(
            README, {"SECRET_KEY": "abc", "COOKIE_SECURE": "false"}
        )
        self.assertIn("OPENAI_API_KEY=sk-your-api-key\n", text)
        self.assertIn("SECRET_KEY=abc\n", text)
        self.assertNotIn("openssl", text)
        self.assertTrue(text.endswith("COOKIE_SECURE=false\n"))
        self.assertIn("# Sessions\n", text)

    def test_overrides_need_key_and_value(self):
        self.assertEqual(compose_install.parse_overrides(["A=b=c"]), {"A": "b=c"})
        with self.assertRaises(ReadmeError):
            compose_install.parse_overrides(["A"])

    def test_the_real_readme(self):
        readme = compose_install.README.read_text()
        self.assertEqual(
            compose_install.check_readme(readme, compose_install.COMPOSE.read_text()),
            [],
        )
        text = compose_install.env(readme, {})
        for key in (
            "SECRET_KEY",
            "OPENAI_API_KEY",
            "OAUTH_CLIENT_ID",
            "OAUTH_CLIENT_SECRET",
            "OAUTH_SERVER_METADATA_URL",
            "OAUTH_REDIRECT_URI",
        ):
            self.assertIn(f"\n{key}=", text)
        self.assertNotIn("DEV_MODE", text)
        # Version 2 needs no database settings and no database service
        self.assertNotIn("POSTGRES", text)
        self.assertNotIn("POSTGRES", compose_install.COMPOSE.read_text())
        self.assertIn("curio-data:/app/data", compose_install.COMPOSE.read_text())
        # Moving from 1.x: the 1.x stack with version 2 and its data folder
        moving = compose_install.block(readme, "Moving from Curio 1.x", "services:")
        for line in ("curio:2", "curio-data:/app/data", "POSTGRES_HOST: db", "db-data:"):
            self.assertIn(line, moving)
        self.assertIn(
            "docker compose pull",
            compose_install.block(readme, "Moving from Curio 1.x", "pull"),
        )
        self.assertNotIn("DEV_MODE", compose_install.COMPOSE.read_text())
        self.assertIn(
            "docker compose pull", compose_install.block(readme, "Updating", "pull")
        )


class Last1xRelease(unittest.TestCase):
    WITH_DB = "services:\n  db:\n    image: pgvector/pgvector:pg17\n"
    NO_DB = "services:\n  curio:\n    image: ghcr.io/cyberdns/curio:2\n"
    TAGS = ["v1.9.0", "v1.10.0", "v1.16.0", "v1.17.0"]

    def pick(self, building="", tags=None, **composes):
        by_tag = {t: self.WITH_DB for t in (tags or self.TAGS)}
        by_tag.update({k.replace("_", "."): v for k, v in composes.items()})
        return compose_install.last_1x_release(
            tags or self.TAGS, by_tag.__getitem__, building
        )

    def test_building_a_1x_tag_never_picks_itself(self):
        self.assertEqual(self.pick("v1.17.0"), "v1.16.0")

    def test_1x_tag_with_the_2_0_code_is_skipped(self):
        self.assertEqual(self.pick(v1_17_0=self.NO_DB), "v1.16.0")

    def test_building_a_2x_tag(self):
        self.assertEqual(self.pick("v2.0.0", v1_17_0=self.NO_DB), "v1.16.0")

    def test_newest_by_version_not_by_name(self):
        self.assertEqual(self.pick(tags=["v1.9.0", "v1.10.0"]), "v1.10.0")

    def test_no_release_with_db(self):
        with self.assertRaises(ReadmeError):
            self.pick(tags=["v1.1.0"], v1_1_0=self.NO_DB)


if __name__ == "__main__":
    unittest.main()
