import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import ROOT, load_settings
from app.main import create_app


def test_health_reports_what_is_in_use(tmp_path: Path) -> None:
    client = TestClient(create_app(load_settings(env_file=None), web_build=tmp_path / "none"))

    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "mailbox": "local", "reader": "saved"}


def test_serves_the_built_page_without_hiding_the_api(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<title>Workspace</title>")
    client = TestClient(create_app(load_settings(env_file=None), web_build=tmp_path))

    assert "Workspace" in client.get("/").text
    assert client.get("/api/health").json()["status"] == "ok"


def test_program_stops_with_a_clear_message_when_a_secret_is_missing() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "app"],
        cwd=ROOT,
        env={"READER": "gemini", "GEMINI_API_KEY": ""},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 1
    assert "GEMINI_API_KEY" in result.stderr
    assert "Traceback" not in result.stderr
