import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.__main__ import main
from app.config import ROOT, Settings, load_settings
from app.main import create_app


def test_health_reports_what_is_in_use(local_settings: Settings, tmp_path: Path) -> None:
    app = create_app(local_settings, web_build=tmp_path / "none")
    client = TestClient(app, base_url="http://127.0.0.1")

    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "mailbox": "local", "reader": "saved"}
    assert client.get("/api/gmail").json()["in_use"] is False


def test_serves_the_built_page_without_hiding_the_api(
    local_settings: Settings, tmp_path: Path
) -> None:
    (tmp_path / "index.html").write_text("<title>Workspace</title>")
    app = create_app(local_settings, web_build=tmp_path)
    client = TestClient(app, base_url="http://127.0.0.1")

    assert "Workspace" in client.get("/").text
    assert client.get("/api/health").json()["status"] == "ok"


def test_program_stops_with_a_clear_message_when_a_secret_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Without the developer's .env. If it held a key, this would start the real program.
    monkeypatch.setattr("app.__main__.load_settings", lambda: load_settings(env_file=None))
    monkeypatch.setenv("READER", "gemini")

    with pytest.raises(SystemExit) as stopped:
        main()

    assert "GEMINI_API_KEY" in str(stopped.value)


def test_program_stops_with_a_clear_message_when_the_invoices_are_wrong(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "app"],
        cwd=ROOT,
        env={
            "MAILBOX": "local",
            "READER": "saved",
            "DATABASE_PATH": str(tmp_path / "test.db"),
            "INVOICES_FILE": str(tmp_path / "missing.csv"),
        },
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 1
    assert "missing.csv" in result.stderr
    assert "Traceback" not in result.stderr


def test_the_sign_in_code_is_not_logged(tmp_path: Path) -> None:
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    address = f"http://127.0.0.1:{port}/api/health?code=sign-in-code"
    settings = {
        "MAILBOX": "local",
        "READER": "saved",
        "PORT": str(port),
        "DATABASE_PATH": str(tmp_path / "test.db"),
    }
    with (tmp_path / "log").open("w+") as log:
        program = subprocess.Popen(
            [sys.executable, "-m", "app"], cwd=ROOT, env=settings, stdout=log, stderr=log
        )
        try:
            for _ in range(100):
                try:
                    with urllib.request.urlopen(address, timeout=5) as response:
                        assert response.status == 200
                    break
                except OSError:
                    time.sleep(0.1)
            else:
                raise AssertionError("the program did not start")
        finally:
            program.terminate()
            program.wait(timeout=10)
        log.seek(0)
        output = log.read()

    assert "Uvicorn running" in output  # we are looking at the right log
    assert "sign-in-code" not in output
