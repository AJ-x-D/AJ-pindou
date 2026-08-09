from __future__ import annotations

import os
from pathlib import Path


def _checkout_root() -> Path | None:
    configured = Path(os.environ["PINDOU_REPOSITORY_ROOT"]) if os.environ.get("PINDOU_REPOSITORY_ROOT") else None
    candidate = configured or Path(__file__).resolve().parents[3]
    return candidate if (candidate / "schemas").is_dir() else None


def _resource_root() -> Path:
    checkout = _checkout_root()
    if checkout is not None:
        return checkout
    return Path(__file__).resolve().parent / "resources"


def repository_root() -> Path:
    """Return the checkout root, or the installed package root outside a checkout."""

    return _checkout_root() or Path(__file__).resolve().parent


def schema_path(name: str) -> Path:
    return _resource_root() / "schemas" / name


def palette_dir() -> Path:
    return _resource_root() / "data" / "palettes"


def board_profile_dir() -> Path:
    return _resource_root() / "data" / "board-profiles"


def style_pack_dir() -> Path:
    return _resource_root() / "data" / "style-packs"
