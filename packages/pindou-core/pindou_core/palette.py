from __future__ import annotations

from pathlib import Path
from typing import Any

from pindou_core.canonical import canonical_sha256, read_json
from pindou_core.errors import ConstraintError, InputError
from pindou_core.resources import palette_dir
from pindou_core.validation import validate


def functional_palette_payload(palette: dict[str, Any]) -> dict[str, Any]:
    colors = []
    for color in sorted(palette["colors"], key=lambda item: item["code"]):
        colors.append({
            key: color.get(key)
            for key in (
                "code", "display_rgb", "lab", "lab_source", "measurement",
                "availability", "pack_size", "deprecated",
            )
        })
    return {
        "schema_version": palette["schema_version"],
        "brand": palette["brand"],
        "palette_id": palette["palette_id"],
        "version": palette["version"],
        "display_color_space": palette["display_color_space"],
        "lab_reference": palette["lab_reference"],
        "colors": colors,
    }


def palette_payload_sha256(palette: dict[str, Any]) -> str:
    return canonical_sha256(functional_palette_payload(palette))


def load_palette(path: str) -> tuple[dict[str, Any], str, Path]:
    candidate = Path(path)
    if not candidate.exists():
        raise InputError(f"色板不可读: {candidate}")
    palette = read_json(str(candidate))
    validate(palette, "palette.schema.json", subject="色板")
    codes = [color["code"] for color in palette["colors"]]
    if len(codes) != len(set(codes)):
        raise ConstraintError("色板 code 必须唯一")
    if any(color["lab_source"] == "measured" and color["measurement"] is None for color in palette["colors"]):
        raise ConstraintError("measured 色必须包含 measurement 元数据")
    return palette, palette_payload_sha256(palette), candidate


def find_palette(brand: str, palette_id: str, version: str, explicit: str | None = None) -> tuple[dict[str, Any], str, Path]:
    if explicit:
        palette, digest, path = load_palette(explicit)
    else:
        exact = palette_dir() / f"{brand}-{palette_id}-{version}.json"
        candidates = [exact, *sorted(palette_dir().glob("*.json"))]
        seen: set[Path] = set()
        matching: tuple[dict[str, Any], str, Path] | None = None
        for candidate in candidates:
            if candidate in seen or not candidate.exists():
                continue
            seen.add(candidate)
            try:
                loaded, loaded_digest, loaded_path = load_palette(str(candidate))
            except (InputError, ConstraintError):
                continue
            if (loaded["brand"], loaded["palette_id"], loaded["version"]) == (brand, palette_id, version):
                matching = (loaded, loaded_digest, loaded_path)
                break
        if matching is None:
            raise InputError(f"找不到色板: {brand}/{palette_id}/{version}")
        palette, digest, path = matching
    if (palette["brand"], palette["palette_id"], palette["version"]) != (brand, palette_id, version):
        raise ConstraintError("色板的 brand/palette_id/version 与项目 spec 不一致")
    return palette, digest, path


def color_by_code(palette: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {color["code"]: color for color in palette["colors"]}
