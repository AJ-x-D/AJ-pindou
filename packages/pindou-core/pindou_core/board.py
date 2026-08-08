from __future__ import annotations

from pathlib import Path
from typing import Any

from pindou_core.canonical import canonical_sha256, read_json
from pindou_core.errors import ConstraintError, InputError
from pindou_core.resources import board_profile_dir
from pindou_core.validation import validate


def load_board_profile(profile_id: str, version: str, path: str | None = None) -> tuple[dict[str, Any], str, Path]:
    if path:
        candidate = Path(path)
    else:
        candidate = board_profile_dir() / f"{profile_id}-{version}.json"
    if not candidate.exists():
        raise InputError(f"豆板 profile 不可读: {candidate}")
    profile = read_json(str(candidate))
    validate(profile, "board-profile.schema.json", subject="豆板 profile")
    if profile["profile_id"] != profile_id or profile["version"] != version:
        raise ConstraintError("豆板 profile 的 id/version 与 spec 不一致")
    functional = {key: value for key, value in profile.items() if key not in {"source"}}
    return profile, canonical_sha256(functional), candidate


def check_dimensions(spec: dict[str, Any], profile: dict[str, Any]) -> None:
    board = spec["board"]
    expected_w = profile["peg_columns"] * board["tiles_x"]
    expected_h = profile["peg_rows"] * board["tiles_y"]
    if board["grid_w"] != expected_w or board["grid_h"] != expected_h:
        raise ConstraintError(
            f"目标尺寸与豆板 profile 不一致: 期望 {expected_w}x{expected_h}, "
            f"实际 {board['grid_w']}x{board['grid_h']}"
        )


def seam_boundaries(profile: dict[str, Any], tiles_x: int, tiles_y: int) -> dict[str, list[int]]:
    return {
        "x": [profile["peg_columns"] * tile for tile in range(1, tiles_x)],
        "y": [profile["peg_rows"] * tile for tile in range(1, tiles_y)],
    }
