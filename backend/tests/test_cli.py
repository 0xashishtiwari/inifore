"""Launcher CLI tests: command construction + paired-process lifecycle."""

import sys

import pytest

from app.cli import (
    build_server_command,
    build_worker_command,
    default_pool,
    main,
    project_root,
    run_dev,
)


class FakeProcess:
    """Stands in for subprocess.Popen in run_dev tests."""

    def __init__(self, exit_code: int | None = None) -> None:
        self._exit_code = exit_code
        self.terminated = False
        self.pid = 424242

    def poll(self) -> int | None:
        return self._exit_code

    def terminate(self) -> None:
        self.terminated = True
        if self._exit_code is None:
            self._exit_code = 0

    def kill(self) -> None:
        self.terminated = True
        self._exit_code = -9

    def wait(self, timeout: float | None = None) -> int:
        return self._exit_code or 0


def test_default_pool_by_platform() -> None:
    assert default_pool("win32") == "solo"
    assert default_pool("linux") is None
    assert default_pool("darwin") is None


def test_build_server_command() -> None:
    command = build_server_command(host="0.0.0.0", port=9000)
    assert command[1:] == [
        "-m",
        "uvicorn",
        "app.main:app",
        "--host",
        "0.0.0.0",
        "--port",
        "9000",
        "--log-level",
        "info",
    ]
    reloaded = build_server_command(reload=True)
    assert reloaded[-1] == "--reload"


def test_build_worker_command_windows_defaults_to_solo() -> None:
    command = build_worker_command(platform="win32")
    assert command[1:] == [
        "-m",
        "celery",
        "-A",
        "app.workers.celery_app",
        "worker",
        "--loglevel",
        "info",
        "--pool",
        "solo",
    ]


def test_build_worker_command_posix_omits_pool_and_honours_overrides() -> None:
    command = build_worker_command(platform="linux", concurrency=4)
    assert "--pool" not in command
    assert command[-2:] == ["--concurrency", "4"]

    explicit = build_worker_command(platform="win32", pool="threads")
    assert explicit[explicit.index("--pool") + 1] == "threads"


def test_run_dev_starts_both_and_stops_sibling_on_exit() -> None:
    spawned: list[tuple[list[str], FakeProcess, dict]] = []
    processes = [FakeProcess(exit_code=3), FakeProcess(exit_code=None)]

    def fake_popen(command, **kwargs):
        proc = processes[len(spawned)]
        spawned.append((command, proc, kwargs))
        return proc

    code = run_dev(popen=fake_popen)

    assert code == 3
    assert len(spawned) == 2
    assert "uvicorn" in spawned[0][0]
    assert "celery" in spawned[1][0]
    # The still-running worker is terminated when the server exits.
    assert spawned[1][1].terminated is True
    # Children run from the project root with it on PYTHONPATH, so the
    # launcher works from any working directory (no "No module named
    # 'app'" in the worker).
    for _command, _proc, kwargs in spawned:
        assert kwargs["cwd"] == str(project_root())
        assert kwargs["env"]["PYTHONPATH"].split(
            ";" if sys.platform.startswith("win") else ":"
        )[0] == str(project_root())


def test_project_root_contains_app_package() -> None:
    root = project_root()
    assert (root / "app" / "cli.py").is_file()
    assert (root / "pyproject.toml").is_file()


def test_run_dev_zero_when_server_exits_cleanly() -> None:
    # First child (server) exits 0; worker must be cleaned up, code 0.
    spawned: list[FakeProcess] = []

    def fake_popen(command, **kwargs):
        proc = FakeProcess(exit_code=0) if not spawned else FakeProcess()
        spawned.append(proc)
        return proc

    assert run_dev(popen=fake_popen) == 0
    assert spawned[1].terminated is True


def test_main_help_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["--help"])
    assert excinfo.value.code == 0
    assert "server + worker" in capsys.readouterr().out


def test_main_dispatches_worker_only(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: dict[str, object] = {}

    def fake_run_worker(*, log_level, pool, concurrency):
        calls.update(log_level=log_level, pool=pool, concurrency=concurrency)
        return 0

    monkeypatch.setattr("app.cli.run_worker", fake_run_worker)
    assert main(["worker", "--pool", "solo"]) == 0
    assert calls == {"log_level": "info", "pool": "solo", "concurrency": None}


def test_main_dispatches_dev_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: dict[str, object] = {}

    def fake_run_dev(**kwargs):
        calls.update(kwargs)
        return 0

    monkeypatch.setattr("app.cli.run_dev", fake_run_dev)
    assert main([]) == 0
    assert calls["port"] == 8000
    assert calls["host"] == "127.0.0.1"
    assert calls["reload"] is False


def test_main_bare_options_mean_dev(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: dict[str, object] = {}

    def fake_run_dev(**kwargs):
        calls.update(kwargs)
        return 0

    monkeypatch.setattr("app.cli.run_dev", fake_run_dev)
    assert main(["--port", "9000", "--reload"]) == 0
    assert calls["port"] == 9000
    assert calls["reload"] is True


def test_executable_is_current_interpreter() -> None:
    assert build_server_command()[0] == sys.executable
    assert build_worker_command()[0] == sys.executable
