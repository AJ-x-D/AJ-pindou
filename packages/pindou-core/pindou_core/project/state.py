from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from pindou_core.errors import ConstraintError

PROJECT_STATES = {
    "draft",
    "spec_locked",
    "candidates_ready",
    "candidate_selected",
    "features_confirmed",
    "grid_fitted",
    "palette_locked",
    "reviewed",
    "approved",
    "exported",
}


def transition_project(
    project: dict[str, Any],
    to_state: str,
    *,
    allowed_from: Iterable[str],
    reason: str,
) -> dict[str, str]:
    """Apply one checked state transition and return its audit fields."""

    from_state = project.get("state")
    allowed = set(allowed_from)
    if from_state not in allowed:
        expected = ", ".join(sorted(allowed))
        raise ConstraintError(f"状态转换不允许: {from_state} -> {to_state}；允许来源: {expected}")
    if to_state not in PROJECT_STATES:
        raise ConstraintError(f"未知项目状态: {to_state}")
    project["state"] = to_state
    return {
        "from_state": str(from_state),
        "to_state": to_state,
        "state_transition_reason": reason,
    }
