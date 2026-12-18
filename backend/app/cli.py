"""Backend command-line entry point.

``uv run backend`` (alias ``uv run inifore``) starts **both** the
FastAPI server (uvicorn) and the Celery worker in one terminal —
the way the app is normally developed.  Either process exiting (or
Ctrl+C) shuts the other down cleanly.

Usage::

    uv run backend                              # server + worker
    uv run backend dev --reload --port 8000     # same, with autoreload
    uv run backend server                       # API server only
    uv run backend worker                       # Celery worker only

On Windows the worker defaults to Celery's ``solo`` pool (prefork is
unsupported there); override with ``--pool``.
"""

from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000
_SHUTDOWN_GRACE_SECONDS = 10.0


def default_pool(platform: str | None = None) -> str | None:
    """Celery pool default for this platform (``None`` = Celery default)."""
    platform = sys.platform if platform is None else platform
    return "solo" if platform.startswith("win") else None


def build_server_command(
    *,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    reload: bool = False,
    log_level: str = "info",
    executable: str | None = None,
) -> list[str]:
    """Uvicorn command line for the FastAPI app."""
    command = [
        executable or sys.executable,
        "-m",
        "uvicorn",
        "app.main:app",
        "--host",
        host,
        "--port",
        str(port),
        "--log-level",
        log_level,
    ]
    if reload:
        command.append("--reload")
    return command


def build_worker_command(
    *,
    log_level: str = "info",
    pool: str | None = None,
    concurrency: int | None = None,
    executable: str | None = None,
    platform: str | None = None,
) -> list[str]:
    """Celery worker command line (``solo`` pool by default on Windows)."""
    command = [
        executable or sys.executable,
        "-m",
        "celery",
        "-A",
        "app.workers.celery_app",
        "worker",
        "--loglevel",
        log_level,
    ]
    resolved_pool = pool if pool is not None else default_pool(platform)
    if resolved_pool:
        command += ["--pool", resolved_pool]
    if concurrency is not None:
        command += ["--concurrency", str(concurrency)]
    return command


def project_root() -> Path:
    """Backend project root (the directory containing the ``app`` package)."""
    return Path(__file__).resolve().parent.parent


def _child_env() -> dict[str, str]:
    """Environment for children with the project root on ``PYTHONPATH``.

    The ``app`` package is importable from the project root, not from
    whatever directory the launcher happened to be started in — without
    this, ``uv run backend`` from the repo root fails in the worker
    with ``ModuleNotFoundError: No module named 'app'``.
    """
    env = dict(os.environ)
    root = str(project_root())
    existing = env.get("PYTHONPATH", "")
    parts = [part for part in existing.split(os.pathsep) if part]
    if root not in parts:
        env["PYTHONPATH"] = os.pathsep.join([root, *parts])
    return env


def _spawn_kwargs() -> dict[str, Any]:
    """Child-process kwargs: own process group/session, project-root cwd/env."""
    kwargs: dict[str, Any] = {
        "cwd": str(project_root()),
        "env": _child_env(),
    }
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    return kwargs


