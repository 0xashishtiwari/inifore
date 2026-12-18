"""Secure clone-service tests (fake git runner + one real local git test)."""

import subprocess
from pathlib import Path

import pytest

from app.core.config import Settings
from app.services.repository_clone_service import (
    CloneFailedError,
    CloneTimeoutError,
    CommitShaMismatchError,
    GitCloneExecutor,
    ImportLimitsExceededError,
    InvalidWorkspaceIdError,
    validate_clone_url,
)

SHA = "a" * 40
FAKE_TOKEN = "ghs_fake_token_must_not_leak"


@pytest.fixture
def clone_settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        repository_imports_root=tmp_path / "imports",
        repository_clone_timeout_seconds=7,
        repository_import_max_size_bytes=1024 * 1024,
        repository_import_max_files=1000,
    )


class FakeRunner:
    """Simulates git subcommands; records every invocation."""

    def __init__(self, *, head_sha: str = SHA) -> None:
        self.calls: list[list[str]] = []
        self.kwargs: list[dict[str, object]] = []
        self.head_sha = head_sha
        self.shallow_fetch_rc = 0
        self.full_fetch_rc = 0
        self.checkout_rc = 0
        self._full_fetched = False
        self.timeout_on: str | None = None
        self.file_size = 5

    def __call__(
        self, args: list[str], *, cwd: Path | None, env: dict[str, str], timeout: int
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(args))
        self.kwargs.append({"cwd": cwd, "env": dict(env), "timeout": timeout})
        joined = " ".join(args)

        def done(rc: int, stdout: str = "") -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(args, rc, stdout=stdout, stderr="")

        if self.timeout_on and self.timeout_on in joined:
            raise subprocess.TimeoutExpired(args, timeout)

        if " init " in f" {joined} " or joined.split()[-2:-1] == ["init"]:
            pass
        if "init" in args:
            workspace = Path(args[-1])
            (workspace / ".git").mkdir(parents=True, exist_ok=True)
            (workspace / ".git" / "config").write_text("[core]\n", encoding="utf-8")
            return done(0)
        if "remote" in args:
            return done(0)
        if "fetch" in args and "--depth=1" in args:
            return done(self.shallow_fetch_rc)
        if "fetch" in args:
            if self.full_fetch_rc == 0:
                self._full_fetched = True
            return done(self.full_fetch_rc)
        if "checkout" in args:
            # Realism: without a successful shallow or full fetch the
            # commit object cannot be present to check out.
            object_available = self.shallow_fetch_rc == 0 or self._full_fetched
            effective_rc = self.checkout_rc if object_available else 1
            if effective_rc == 0 and cwd is not None:
                source = cwd / "app.py"
                source.parent.mkdir(parents=True, exist_ok=True)
                source.write_bytes(b"x" * self.file_size)
            return done(effective_rc)
        if "rev-parse" in args:
            return done(0, stdout=self.head_sha + "\n")
        return done(0)


def _executor(settings: Settings, runner: FakeRunner) -> GitCloneExecutor:
    return GitCloneExecutor(settings, runner=runner)


def test_clone_success_shallow_fetch_and_no_token_leakage(
    clone_settings: Settings, tmp_path: Path
) -> None:
    runner = FakeRunner()
    executor = _executor(clone_settings, runner)
    workspace_id = executor.new_workspace_id()

    result = executor.clone(
        clone_url="https://github.com/octo-org/demo.git",
        commit_sha=SHA,
        access_token=FAKE_TOKEN,
        workspace_id=workspace_id,
    )

    assert result.file_count == 1
    assert result.workspace_path == executor.workspace_path(workspace_id)
    # .git removed after verification; source remains.
    assert not (result.workspace_path / ".git").exists()
    assert (result.workspace_path / "app.py").exists()
    # Token never appears in any argv, and the credentials file is gone.
    for call in runner.calls:
        assert FAKE_TOKEN not in " ".join(call)
    assert not list((tmp_path / "imports").glob(".creds-*"))
    # Security flags present on every command.
    for call in runner.calls:
        joined = " ".join(call)
        assert "core.hooksPath=" in joined
        assert "protocol.ext.allow=never" in joined
    assert runner.kwargs[0]["timeout"] == 7
    assert runner.kwargs[0]["env"]["GIT_TERMINAL_PROMPT"] == "0"  # type: ignore[index]


def test_clone_falls_back_to_full_fetch(clone_settings: Settings) -> None:
    runner = FakeRunner()
    runner.shallow_fetch_rc = 128  # server refuses direct SHA fetch
    executor = _executor(clone_settings, runner)

    result = executor.clone(
        clone_url="https://github.com/octo-org/demo.git",
        commit_sha=SHA,
        access_token=None,
        workspace_id=executor.new_workspace_id(),
    )
    assert result.file_count == 1
    fetches = [call for call in runner.calls if "fetch" in call]
    assert any("--depth=1" in call for call in fetches)
    assert any("--depth=1" not in call for call in fetches)


def test_clone_checkout_failure_cleans_workspace(clone_settings: Settings) -> None:
    runner = FakeRunner()
    runner.checkout_rc = 1
    executor = _executor(clone_settings, runner)
    workspace_id = executor.new_workspace_id()

    with pytest.raises(CloneFailedError):
        executor.clone(
            clone_url="https://github.com/octo-org/demo.git",
            commit_sha=SHA,
            access_token=None,
            workspace_id=workspace_id,
        )
    assert not executor.workspace_path(workspace_id).exists()


