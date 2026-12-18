"""Optional runtime-observation contract; no source executor is provided."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from app.scanner.models import NormalizedFinding


@dataclass(frozen=True)
class RuntimeObservationPolicy:
    enabled: bool = False
    user_permission_granted: bool = False
    isolated_sandbox: bool = False
    network_access_restricted: bool = False
    max_wall_seconds: int | None = None
    max_cpu_seconds: int | None = None
    max_memory_bytes: int | None = None


@dataclass(frozen=True)
class RuntimeObservation:
    """Sanitized observation returned by a future sandbox provider."""

    source_file: str
    line_number: int | None = None
    http_method: str | None = None
    endpoint: str | None = None
    evidence: str | None = None


class RuntimeObservationHook(Protocol):
    """Future, user-supplied sandbox observer; static scans do not require it."""

    def observe(
        self,
        workspace: Path,
        findings: Sequence[NormalizedFinding],
        policy: RuntimeObservationPolicy,
    ) -> Sequence[RuntimeObservation]: ...


def runtime_observation_is_allowed(policy: RuntimeObservationPolicy) -> bool:
    """Require explicit opt-in, isolation, network restrictions and finite limits."""
    limits = (
        policy.max_wall_seconds,
        policy.max_cpu_seconds,
        policy.max_memory_bytes,
    )
    return (
        policy.enabled
        and policy.user_permission_granted
        and policy.isolated_sandbox
        and policy.network_access_restricted
        and all(value is not None and value > 0 for value in limits)
    )


def observe_with_runtime_hook(
    hook: RuntimeObservationHook,
    workspace: Path,
    findings: Sequence[NormalizedFinding],
    policy: RuntimeObservationPolicy,
) -> Sequence[RuntimeObservation]:
    """Invoke an explicitly supplied hook only after every safety gate passes."""
    if not runtime_observation_is_allowed(policy):
        raise PermissionError("Runtime observation safety gates are not satisfied")
    return hook.observe(workspace, findings, policy)