def _terminate(process: Any, grace: float = _SHUTDOWN_GRACE_SECONDS) -> None:
    """Terminate a child (whole group where supported), then kill if stuck."""
    if process.poll() is not None:
        return
    try:
        if os.name == "nt":
            process.terminate()
        else:
            os.killpg(os.getpgid(process.pid), signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            process.terminate()
        except Exception:  # noqa: BLE001, S110 - best-effort shutdown
            pass
    try:
        process.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        try:
            if os.name == "nt":
                process.kill()
            else:
                os.killpg(os.getpgid(process.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                process.kill()
            except Exception:  # noqa: BLE001, S110 - best-effort shutdown
                pass
        try:
            process.wait(timeout=5)
        except Exception:  # noqa: BLE001, S110 - best-effort shutdown
            pass


def run_dev(
    *,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    reload: bool = False,
    log_level: str = "info",
    pool: str | None = None,
    concurrency: int | None = None,
    popen: Callable[..., Any] = subprocess.Popen,
) -> int:
    """Run server + worker together; stopping one stops the other.

    Returns the exit code of whichever child finished first (130 when
    stopped by Ctrl+C/SIGTERM, 0 when stopped cleanly).
    """
    server_command = build_server_command(
        host=host, port=port, reload=reload, log_level=log_level
    )
    worker_command = build_worker_command(
        log_level=log_level, pool=pool, concurrency=concurrency
    )

    stop_event = threading.Event()

    def _handle_signal(signum: int, _frame: Any) -> None:
        print(f"\n[dev] received signal {signum}; shutting down…", flush=True)
        stop_event.set()

    previous_handlers: dict[int, Any] = {}
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            previous_handlers[sig] = signal.signal(sig, _handle_signal)
        except (ValueError, OSError):
            pass  # not the main thread / unsupported: poll loop still works

    processes: list[tuple[str, Any]] = []
    exit_code = 0
    try:
        print(f"[dev] starting server: {' '.join(server_command)}", flush=True)
        server = popen(server_command, **_spawn_kwargs())
        processes.append(("server", server))
        print(f"[dev] starting worker: {' '.join(worker_command)}", flush=True)
        worker = popen(worker_command, **_spawn_kwargs())
        processes.append(("worker", worker))

        while not stop_event.is_set():
            finished = False
            for name, process in processes:
                code = process.poll()
                if code is not None:
                    print(f"[dev] {name} exited with code {code}", flush=True)
                    exit_code = code if code >= 0 else 1
                    finished = True
                    break
            if finished:
                break
            time.sleep(0.25)
        else:
            exit_code = 130
    except KeyboardInterrupt:
        exit_code = 130
    finally:
        for _name, process in processes:
            _terminate(process)
        for sig, handler in previous_handlers.items():
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):
                pass

    return exit_code


def run_server(*, host: str, port: int, reload: bool, log_level: str) -> int:
    """Run only the API server (blocks until it exits)."""
    command = build_server_command(
        host=host, port=port, reload=reload, log_level=log_level
    )
    print(f"[dev] starting server: {' '.join(command)}", flush=True)
    return subprocess.call(command, cwd=str(project_root()), env=_child_env())


def run_worker(*, log_level: str, pool: str | None, concurrency: int | None) -> int:
    """Run only the Celery worker (blocks until it exits)."""
    command = build_worker_command(
        log_level=log_level, pool=pool, concurrency=concurrency
    )
    print(f"[dev] starting worker: {' '.join(command)}", flush=True)
    return subprocess.call(command, cwd=str(project_root()), env=_child_env())


def _add_server_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--host", default=DEFAULT_HOST, help="bind host")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="bind port")
    parser.add_argument(
        "--reload", action="store_true", help="auto-reload server on code changes"
    )


def _add_worker_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--pool",
        default=None,
        choices=["solo", "prefork", "threads", "processes"],
        help="Celery pool (default: solo on Windows, Celery default elsewhere)",
    )
    parser.add_argument(
        "--concurrency", type=int, default=None, help="Celery worker concurrency"
    )


def _add_log_level_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--log-level",
        default="info",
        help="log level (server --log-level / worker --loglevel)",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="backend",
        description=(
            "Inifore backend launcher. With no subcommand (or `dev`) it "
            "starts the FastAPI server and the Celery worker together; "
            "options may also be given without a subcommand, e.g. "
            "`backend --port 8000 --reload`."
        ),
    )
    # Top-level options serve the bare `backend [options]` invocation
    # (implicit dev command); subparsers define the same options for
    # use after the subcommand name.
    _add_server_args(parser)
    _add_worker_args(parser)
    _add_log_level_arg(parser)
    subparsers = parser.add_subparsers(dest="command")

    dev = subparsers.add_parser(
        "dev", help="run server + worker together (default command)"
    )
    server = subparsers.add_parser("server", help="run the API server only")
    worker = subparsers.add_parser("worker", help="run the Celery worker only")

    for sub in (dev, server):
        _add_server_args(sub)
    for sub in (dev, server, worker):
        _add_log_level_arg(sub)
    for sub in (dev, worker):
        _add_worker_args(sub)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the ``backend`` / ``inifore`` console scripts."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    command = args.command or "dev"

    if command == "server":
        return run_server(
            host=args.host,
            port=args.port,
            reload=args.reload,
            log_level=args.log_level,
        )
    if command == "worker":
        return run_worker(
            log_level=args.log_level, pool=args.pool, concurrency=args.concurrency
        )
    return run_dev(
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level=args.log_level,
        pool=args.pool,
        concurrency=args.concurrency,
    )


if __name__ == "__main__":
    raise SystemExit(main())
