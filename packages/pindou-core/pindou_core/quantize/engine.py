from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from pindou_core import __version__
from pindou_core.board import load_board_profile, seam_boundaries
from pindou_core.canonical import canonical_sha256, read_json, write_json_atomic
from pindou_core.errors import ConstraintError, InputError
from pindou_core.grid.fit import load_source_grid
from pindou_core.palette import find_palette
from pindou_core.project.operations import (
    append_event,
    load_active_spec,
    load_project,
    update_project,
)
from pindou_core.project.regions import load_regions, region_masks
from pindou_core.project.state import transition_project
from pindou_core.quantize.color import ciede2000
from pindou_core.validation import validate


def _distance_matrix(source_lab: np.ndarray, palette_lab: np.ndarray, chunk_size: int = 4096) -> np.ndarray:
    output = np.empty((len(source_lab), len(palette_lab)), dtype=np.float32)
    for start in range(0, len(source_lab), chunk_size):
        stop = min(len(source_lab), start + chunk_size)
        output[start:stop] = ciede2000(source_lab[start:stop, None, :], palette_lab[None, :, :]).astype(np.float32)
    return output


def _flat_region_masks(payload: dict[str, Any], width: int, height: int) -> dict[str, np.ndarray]:
    return {key: value.reshape(-1) for key, value in region_masks(payload, width, height).items()}


def _validate_assignments(spec: dict[str, Any], palette_codes: set[str], available_codes: set[str], regions: dict[str, np.ndarray], active_flat: np.ndarray) -> None:
    assignments = spec["palette"]["required_assignments"]
    seen: dict[int, str] = {}
    for assignment in assignments:
        code = assignment["code"]
        region_id = assignment["region_id"]
        if code not in palette_codes:
            raise ConstraintError(f"required assignment 色号不在当前 palette version: {assignment['assignment_id']} / {code}")
        if code not in available_codes:
            raise ConstraintError(f"required assignment 色号不可用或被 excluded: {assignment['assignment_id']} / {code}")
        if region_id not in regions:
            raise ConstraintError(f"required assignment 未绑定合法区域: {assignment['assignment_id']} / {region_id}")
        if assignment["max_cells"] is not None and assignment["max_cells"] < assignment["min_cells"]:
            raise ConstraintError(f"required assignment max_cells 小于 min_cells: {assignment['assignment_id']}")
        eligible = regions[region_id] & active_flat
        if int(eligible.sum()) < assignment["min_cells"]:
            raise ConstraintError(f"required assignment 区域容量不足: {assignment['assignment_id']}")
        for index in np.flatnonzero(eligible):
            previous = seen.get(int(index))
            if previous is not None and previous != code:
                raise ConstraintError(f"不同色号的 required assignments 覆盖同一格: {previous} / {assignment['assignment_id']}")
            seen[int(index)] = code


def _next_active(rank_row: np.ndarray, current: int, active: set[int]) -> int | None:
    found_current = False
    for candidate in rank_row:
        candidate = int(candidate)
        if not found_current:
            if candidate == current:
                found_current = True
            continue
        if candidate in active:
            return candidate
    # A current color may already have been removed; fall back to the best active color.
    for candidate in rank_row:
        candidate = int(candidate)
        if candidate in active:
            return candidate
    return None


