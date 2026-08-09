from __future__ import annotations

import hashlib
import io
import os
from collections import Counter, deque
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageCms, ImageOps

from pindou_core.canonical import (
    file_sha256,
    read_json,
    write_json_atomic,
)
from pindou_core.errors import ConstraintError, InputError
from pindou_core.project.operations import (
    append_event,
    copy_input_into_project,
    load_active_spec,
    load_project,
    update_project,
)
from pindou_core.project.state import transition_project
from pindou_core.quantize.color import ciede2000, srgb_to_lab
from pindou_core.validation import validate

COORDINATE_SYSTEM = {
    "origin": "top-left",
    "x_axis": "right",
    "y_axis": "down",
    "index_base": 0,
    "storage": "row-major",
    "cell_access": "cells[y][x]",
}


def source_grid_payload_sha256(arrays: dict[str, np.ndarray]) -> str:
    digest = hashlib.sha256()
    for name in sorted(arrays):
        array = np.ascontiguousarray(arrays[name])
        digest.update(name.encode("utf-8"))
        digest.update(repr(tuple(array.shape)).encode("ascii"))
        digest.update(str(array.dtype).encode("ascii"))
        digest.update(array.tobytes(order="C"))
    return digest.hexdigest()


def _parse_hex(value: str) -> np.ndarray:
    if not isinstance(value, str) or len(value) != 7 or not value.startswith("#"):
        raise ConstraintError(f"无效 sRGB hex: {value}")
    try:
        return np.array([int(value[1:3], 16), int(value[3:5], 16), int(value[5:7], 16)], dtype=np.uint8)
    except ValueError as exc:
        raise ConstraintError(f"无效 sRGB hex: {value}") from exc


