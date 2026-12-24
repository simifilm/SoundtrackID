"""Launches the SoundtrackID web server (`python -m soundtrackid`)."""

import logging
import os
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

log = logging.getLogger(__name__)

try:
    import truststore

    truststore.inject_into_ssl()
except ImportError:
    pass


def main() -> None:
    """Entry point: start the FastAPI/uvicorn server."""
    import argparse

    try:
        import uvicorn
    except ImportError:
        print("uvicorn is not installed. Run: pip install -e '.[web]'")
        raise SystemExit(1)

    parser = argparse.ArgumentParser(description="SoundtrackID web server")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument(
        "--parent-pid", type=int, help="stop when this process ends: the app's"
    )
    args = parser.parse_args()

    from soundtrackid.web.data import log_path

    _configure_logging(log_path())
    if args.parent_pid:
        _exit_with(args.parent_pid)
    uvicorn.run(
        "soundtrackid.web.app:app", host=args.host, port=args.port, reload=False
    )


def _configure_logging(path: Path) -> None:
    """Log to the console and to `path`: the desktop app has no console, so the
    file is all that is left of what went wrong.

    The package logs its progress too; other libraries only their warnings, as
    httpx logs every request's URL, and a TMDb key can be one of its parameters.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    for handler in (
        logging.StreamHandler(),
        RotatingFileHandler(path, maxBytes=2_000_000, backupCount=3, encoding="utf-8"),
    ):
        handler.setFormatter(formatter)
        root.addHandler(handler)
    logging.getLogger("soundtrackid").setLevel(logging.INFO)


def _exit_with(parent_pid: int) -> None:
    """End this process once `parent_pid` has ended, however it ended: the app
    stops the server as it quits, but a crash or Force Quit leaves it no chance
    to, and macOS has no means to end a child with its parent.

    Windows: wait on the parent's handle, as the id os.getppid() gives stays
    after the parent has ended, and can be another process's. Elsewhere an
    orphan gets another parent (launchd, init), so watch os.getppid(): the app
    starts the server itself, not through a shell.
    """

    def watch() -> None:
        if sys.platform == "win32":
            import _winapi

            try:
                handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, parent_pid)
            except OSError:
                pass  # ended already
            else:
                _winapi.WaitForSingleObject(handle, _winapi.INFINITE)
        else:
            while os.getppid() == parent_pid:
                time.sleep(1)
        log.warning("The app (process %d) has ended: stopping the server", parent_pid)
        os._exit(1)

    threading.Thread(target=watch, name="exit-with-app", daemon=True).start()


if __name__ == "__main__":
    main()