def _reduce_palette(
    distances: np.ndarray,
    ranks: np.ndarray,
    assignments: np.ndarray,
    locked: np.ndarray,
    weights: np.ndarray,
    codes: list[str],
    required_indices: set[int],
    max_colors: int | None,
) -> tuple[np.ndarray, set[int], list[dict[str, Any]]]:
    used = {int(item) for item in assignments[~locked]} | set(required_indices)
    active = set(used)
    if max_colors is None or len(active) <= max_colors:
        return assignments, active, []
    if len(required_indices) > max_colors:
        raise ConstraintError("required assignment 色号数大于 max_colors")

    # The current and next pointers are updated only for affected cells. Each cell
    # advances through its stable preference ranks as colors are removed, avoiding
    # a full N x K scan for every candidate at every round.
    free_positions = np.flatnonzero(~locked)
    assigned_cells: list[set[int]] = [set() for _ in codes]
    dependents: list[set[int]] = [set() for _ in codes]
    next_color = np.full(len(assignments), -1, dtype=np.int32)
    losses = np.zeros(len(codes), dtype=np.float64)

    for pos in free_positions:
        pos = int(pos)
        current = int(assignments[pos])
        assigned_cells[current].add(pos)
        nxt = _next_active(ranks[pos], current, active)
        if nxt is not None:
            next_color[pos] = nxt
            dependents[nxt].add(pos)
            losses[current] += float(weights[pos]) * float(distances[pos, nxt] - distances[pos, current])

    changes: list[dict[str, Any]] = []
    while len(active) > max_colors:
        candidates = [index for index in active if index not in required_indices]
        if not candidates:
            raise ConstraintError("可移除色号不足以满足 max_colors；请提高上限或减少 required assignment")
        remove = min(candidates, key=lambda index: (losses[index], codes[index]))
        affected_dependents = list(dependents[remove])
        affected_assigned = list(assigned_cells[remove])
        old_count = len(affected_assigned)
        old_loss = float(losses[remove])
        active.remove(remove)
        losses[remove] = 0.0
        dependents[remove].clear()
        assigned_cells[remove].clear()

        # Cells whose next preference was removed retain their current assignment,
        # but their incremental loss changes to the next surviving preference.
        for pos in affected_dependents:
            current = int(assignments[pos])
            old_next = int(next_color[pos])
            dependents[old_next].discard(pos)
            old_delta = 0.0 if old_next < 0 else float(weights[pos]) * float(distances[pos, old_next] - distances[pos, current])
            nxt = _next_active(ranks[pos], current, active)
            next_color[pos] = -1 if nxt is None else nxt
            new_delta = 0.0 if nxt is None else float(weights[pos]) * float(distances[pos, nxt] - distances[pos, current])
            losses[current] += new_delta - old_delta
            if nxt is not None:
                dependents[nxt].add(pos)

        # Cells currently assigned to the removed color move to their first
        # surviving preference. The new color may have been unused before.
        for pos in affected_assigned:
            pos = int(pos)
            nxt = _next_active(ranks[pos], remove, active)
            if nxt is None:
                raise ConstraintError("颜色缩减后存在没有可用替代色的格子")
            active.add(nxt)
            if next_color[pos] >= 0:
                dependents[int(next_color[pos])].discard(pos)
            assignments[pos] = nxt
            assigned_cells[nxt].add(pos)
            new_next = _next_active(ranks[pos], nxt, active)
            next_color[pos] = -1 if new_next is None else new_next
            new_delta = 0.0 if new_next is None else float(weights[pos]) * float(distances[pos, new_next] - distances[pos, nxt])
            losses[nxt] += new_delta
            if new_next is not None:
                dependents[new_next].add(pos)

        changes.append({"removed_code": codes[remove], "affected_cells": old_count, "delta_e_loss": old_loss})

    return assignments, active, changes


def _grid_payload(grid: dict[str, Any]) -> dict[str, Any]:
    return {key: grid[key] for key in ("schema_version", "dimensions", "coordinate_system", "board_layout", "palette_ref", "background_display", "cells", "protected_region_refs")}


def grid_payload_sha256(grid: dict[str, Any]) -> str:
    return canonical_sha256(_grid_payload(grid))


