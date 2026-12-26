"""Media files are third-party content served from Curio's origin."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.media import MediaFiles


def test_media_files_cannot_run_script(tmp_path):
    (tmp_path / "old.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    )
    app = FastAPI()
    app.mount("/api/media", MediaFiles(directory=str(tmp_path)), name="media")

    response = TestClient(app).get("/api/media/old.svg")

    assert response.status_code == 200
    assert response.headers["content-security-policy"] == "default-src 'none'; sandbox"
    assert response.headers["x-content-type-options"] == "nosniff"
