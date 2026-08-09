from __future__ import annotations

from collections import deque
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps
from PIL import __version__ as pillow_version

from pindou_core import __version__
from pindou_core.canonical import file_sha256, write_json_atomic
from pindou_core.quantize.color import ciede2000, srgb_to_lab
from pindou_core.validation import validate


def _parse_hex(value: str) -> tuple[int, int, int]:
    return tuple(int(value[index : index + 2], 16) for index in (1, 3, 5))


def _component_metrics(labels: list[int], width: int, height: int) -> tuple[int, int]:
    seen: set[int] = set()
    isolated = 0
    small = 0
    for start, label in enumerate(labels):
        if start in seen:
            continue
        queue = deque([start])
        seen.add(start)
        size = 0
        while queue:
            current = queue.popleft()
            size += 1
            y, x = divmod(current, width)
            for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                neighbor = ny * width + nx
                if 0 <= ny < height and 0 <= nx < width and neighbor not in seen and labels[neighbor] == label:
                    seen.add(neighbor)
                    queue.append(neighbor)
        if size == 1:
            isolated += 1
        if size <= 3:
            small += 1
    return isolated, small


def _nearest_palette_indices(rgb: np.ndarray, palette_lab: np.ndarray) -> np.ndarray:
    """Map a small preview to palette indices without a large all-pixels matrix."""

    pixel_lab = srgb_to_lab(rgb.reshape(-1, 3))
    result = np.empty(pixel_lab.shape[0], dtype=np.int32)
    for start in range(0, pixel_lab.shape[0], 4096):
        chunk = pixel_lab[start : start + 4096]
        distances = ciede2000(chunk[:, None, :], palette_lab[None, :, :])
        result[start : start + len(chunk)] = np.argmin(distances, axis=1)
    return result


def _build_palette_proxy(
    rgb: np.ndarray,
    *,
    palette: dict[str, Any],
    excluded_codes: set[str],
    max_colors: int | None,
) -> tuple[np.ndarray, int, list[str]]:
    colors = [
        color
        for color in palette["colors"]
        if color["code"] not in excluded_codes and not color.get("deprecated", False)
    ]
    if not colors:
        raise ValueError("palette preview 没有可用颜色")
    palette_lab = np.asarray([color["lab"] for color in colors], dtype=np.float64)
    indices = _nearest_palette_indices(rgb, palette_lab)
    used = np.unique(indices)
    if max_colors is not None and len(used) > max_colors:
        counts = np.bincount(indices, minlength=len(colors))
        selected = sorted(used.tolist(), key=lambda index: (-int(counts[index]), colors[index]["code"]))[:max_colors]
        selected_lab = palette_lab[selected]
        reduced = _nearest_palette_indices(rgb, selected_lab)
        indices = np.asarray(selected, dtype=np.int32)[reduced]
        used = np.unique(indices)
    palette_rgb = np.asarray([color["display_rgb"] for color in colors], dtype=np.uint8)
    mapped = palette_rgb[indices].reshape(rgb.shape)
    return mapped, len(used), [colors[index]["code"] for index in used]


def build_grid_proxy_and_qc(
    image_path: Path,
    *,
    candidate_id: str,
    candidate_sha256: str,
    proxy_path: Path,
    palette_proxy_path: Path,
    quality_path: Path,
    grid_w: int,
    grid_h: int,
    color_budget: int,
    background_hex: str,
    palette: dict[str, Any],
    palette_payload_sha256: str,
    excluded_codes: set[str],
    max_colors: int | None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Build deterministic style-budget and project-palette previews plus candidate QC."""

    with Image.open(image_path) as opened:
        source = ImageOps.exif_transpose(opened).convert("RGBA")
    contained = ImageOps.contain(source, (grid_w, grid_h), method=Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (grid_w, grid_h), (*_parse_hex(background_hex), 255))
    left = (grid_w - contained.width) // 2
    top = (grid_h - contained.height) // 2
    canvas.alpha_composite(contained, (left, top))
    canvas_rgb = canvas.convert("RGB")
    indexed = canvas_rgb.quantize(colors=color_budget, method=Image.Quantize.MEDIANCUT)
    if hasattr(indexed, "get_flattened_data"):
        values = indexed.get_flattened_data()
    else:  # Pillow < 14
        values = indexed.getdata()
    labels = [int(value) for value in values]
    isolated_cells, small_components = _component_metrics(labels, grid_w, grid_h)

    scale = max(4, min(20, 696 // max(grid_w, grid_h)))
    preview = indexed.convert("RGB").resize((grid_w * scale, grid_h * scale), Image.Resampling.NEAREST)
    proxy_path.parent.mkdir(parents=True, exist_ok=True)
    preview.save(proxy_path, format="PNG", optimize=False)

    palette_rgb, palette_color_count, palette_codes = _build_palette_proxy(
        np.asarray(canvas_rgb, dtype=np.uint8),
        palette=palette,
        excluded_codes=excluded_codes,
        max_colors=max_colors,
    )
    palette_preview = Image.fromarray(palette_rgb, mode="RGB").resize(
        (grid_w * scale, grid_h * scale),
        Image.Resampling.NEAREST,
    )
    palette_preview.save(palette_proxy_path, format="PNG", optimize=False)

    warnings = [
        "特征存活率仍需用户在最终网格上确认；feature map 只负责把已确认特征转成保护区",
        "palette preview 是候选阶段近似预演；未应用 required assignments、库存与人工保护区",
    ]
    if isolated_cells:
        warnings.append(f"目标网格代理中检测到 {isolated_cells} 个孤立色格")
    if small_components:
        warnings.append(f"目标网格代理中检测到 {small_components} 个 1–3 格小色块")
    report = {
        "schema_version": "1.0.0",
        "candidate_id": candidate_id,
        "candidate_sha256": candidate_sha256,
        "generator": {"core_version": __version__, "pillow_version": pillow_version},
        "grid_proxy": {
            "grid_w": grid_w,
            "grid_h": grid_h,
            "color_budget": color_budget,
            "method": "lanczos-downsample-mediancut-nearest-preview-v1",
        },
        "palette_proxy": {
            "palette_ref": {
                "brand": palette["brand"],
                "palette_id": palette["palette_id"],
                "version": palette["version"],
                "payload_sha256": palette_payload_sha256,
            },
            "method": "ciede2000-nearest-frequency-cap-v1",
            "approximate": True,
            "used_color_count": palette_color_count,
            "used_codes": palette_codes,
        },
        "metrics": {
            "feature_survival": {"status": "needs-user-confirmation", "preserved": None, "total": None, "rate": None},
            "isolated_cells": isolated_cells,
            "small_components": small_components,
            "color_count": palette_color_count,
        },
        "warnings": warnings,
    }
    validate(report, "candidate-quality-report.schema.json", subject="candidate quality report")
    write_json_atomic(str(quality_path), report, overwrite=False)
    proxy = {
        "path": proxy_path.as_posix(),
        "sha256": file_sha256(str(proxy_path)),
        "grid_w": grid_w,
        "grid_h": grid_h,
    }
    palette_proxy = {
        "path": palette_proxy_path.as_posix(),
        "sha256": file_sha256(str(palette_proxy_path)),
        "palette_ref": report["palette_proxy"]["palette_ref"],
        "method": report["palette_proxy"]["method"],
        "approximate": True,
    }
    quality = {"path": quality_path.as_posix(), "sha256": file_sha256(str(quality_path))}
    return proxy, palette_proxy, quality