def test_clone_sha_mismatch_cleans_workspace(clone_settings: Settings) -> None:
    runner = FakeRunner(head_sha="b" * 40)
    executor = _executor(clone_settings, runner)
    workspace_id = executor.new_workspace_id()

    with pytest.raises(CommitShaMismatchError):
        executor.clone(
            clone_url="https://github.com/octo-org/demo.git",
            commit_sha=SHA,
            access_token=None,
            workspace_id=workspace_id,
        )
    assert not executor.workspace_path(workspace_id).exists()


def test_clone_timeout_cleans_workspace(clone_settings: Settings) -> None:
    runner = FakeRunner()
    runner.timeout_on = "fetch"
    executor = _executor(clone_settings, runner)
    workspace_id = executor.new_workspace_id()

    with pytest.raises(CloneTimeoutError):
        executor.clone(
            clone_url="https://github.com/octo-org/demo.git",
            commit_sha=SHA,
            access_token=FAKE_TOKEN,
            workspace_id=workspace_id,
        )
    assert not executor.workspace_path(workspace_id).exists()
    # Credentials file must also be gone after a timeout.
    assert not list(executor.root.glob(".creds-*"))


def test_clone_rejects_invalid_sha_before_running_git(clone_settings: Settings) -> None:
    runner = FakeRunner()
    executor = _executor(clone_settings, runner)
    for bad in [
        "",
        "xyz",
        "a" * 39,
        "g" * 40,
        "../etc",
        "a" * 40 + " --upload-pack=touch x",
    ]:
        with pytest.raises(CloneFailedError):
            executor.clone(
                clone_url="https://github.com/octo-org/demo.git",
                commit_sha=bad,
                access_token=None,
                workspace_id=executor.new_workspace_id(),
            )
    assert runner.calls == []


@pytest.mark.parametrize(
    "url",
    [
        "https://x-access-token:secret@github.com/octo/demo.git",
        "http://github.com/octo/demo.git",
        "ext::sh -c touch /tmp/pwned",
        "-oProxyCommand=touch",
        "https://github.com/octo/demo.git\ninjected",
    ],
)
def test_clone_rejects_unsafe_urls(url: str) -> None:
    with pytest.raises(CloneFailedError):
        validate_clone_url(url)


def test_size_limit_exceeded_cleans_workspace(clone_settings: Settings) -> None:
    clone_settings.repository_import_max_size_bytes = 10
    runner = FakeRunner()
    runner.file_size = 100
    executor = _executor(clone_settings, runner)
    workspace_id = executor.new_workspace_id()

    with pytest.raises(ImportLimitsExceededError):
        executor.clone(
            clone_url="https://github.com/octo-org/demo.git",
            commit_sha=SHA,
            access_token=None,
            workspace_id=workspace_id,
        )
    assert not executor.workspace_path(workspace_id).exists()


def test_workspace_id_traversal_rejected(clone_settings: Settings) -> None:
    executor = GitCloneExecutor(clone_settings, runner=FakeRunner())
    for bad in ["../evil", "a/b", "..", "not-hex-at-all", ""]:
        with pytest.raises(InvalidWorkspaceIdError):
            executor.workspace_path(bad)
    # cleanup() with a bad id is a no-op (never escapes the root).
    executor.cleanup("../evil")


def test_cleanup_removes_existing_workspace(
    clone_settings: Settings, tmp_path: Path
) -> None:
    executor = GitCloneExecutor(clone_settings, runner=FakeRunner())
    workspace_id = executor.new_workspace_id()
    path = executor.workspace_path(workspace_id)
    path.mkdir(parents=True)
    (path / "file.txt").write_text("x", encoding="utf-8")

    executor.cleanup(workspace_id)
    assert not path.exists()
    executor.cleanup(workspace_id)  # idempotent


def _git(*args: str, cwd: Path) -> str:
    result = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True, timeout=60
    )
    return result.stdout.strip()


@pytest.mark.skipif(
    subprocess.run(["git", "--version"], check=False, capture_output=True).returncode
    != 0,
    reason="git executable not available",
)
def test_clone_real_local_repository(clone_settings: Settings, tmp_path: Path) -> None:
    """End-to-end: clone a local repo at its exact pinned SHA."""
    source = tmp_path / "source"
    source.mkdir()
    _git("init", "-b", "main", cwd=source)
    _git("config", "user.email", "test@example.com", cwd=source)
    _git("config", "user.name", "Test", cwd=source)
    (source / "hello.py").write_text("print('hello')\n", encoding="utf-8")
    _git("add", ".", cwd=source)
    _git("commit", "-m", "first", cwd=source)
    sha = _git("rev-parse", "HEAD", cwd=source)
    # A second commit proves checkout really pins the requested SHA.
    (source / "hello.py").write_text("print('changed')\n", encoding="utf-8")
    _git("commit", "-am", "second", cwd=source)

    executor = GitCloneExecutor(clone_settings)  # real subprocess runner
    result = executor.clone(
        clone_url=str(source),
        commit_sha=sha,
        access_token=None,
        workspace_id=executor.new_workspace_id(),
    )

    cloned = result.workspace_path / "hello.py"
    assert cloned.read_text(encoding="utf-8") == "print('hello')\n"
    assert not (result.workspace_path / ".git").exists()
    assert result.file_count == 1
    assert result.size_bytes == len("print('hello')\n")