def quantize_project(project_path: str, explicit_palette: str | None = None, protected_regions_override: str | None = None) -> dict[str, Any]:
    root, project = load_project(project_path)
    spec = load_active_spec(root, project)
    arrays, source_meta = load_source_grid(root, project)
    height, width = arrays["active_mask"].shape
    regions_payload = load_regions(root, project, width, height)
    if protected_regions_override:
        override = read_json(protected_regions_override)
        from pindou_core.project.regions import _check_regions
        _check_regions(override, width, height)
        if override.get("source_grid_payload_sha256") != source_meta["source_grid_payload_sha256"]:
            raise ConstraintError("--protected-regions 与 active source-grid hash 不匹配")
        regions_payload = override
    regions = _flat_region_masks(regions_payload, width, height)
    palette_spec = spec["palette"]
    palette, palette_hash, palette_path = find_palette(palette_spec["brand"], palette_spec["palette_id"], palette_spec["palette_version"], explicit_palette)
    colors = sorted([color for color in palette["colors"] if not color["deprecated"]], key=lambda item: item["code"])
    all_codes = {color["code"] for color in colors}
    excluded = set(palette_spec["excluded_codes"])
    available_colors = [color for color in colors if color["code"] not in excluded]
    if palette_spec["stock_policy"] == "hard":
        available_colors = [color for color in available_colors if color["availability"] != "out_of_stock" and palette_spec["stock"].get(color["code"], 1) > 0]
    available_codes = {color["code"] for color in available_colors}
    if not available_colors:
        raise ConstraintError("过滤后无可用颜色")
    active_flat = arrays["active_mask"].reshape(-1)
    _validate_assignments(spec, all_codes, available_codes, regions, active_flat)
    active_positions = np.flatnonzero(active_flat)
    labs = arrays["lab_f32"].reshape(-1, 3)[active_positions].astype(np.float64)
    palette_labs = np.array([color["lab"] for color in available_colors], dtype=np.float64)
    codes = [color["code"] for color in available_colors]
    distances = _distance_matrix(labs, palette_labs)
    assignments = np.argmin(distances, axis=1).astype(np.int32)
    weights = np.ones(len(active_positions), dtype=np.float64)
    local_lookup = {int(flat): local for local, flat in enumerate(active_positions)}
    locked = np.zeros(len(active_positions), dtype=bool)
    regions_local = {region_id: np.array([local_lookup[int(index)] for index in np.flatnonzero(mask) if int(index) in local_lookup], dtype=np.int64) for region_id, mask in regions.items()}
    code_to_index = {code: index for index, code in enumerate(codes)}
    required_indices: set[int] = set()
    for assignment in palette_spec["required_assignments"]:
        code_index = code_to_index[assignment["code"]]
        required_indices.add(code_index)
        region_local = regions_local[assignment["region_id"]]
        if len(region_local):
            weights[region_local] = np.maximum(weights[region_local], float(next(region["rules"]["weight"] for region in regions_payload["regions"] if region["region_id"] == assignment["region_id"])))
        natural_count = int(np.sum(assignments[region_local] == code_index))
        if natural_count < assignment["min_cells"]:
            candidates = [int(local) for local in region_local if not locked[int(local)] and int(assignments[int(local)]) != code_index]
            candidates.sort(key=lambda local: (float(distances[local, code_index] - distances[local, assignments[local]]), int(active_positions[local]) // width, int(active_positions[local]) % width))
            needed = assignment["min_cells"] - natural_count
            if len(candidates) < needed:
                raise ConstraintError(f"required assignment 无法满足 min_cells: {assignment['assignment_id']}")
            for local in candidates[:needed]:
                assignments[local] = code_index
                locked[local] = True
        final_count = int(np.sum(assignments[region_local] == code_index))
        if assignment["max_cells"] is not None and final_count > assignment["max_cells"]:
            removable = [int(local) for local in region_local if not locked[int(local)] and int(assignments[int(local)]) == code_index]
            removable.sort(key=lambda local: (float(np.min(np.delete(distances[local], code_index)) - distances[local, code_index]), int(active_positions[local]) // width, int(active_positions[local]) % width))
            need = final_count - assignment["max_cells"]
            if len(removable) < need:
                raise ConstraintError(f"required assignment 无法满足 max_cells: {assignment['assignment_id']}")
            for local in removable[:need]:
                alternatives = [index for index in range(len(codes)) if index != code_index]
                assignments[local] = min(alternatives, key=lambda index: (float(distances[local, index]), codes[index]))

    # Apply the project-level protected weights to every region, including regions
    # without a required assignment.
    region_rules = {region["region_id"]: region["rules"] for region in regions_payload["regions"]}
    for region_id, region_local in regions_local.items():
        weights[region_local] = np.maximum(weights[region_local], float(region_rules[region_id]["weight"]))
    ranks = np.argsort(distances, axis=1, kind="stable")
    assignments, _active_palette_indices, reduction_changes = _reduce_palette(
        distances, ranks, assignments, locked, weights, codes, required_indices, palette_spec["max_colors"]
    )
    # Required assignments are checked after reduction as well; reduction may not
    # silently violate a region's minimum or maximum.
    for assignment in palette_spec["required_assignments"]:
        region_local = regions_local[assignment["region_id"]]
        code_index = code_to_index[assignment["code"]]
        count = int(np.sum(assignments[region_local] == code_index))
        if count < assignment["min_cells"] or (assignment["max_cells"] is not None and count > assignment["max_cells"]):
            raise ConstraintError(f"颜色缩减后 required assignment 约束失效: {assignment['assignment_id']}")

    cells: list[list[str | None]] = [[None for _ in range(width)] for _ in range(height)]
    for local, flat_index in enumerate(active_positions):
        y, x = divmod(int(flat_index), width)
        cells[y][x] = codes[int(assignments[local])]
    profile, profile_hash, _ = load_board_profile(spec["board"]["profile_id"], spec["board"]["profile_version"])
    revision_number = len(project["revisions"]) + 1
    revision_id = f"rev-{revision_number:04d}"
    spec_hash = next(item["spec_payload_sha256"] for item in project["spec_revisions"] if item["spec_revision_id"] == project["active_spec_revision_id"])
    grid: dict[str, Any] = {
        "schema_version": "1.0.0",
        "grid_id": f"grid-{revision_number:04d}",
        "project_id": project["project_id"],
        "revision_id": revision_id,
        "parent_revision_id": project.get("active_revision_id"),
        "dimensions": {"width": width, "height": height},
        "coordinate_system": {"origin": "top-left", "x_axis": "right", "y_axis": "down", "index_base": 0, "storage": "row-major", "cell_access": "cells[y][x]", "display_index_base": 1},
        "board_layout": {"profile_ref": {"profile_id": profile["profile_id"], "version": profile["version"], "payload_sha256": profile_hash}, "tiles_x": spec["board"]["tiles_x"], "tiles_y": spec["board"]["tiles_y"], "seam_boundaries": seam_boundaries(profile, spec["board"]["tiles_x"], spec["board"]["tiles_y"]), "tile_order": "row-major"},
        "palette_ref": {"brand": palette["brand"], "palette_id": palette["palette_id"], "version": palette["version"], "payload_sha256": palette_hash},
        "background_display": {"mode": "transparent" if spec["design"]["background"]["mode"] == "empty" else "solid", "srgb_hex": None if spec["design"]["background"]["mode"] == "empty" else spec["design"]["background"]["display_color_srgb"]},
        "cells": cells,
        "protected_region_refs": [region["region_id"] for region in regions_payload.get("regions", [])],
        "provenance": {"core_version": __version__, "algorithm_id": "weighted-palette-reduction-v1", "input_sha256": project["input"]["sha256"], "spec_revision_id": project["active_spec_revision_id"], "spec_payload_sha256": spec_hash, "source_grid_payload_sha256": source_meta["source_grid_payload_sha256"]},
    }
    validate(grid, "grid.schema.json", subject="grid")
    payload_hash = grid_payload_sha256(grid)
    grid_path = root / f"revisions/{revision_id}/grid.json"
    write_json_atomic(str(grid_path), grid, overwrite=False)
    project["palette"]["palette_payload_sha256"] = palette_hash
    project["active_revision_id"] = revision_id
    project["revisions"].append({"revision_id": revision_id, "parent_revision_id": grid["parent_revision_id"], "grid_path": grid_path.relative_to(root).as_posix(), "grid_payload_sha256": payload_hash})
    project["artifacts"]["active_grid"] = grid_path.relative_to(root).as_posix()
    project["artifacts"]["active_quality_report"] = None
    transition = transition_project(
        project,
        "palette_locked",
        allowed_from={"grid_fitted", "palette_locked", "reviewed", "approved", "exported"},
        reason="palette_quantized_to_new_revision",
    )
    project["active_approval"] = None
    update_project(root, project)
    append_event(root, {"event": "palette_quantized", "revision_id": revision_id, "grid_payload_sha256": payload_hash, "palette_payload_sha256": palette_hash, "removed_colors": reduction_changes, **transition})
    return {"status": "success", "command": "palette quantize", "artifacts": {"grid": grid_path.relative_to(root).as_posix()}, "warnings": [], "revision_id": revision_id, "grid_payload_sha256": payload_hash, "palette_path": str(palette_path)}


def load_grid(root: Path, project: dict[str, Any], revision_id: str | None = None) -> tuple[dict[str, Any], str]:
    target_revision = revision_id or project.get("active_revision_id")
    if not target_revision:
        raise ConstraintError("项目尚未生成 grid revision")
    entry = next((item for item in project["revisions"] if item["revision_id"] == target_revision), None)
    if entry is None:
        raise InputError(f"找不到 revision: {target_revision}")
    path = root / entry["grid_path"]
    if not path.exists():
        raise InputError(f"grid.json 缺失: {path}")
    grid = read_json(str(path))
    validate(grid, "grid.schema.json", subject="grid")
    width, height = grid["dimensions"]["width"], grid["dimensions"]["height"]
    if len(grid["cells"]) != height or any(len(row) != width for row in grid["cells"]):
        raise ConstraintError("grid cells 尺寸不符合 dimensions")
    payload_hash = grid_payload_sha256(grid)
    if payload_hash != entry["grid_payload_sha256"]:
        raise ConstraintError("grid payload hash 不匹配")
    return grid, payload_hash
