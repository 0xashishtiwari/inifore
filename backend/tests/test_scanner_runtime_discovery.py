from dataclasses import replace
from pathlib import Path

import pytest

from app.scanner.runtime_discovery import (
    RuntimeObservationPolicy,
    observe_with_runtime_hook,
    runtime_observation_is_allowed,
)


def test_runtime_observation_requires_every_safety_gate() -> None:
    safe_policy = RuntimeObservationPolicy(
        enabled=True,
        user_permission_granted=True,
        isolated_sandbox=True,
        network_access_restricted=True,
        max_wall_seconds=30,
        max_cpu_seconds=10,
        max_memory_bytes=256_000_000,
    )
    assert runtime_observation_is_allowed(safe_policy)
    for field in (
        "enabled",
        "user_permission_granted",
        "isolated_sandbox",
        "network_access_restricted",
    ):
        assert not runtime_observation_is_allowed(
            replace(safe_policy, **{field: False})
        )
    for field in ("max_wall_seconds", "max_cpu_seconds", "max_memory_bytes"):
        assert not runtime_observation_is_allowed(
            replace(safe_policy, **{field: None})
        )
        assert not runtime_observation_is_allowed(
            replace(safe_policy, **{field: 0})
        )


def test_runtime_hook_is_not_called_without_all_safety_gates() -> None:
    class Hook:
        called = False

        def observe(self, workspace, findings, policy):
            self.called = True
            return []

    hook = Hook()
    with pytest.raises(PermissionError):
        observe_with_runtime_hook(
            hook, Path("."), [], RuntimeObservationPolicy(enabled=True)
        )
    assert not hook.called