def _dominant_border_color(rgb: np.ndarray) -> tuple[np.ndarray, float, float]:
    height, width, _ = rgb.shape
    band = max(1, min(height, width) // 20)
    samples = np.concatenate([
        rgb[:band].reshape(-1, 3), rgb[-band:].reshape(-1, 3),
        rgb[:, :band].reshape(-1, 3), rgb[:, -band:].reshape(-1, 3),
    ], axis=0)
    bins = (samples.astype(np.int16) // 8)
    keys = [tuple(item) for item in bins]
    counts = Counter(keys)
    key, count = min(counts.items(), key=lambda item: (-item[1], item[0]))
    selected = samples[np.all(bins == np.array(key), axis=1)]
    candidate = np.rint(selected.mean(axis=0)).clip(0, 255).astype(np.uint8)
    confidence = count / max(len(samples), 1)
    edge_means = np.array([
        rgb[0].mean(axis=0), rgb[-1].mean(axis=0), rgb[:, 0].mean(axis=0), rgb[:, -1].mean(axis=0)
    ])
    spread = float(np.max(np.linalg.norm(edge_means - edge_means.mean(axis=0), axis=1)))
    return candidate, confidence, spread


def _background_mask(rgb: np.ndarray, alpha: np.ndarray | None, background: dict[str, Any], *, accept_warning: bool) -> tuple[np.ndarray, list[str]]:
    height, width, _ = rgb.shape
    warnings: list[str] = []
    active_alpha = np.ones((height, width), dtype=bool) if alpha is None else alpha > 0
    if background["mode"] == "keep":
        return active_alpha, warnings
    if background.get("source_color_srgb"):
        candidate = _parse_hex(background["source_color_srgb"])
        confidence = 1.0
        spread = 0.0
    elif background.get("auto_border"):
        candidate, confidence, spread = _dominant_border_color(rgb)
        if confidence < 0.5 or spread > 80:
            message = f"auto_border 边界置信不足: confidence={confidence:.3f}, spread={spread:.2f}"
            if not accept_warning:
                raise ConstraintError(message + "；请确认背景或显式传入 --accept-background-warning")
            warnings.append(message)
    else:
        raise ConstraintError("background.mode 为 empty/solid 时必须提供 source_color_srgb 或 auto_border")
    candidate_lab = srgb_to_lab(candidate.reshape(1, 3))[0]
    pixel_lab = srgb_to_lab(rgb)
    distance = ciede2000(pixel_lab, candidate_lab)
    near = (distance <= float(background["delta_e_tolerance"])) & active_alpha
    background_pixels = np.zeros((height, width), dtype=bool)
    queue: deque[tuple[int, int]] = deque()
    for x in range(width):
        if near[0, x]: queue.append((0, x))
        if height > 1 and near[height - 1, x]: queue.append((height - 1, x))
    for y in range(height):
        if near[y, 0]: queue.append((y, 0))
        if width > 1 and near[y, width - 1]: queue.append((y, width - 1))
    while queue:
        y, x = queue.popleft()
        if background_pixels[y, x]:
            continue
        background_pixels[y, x] = True
        for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
            if 0 <= ny < height and 0 <= nx < width and near[ny, nx] and not background_pixels[ny, nx]:
                queue.append((ny, nx))
    return active_alpha & ~background_pixels, warnings


def _source_regions(source_height: int, source_width: int, target_height: int, target_width: int):
    y_edges = np.rint(np.linspace(0, source_height, target_height + 1)).astype(int)
    x_edges = np.rint(np.linspace(0, source_width, target_width + 1)).astype(int)
    for y in range(target_height):
        y0, y1 = y_edges[y], y_edges[y + 1]
        y1 = max(y1, y0 + 1) if y0 < source_height else source_height
        for x in range(target_width):
            x0, x1 = x_edges[x], x_edges[x + 1]
            x1 = max(x1, x0 + 1) if x0 < source_width else source_width
            yield y, x, max(0, y0), min(source_height, y1), max(0, x0), min(source_width, x1)


def _center_weights(y0: int, y1: int, x0: int, x1: int) -> np.ndarray:
    yy, xx = np.mgrid[y0:y1, x0:x1]
    center_y = (y0 + y1 - 1) / 2
    center_x = (x0 + x1 - 1) / 2
    distance = np.hypot(yy - center_y, xx - center_x)
    return (1.0 / (1.0 + distance)).astype(np.float64)


def _fit_arrays(rgb: np.ndarray, alpha: np.ndarray | None, target_w: int, target_h: int, mode: str, active_pixels: np.ndarray) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    height, width, _ = rgb.shape
    lab = srgb_to_lab(rgb)
    output_rgb = np.zeros((target_h, target_w, 3), dtype=np.uint8)
    output_lab = np.zeros((target_h, target_w, 3), dtype=np.float32)
    active = np.zeros((target_h, target_w), dtype=bool)
    coverage = np.zeros((target_h, target_w), dtype=np.float32)
    for y, x, y0, y1, x0, x1 in _source_regions(height, width, target_h, target_w):
        if y1 <= y0 or x1 <= x0:
            continue
        region_active = active_pixels[y0:y1, x0:x1]
        weights = _center_weights(y0, y1, x0, x1)
        valid = region_active
        coverage[y, x] = float(valid.mean())
        if not np.any(valid):
            continue
        region_rgb = rgb[y0:y1, x0:x1]
        region_lab = lab[y0:y1, x0:x1]
        flat_rgb = region_rgb[valid]
        flat_lab = region_lab[valid]
        flat_weights = weights[valid]
        if mode == "continuous-dominant":
            bins = (flat_rgb.astype(np.int16) // 8)
            ids = bins[:, 0] * 1024 + bins[:, 1] * 32 + bins[:, 2]
            totals = {int(key): float(flat_weights[ids == key].sum()) for key in np.unique(ids)}
            winning_id = min(totals, key=lambda key: (-totals[key], key))
            candidates = np.flatnonzero(ids == winning_id)
            center_lab = np.average(flat_lab[candidates], axis=0, weights=flat_weights[candidates])
            distances = ciede2000(flat_lab[candidates], center_lab)
            chosen = candidates[int(np.argmin(distances))]
        elif mode == "discrete-majority":
            labels = [tuple(int(value) for value in item) for item in flat_rgb]
            totals = {label: float(flat_weights[np.array([item == label for item in labels])].sum()) for label in set(labels)}
            winning_weight = max(totals.values())
            winning = sorted(label for label, total in totals.items() if np.isclose(total, winning_weight))
            label = winning[0]
            candidate_indices = [index for index, item in enumerate(labels) if item == label]
            chosen = min(candidate_indices, key=lambda index: (abs(index - len(labels) / 2), index))
        else:
            raise ConstraintError(f"未知采样模式: {mode}")
        output_rgb[y, x] = flat_rgb[chosen]
        output_lab[y, x] = srgb_to_lab(output_rgb[y, x].reshape(1, 3))[0].astype(np.float32)
        active[y, x] = True
    arrays = {"rgb_u8": output_rgb, "lab_f32": output_lab, "active_mask": active, "coverage_f32": coverage}
    return arrays, {"source_dimensions": {"width": width, "height": height}, "center_weight": "1/(1+euclidean_pixel_distance)"}


def _write_npz_atomic(path: Path, arrays: dict[str, np.ndarray]) -> None:
    temp = path.with_name(f".{path.name}.tmp")
    with temp.open("wb") as handle:
        np.savez_compressed(handle, **arrays)
    os.replace(temp, path)


def fit_grid(project_path: str, input_path: str, mode: str, *, accept_background_warning: bool = False) -> dict[str, Any]:
    root, project = load_project(project_path)
    spec = load_active_spec(root, project)
    if project["state"] == "candidates_ready":
        raise ConstraintError("候选尚未选择；请先执行 candidate select")
    from pindou_core.candidates.service import selected_candidate

    selected = selected_candidate(root, project)
    input_digest_before_copy = file_sha256(input_path)
    if selected is not None and input_digest_before_copy != selected["sha256"]:
        raise ConstraintError("grid fit 输入与用户选择的 candidate hash 不一致")
    if selected is None and spec["design"]["mode"] == "stylized":
        raise ConstraintError("stylized 模式必须先登记并选择候选")
    source_relative, input_digest = copy_input_into_project(root, input_path)
    image_path = root / source_relative
    try:
        image = ImageOps.exif_transpose(Image.open(image_path))
        has_alpha = "A" in image.getbands()
        alpha_band = image.getchannel("A") if has_alpha else None
        rgb_image = image.convert("RGB")
        icc_profile = image.info.get("icc_profile")
        color_management = "assumed-srgb"
        if icc_profile:
            try:
                rgb_image = ImageCms.profileToProfile(
                    rgb_image,
                    ImageCms.ImageCmsProfile(io.BytesIO(icc_profile)),
                    ImageCms.createProfile("sRGB"),
                    outputMode="RGB",
                )
                color_management = "icc-converted-to-srgb"
            except Exception as exc:
                raise InputError("输入图片 ICC profile 无法转换为 sRGB") from exc
        if alpha_band is not None:
            rgba_image = Image.merge("RGBA", (*rgb_image.split(), alpha_band))
        else:
            rgba_image = rgb_image.convert("RGBA")
        rgba = np.asarray(rgba_image, dtype=np.uint8)
    except Exception as exc:
        raise InputError(f"无法读取图片: {image_path}") from exc
    rgb = rgba[..., :3]
    alpha = rgba[..., 3] if has_alpha else None
    active_pixels, background_warnings = _background_mask(rgb, alpha, spec["design"]["background"], accept_warning=accept_background_warning)
    if not np.any(active_pixels):
        raise InputError("背景处理后没有可参与拼豆的像素；拒绝生成虚假 BOM")
    board = spec["board"]
    sampling_mode = "discrete-majority" if mode == "known-grid" else spec["input"].get("sampling_mode", "continuous-dominant")
    arrays, parameters = _fit_arrays(rgb, alpha, board["grid_w"], board["grid_h"], sampling_mode, active_pixels)
    parameters["color_management"] = color_management
    if not np.any(arrays["active_mask"]):
        raise InputError("采样后没有可参与拼豆的格子")
    payload_hash = source_grid_payload_sha256(arrays)
    spec_revision = project["active_spec_revision_id"]
    spec_hash = next(item["spec_payload_sha256"] for item in project["spec_revisions"] if item["spec_revision_id"] == spec_revision)
    meta = {
        "schema_version": "1.0.0",
        "dimensions": {"width": board["grid_w"], "height": board["grid_h"]},
        "coordinate_system": COORDINATE_SYSTEM,
        "sampling_mode": sampling_mode,
        "sampling_parameters": {**parameters, "mode_command": mode, "background_warnings": background_warnings},
        "input_sha256": input_digest,
        "spec_revision_id": spec_revision,
        "spec_payload_sha256": spec_hash,
        "source_grid_payload_sha256": payload_hash,
    }
    validate(meta, "source-grid-meta.schema.json", subject="source-grid meta")
    existing = sorted((root / "intermediates").glob("source-grid-*.npz"))
    number = len(existing) + 1
    npz_path = root / f"intermediates/source-grid-{number:04d}.npz"
    meta_path = root / f"intermediates/source-grid-{number:04d}.meta.json"
    _write_npz_atomic(npz_path, arrays)
    write_json_atomic(str(meta_path), meta, overwrite=False)
    project["input"] = {"type": spec["input"]["type"], "path": source_relative, "sha256": input_digest}
    project["artifacts"]["source"] = source_relative
    project["artifacts"]["active_source_grid"] = npz_path.relative_to(root).as_posix()
    project["artifacts"]["active_source_grid_meta"] = meta_path.relative_to(root).as_posix()
    from pindou_core.candidates.features import materialize_confirmed_feature_regions

    protected_regions = materialize_confirmed_feature_regions(
        root,
        project,
        source_grid_payload_sha256=payload_hash,
        width=int(board["grid_w"]),
        height=int(board["grid_h"]),
    )
    project["active_approval"] = None
    transition = transition_project(
        project,
        "grid_fitted",
        allowed_from={"spec_locked", "candidate_selected", "features_confirmed", "grid_fitted", "palette_locked", "reviewed", "approved", "exported"},
        reason="selected_candidate_grid_fit" if selected is not None else "deterministic_path_candidate_stage_skipped",
    )
    update_project(root, project)
    append_event(root, {"event": "grid_fitted", "mode": mode, "source_grid": meta_path.relative_to(root).as_posix(), "source_grid_payload_sha256": payload_hash, "candidate_stage": "selected" if selected is not None else "skipped", "candidate_id": selected["candidate_id"] if selected is not None else None, **transition})
    artifacts = {"source_grid": npz_path.relative_to(root).as_posix(), "meta": meta_path.relative_to(root).as_posix()}
    if protected_regions is not None:
        artifacts["feature_protected_regions"] = protected_regions
    return {"status": "success", "command": "grid fit", "artifacts": artifacts, "warnings": background_warnings}


def load_source_grid(root: Path, project: dict[str, Any]) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    npz_relative = project["artifacts"].get("active_source_grid")
    meta_relative = project["artifacts"].get("active_source_grid_meta")
    if not npz_relative or not meta_relative:
        raise ConstraintError("项目尚未完成 grid fit")
    npz_path = root / npz_relative
    meta_path = root / meta_relative
    if not npz_path.exists() or not meta_path.exists():
        raise InputError("active source-grid 产物缺失")
    meta = read_json(str(meta_path))
    validate(meta, "source-grid-meta.schema.json", subject="source-grid meta")
    with np.load(npz_path, allow_pickle=False) as archive:
        arrays = {name: archive[name] for name in ("rgb_u8", "lab_f32", "active_mask", "coverage_f32")}
    expected_shape = (meta["dimensions"]["height"], meta["dimensions"]["width"])
    if arrays["rgb_u8"].shape != (*expected_shape, 3) or arrays["lab_f32"].shape != (*expected_shape, 3):
        raise ConstraintError("source-grid RGB/Lab shape 不符合 meta dimensions")
    if arrays["active_mask"].shape != expected_shape or arrays["coverage_f32"].shape != expected_shape:
        raise ConstraintError("source-grid mask/coverage shape 不符合 meta dimensions")
    if arrays["rgb_u8"].dtype != np.uint8 or arrays["lab_f32"].dtype != np.float32 or arrays["active_mask"].dtype != np.bool_ or arrays["coverage_f32"].dtype != np.float32:
        raise ConstraintError("source-grid dtype 不符合契约")
    if np.any(arrays["coverage_f32"] < 0) or np.any(arrays["coverage_f32"] > 1):
        raise ConstraintError("source-grid coverage 超出 [0,1]")
    expected = source_grid_payload_sha256(arrays)
    if expected != meta["source_grid_payload_sha256"]:
        raise ConstraintError("source-grid canonical hash 不匹配")
    return arrays, meta
