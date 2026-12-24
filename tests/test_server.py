"""Tests for the web server's launcher (soundtrackid.server)."""

import logging
import os
import signal
import subprocess
import sys

import pytest
import uvicorn

from soundtrackid import server
from soundtrackid.server import _configure_logging, main
from soundtrackid.web.data import log_path


def test_main(monkeypatch) -> None:
    """main() logs to the app's log file and starts uvicorn with the default
    host and port."""
    calls = []
    logs = []

    def fake_run(app, **kwargs):
        calls.append((app, kwargs))

    monkeypatch.setattr("sys.argv", ["soundtrackid"])
    monkeypatch.setattr(uvicorn, "run", fake_run)
    monkeypatch.setattr(server, "_configure_logging", logs.append)

    main()

    assert logs == [log_path()]
    assert calls == [
        (
            "soundtrackid.web.app:app",
            {"host": "127.0.0.1", "port": 8000, "reload": False},
        )
    ]


def test_server_log_keeps_progress_and_warnings(tmp_path) -> None:
    """The desktop app has no console, so the file is all that is left. Other
    libraries' info stays out: httpx logs request URLs, which can carry a key."""
    root = logging.getLogger()
    package = logging.getLogger("soundtrackid")
    handlers, level = list(root.handlers), package.level
    try:
        _configure_logging(tmp_path / "logs" / "server.log")
        logging.getLogger("soundtrackid.pipeline").info("classifying")
        logging.getLogger("httpx").info("GET /3/movie?api_key=secret")
        logging.getLogger("acrcloud").warning("odd answer")
    finally:
        for handler in [h for h in root.handlers if h not in handlers]:
            root.removeHandler(handler)
            handler.close()
        package.setLevel(level)

    text = (tmp_path / "logs" / "server.log").read_text(encoding="utf-8")
    assert "classifying" in text and "odd answer" in text
    assert "secret" not in text


# The server's watch, in a child of a stand-in for the app.
_SERVER = """
import sys, time
from soundtrackid.server import _exit_with
_exit_with(int(sys.argv[1]))
time.sleep(3)
print("alive", flush=True)
time.sleep(30)
"""
_APP = """
import os, subprocess, sys, time
server = subprocess.Popen(
    [sys.executable, "-c", sys.argv[1], str(os.getpid())], stdout=sys.stdout
)
print(os.getpid(), server.pid, flush=True)
time.sleep(60)
"""


def test_server_ends_with_the_app() -> None:
    """A crash or Force Quit leaves the app no chance to stop the server: the
    server stops itself once the app has ended, and not before."""
    app = subprocess.Popen(
        [sys.executable, "-c", _APP, _SERVER], stdout=subprocess.PIPE, text=True
    )
    assert app.stdout is not None
    try:
        app_pid, server_pid = map(int, app.stdout.readline().split())
        assert app.stdout.readline().strip() == "alive"
        os.kill(app_pid, signal.SIGTERM if sys.platform == "win32" else signal.SIGKILL)
        try:
            # The server writes to the same pipe: it ends once the server has.
            app.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            os.kill(server_pid, signal.SIGTERM)
            pytest.fail("the server outlived the app")
    finally:
        app.kill()
        app.wait()
