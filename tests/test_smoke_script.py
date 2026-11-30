"""scripts/smoke_test.sh against the real app served on a local port."""

import os
import pathlib
import subprocess
import threading

import pytest
from werkzeug.serving import make_server

from app.app import create_app

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "smoke_test.sh"


@pytest.fixture
def base_url(monkeypatch):
    monkeypatch.setenv("APP_VERSION", "abc123")
    server = make_server("127.0.0.1", 0, create_app())
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    thread.join()


def smoke(*arguments):
    environment = {**os.environ, "SMOKE_ATTEMPTS": "1", "no_proxy": "127.0.0.1", "NO_PROXY": "127.0.0.1"}
    return subprocess.run(["bash", str(SCRIPT), *arguments], env=environment, capture_output=True, text=True)


def test_passes_for_a_healthy_service_reporting_the_expected_version(base_url):
    assert smoke(base_url, "abc123").returncode == 0


def test_fails_when_a_different_version_is_running(base_url):
    result = smoke(base_url, "def456")

    assert result.returncode == 1
    assert "got abc123" in result.stderr


def test_fails_when_the_health_check_fails(base_url):
    assert smoke(f"{base_url}/missing").returncode != 0
