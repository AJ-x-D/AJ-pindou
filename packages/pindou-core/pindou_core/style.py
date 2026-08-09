from __future__ import annotations

from pathlib import Path
from typing import Any

from pindou_core.canonical import canonical_sha256, read_json
from pindou_core.errors import InputError
from pindou_core.resources import style_pack_dir
from pindou_core.validation import validate


def style_pack_payload_sha256(style_pack: dict[str, Any]) -> str:
    """Hash the complete versioned style pack payload."""

    return canonical_sha256(style_pack)


def load_style_pack(style_id: str, version: str = "1.0.0") -> tuple[dict[str, Any], str, Path]:
    path = style_pack_dir() / f"{style_id}-{version}.json"
    if not path.exists():
        raise InputError(f"style pack 不可读: {path}")
    style_pack = read_json(str(path))
    validate(style_pack, "style-pack.schema.json", subject="style pack")
    if style_pack["style_id"] != style_id or style_pack["version"] != version:
        raise InputError(f"style pack 文件名与内容不匹配: {path}")
    return style_pack, style_pack_payload_sha256(style_pack), path


def list_style_packs() -> list[dict[str, Any]]:
    styles: list[dict[str, Any]] = []
    directory = style_pack_dir()
    if not directory.exists():
        return styles
    for path in sorted(directory.glob("*.json")):
        style_pack = read_json(str(path))
        validate(style_pack, "style-pack.schema.json", subject=f"style pack {path.name}")
        styles.append(
            {
                "style_id": style_pack["style_id"],
                "version": style_pack["version"],
                "display_name": style_pack["display_name"],
                "subjects": style_pack["subjects"],
                "minimum_grid": style_pack["grid"]["minimum"],
                "recommended_grids": style_pack["grid"]["recommended"],
                "status": style_pack["provenance"]["status"],
                "payload_sha256": style_pack_payload_sha256(style_pack),
            }
        )
    return styles
