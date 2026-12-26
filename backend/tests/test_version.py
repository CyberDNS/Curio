"""The version the backend reports: the build's, or a local fallback."""

import json
import os
import subprocess
import sys
from pathlib import Path

from app.core import version

BACKEND = Path(__file__).resolve().parents[1]

# Imports the real app (not the test app of conftest) and prints what it reports
REPORT = """
import json
from fastapi.testclient import TestClient
from app.main import app
from app.api.endpoints import status

client = TestClient(app)
print(json.dumps({
    "root": client.get("/").json()["version"],
    "openapi": client.get("/openapi.json").json()["info"]["version"],
    "status": status.get_version(),
}))
"""


def report(env_version: str | None) -> dict:
    env = dict(os.environ)
    env.pop(version.ENV_VAR, None)
    if env_version is not None:
        env[version.ENV_VAR] = env_version
    result = subprocess.run(
        [sys.executable, "-c", REPORT],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(result.stdout.strip().splitlines()[-1])


class TestReadVersion:
    def test_build_version_wins(self, tmp_path):
        file = tmp_path / "VERSION"
        file.write_text("1.10.0\n")
        environ = {version.ENV_VAR: "1.10.1-dev.20261226153012"}
        assert version.read_version(environ, file) == "1.10.1-dev.20261226153012"

    def test_local_run_falls_back_to_version_file(self, tmp_path):
        file = tmp_path / "VERSION"
        file.write_text("1.10.0\n")
        assert version.read_version({version.ENV_VAR: " "}, file) == "1.10.0+local"

    def test_without_version_file_it_says_local(self, tmp_path):
        assert version.read_version({}, tmp_path / "VERSION") == "local"

    def test_repository_version_file_is_found(self):
        expected = version.VERSION_FILE.read_text().strip()
        assert version.read_version({}) == f"{expected}+local"


class TestReportedVersion:
    def test_real_app_reports_the_build_version(self):
        reported = report("1.10.1-dev.20261226153012")
        assert reported == {
            "root": "1.10.1-dev.20261226153012",
            "openapi": "1.10.1-dev.20261226153012",
            "status": "1.10.1-dev.20261226153012",
        }

    def test_real_app_without_build_version_is_local(self):
        expected = version.VERSION_FILE.read_text().strip() + "+local"
        reported = report(None)
        assert set(reported.values()) == {expected}

    def test_status_endpoint_reports_the_version(
        self, authenticated_client, monkeypatch
    ):
        monkeypatch.setattr("app.api.endpoints.status.get_version", lambda: "1.10.0")
        assert authenticated_client.get("/api/status").json()["version"] == "1.10.0"
