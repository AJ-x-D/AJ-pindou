from __future__ import annotations

from collections import deque
from typing import Any

import numpy as np

from pindou_core.canonical import write_json_atomic
from pindou_core.palette import color_by_code, find_palette
from pindou_core.project.operations import (
    append_event,
    load_active_spec,
    load_project,
    update_project,
)
from pindou_core.project.regions import load_regions, region_masks
from pindou_core.project.state import transition_project
from pindou_core.quantize.engine import load_grid
from pindou_core.validation import validate


def _component_checks(
    cells: list[list[str | None]],
    protected: np.ndarray,
    *,
    warn_isolated: bool,
    warn_small: bool,
) -> list[dict[str, Any]]:
    height, width = len(cells), len(cells[0])
    visited = np.zeros((height, width), dtype=bool)
    checks: list[dict[str, Any]] = []
    for y in range(height):
        for x in range(width):
            if visited[y, x] or cells[y][x] is None:
                continue
            code = cells[y][x]
            queue: deque[tuple[int, int]] = deque([(y, x)])
            visited[y, x] = True
            component: list[tuple[int, int]] = []
            while queue:
                cy, cx = queue.popleft()
                component.append((cy, cx))
                for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                    if 0 <= ny < height and 0 <= nx < width and not visited[ny, nx] and cells[ny][nx] == code:
                        visited[ny, nx] = True
                        queue.append((ny, nx))
            if len(component) == 1 and warn_isolated:
                cy, cx = component[0]
                checks.append({"check_id": "isolated-bead", "severity": "warning", "category": "manufacturability", "message": f"发现 1 个孤立豆: {code}", "cells": [{"x": cx, "y": cy}], "metrics": {"component_size": 1, "protected": bool(protected[cy, cx])}, "suggestion": "检查是否为必要高光；P0 不自动删除", "auto_fix_available": False})
            elif len(component) < 3 and warn_small:
                checks.append({"check_id": "small-component", "severity": "warning", "category": "manufacturability", "message": f"发现小连通区域: {code} / {len(component)} 格", "cells": [{"x": cx, "y": cy} for cy, cx in component], "metrics": {"component_size": len(component)}, "suggestion": "检查是否为必要细节", "auto_fix_available": False})
    return checks


def analyze_project(project_path: str, revision_id: str | None = None) -> dict[str, Any]:
    root, project = load_project(project_path)
    spec = load_active_spec(root, project)
    grid, grid_hash = load_grid(root, project, revision_id)
    target_revision = grid["revision_id"]
    width, height = grid["dimensions"]["width"], grid["dimensions"]["height"]
    palette, _, _ = find_palette(spec["palette"]["brand"], spec["palette"]["palette_id"], spec["palette"]["palette_version"])
    codes = set(color_by_code(palette))
    cells = grid["cells"]
    checks: list[dict[str, Any]] = []
    invariants: dict[str, bool] = {}
    dimensions_valid = len(cells) == height and all(len(row) == width for row in cells)
    invariants["grid_dimensions_valid"] = dimensions_valid
    if not dimensions_valid:
        checks.append({"check_id": "grid-dimensions", "severity": "error", "category": "schema", "message": "grid cells 尺寸与 dimensions 不一致", "cells": [], "metrics": {}, "suggestion": "重新生成 grid revision", "auto_fix_available": False})
    invalid_cells = [{"x": x, "y": y, "code": cells[y][x]} for y in range(min(height, len(cells))) for x in range(min(width, len(cells[y]))) if cells[y][x] is not None and cells[y][x] not in codes]
    invariants["palette_codes_valid"] = not invalid_cells
    if invalid_cells:
        checks.append({"check_id": "palette-codes", "severity": "error", "category": "palette", "message": "grid 包含当前色板不存在的色号", "cells": invalid_cells[:100], "metrics": {"invalid_count": len(invalid_cells)}, "suggestion": "锁定正确 palette version 后重新量化", "auto_fix_available": False})
    active_count = sum(cell is not None for row in cells for cell in row)
    bom_counts: dict[str, int] = {}
    for row in cells:
        for code in row:
            if code is not None:
                bom_counts[code] = bom_counts.get(code, 0) + 1
    invariants["bom_count_matches"] = active_count == sum(bom_counts.values())
    if not invariants["bom_count_matches"]:
        checks.append({"check_id": "bom-conservation", "severity": "error", "category": "manufacturing", "message": "BOM 数量守恒失败", "cells": [], "metrics": {"active_count": active_count, "bom_count": sum(bom_counts.values())}, "suggestion": "重新生成 grid revision", "auto_fix_available": False})
    layout = grid["board_layout"]
    tiles_x, tiles_y = layout["tiles_x"], layout["tiles_y"]
    seam_x, seam_y = layout["seam_boundaries"]["x"], layout["seam_boundaries"]["y"]
    valid_layout = width > 0 and height > 0 and len(seam_x) == max(tiles_x - 1, 0) and len(seam_y) == max(tiles_y - 1, 0)
    invariants["board_tiles_cover_once"] = valid_layout
    if not valid_layout:
        checks.append({"check_id": "board-coverage", "severity": "error", "category": "manufacturing", "message": "豆板切分边界不符合 board_layout", "cells": [], "metrics": {"tiles_x": tiles_x, "tiles_y": tiles_y}, "suggestion": "使用 profile 重新生成 grid revision", "auto_fix_available": False})
    regions_payload = load_regions(root, project, width, height)
    protected = np.zeros((height, width), dtype=bool)
    for mask in region_masks(regions_payload, width, height).values():
        protected |= mask
    if dimensions_valid and (spec["manufacturing"]["connectivity"] == "warn" or spec["manufacturing"]["small_regions"] == "warn"):
        checks.extend(
            _component_checks(
                cells,
                protected,
                warn_isolated=spec["manufacturing"]["connectivity"] == "warn",
                warn_small=spec["manufacturing"]["small_regions"] == "warn",
            )
        )
    for boundary, axis in ((seam_x, "x"), (seam_y, "y")):
        for boundary_value in boundary:
            for code in codes:
                left = any(cells[y][boundary_value - 1] == code for y in range(height)) if axis == "x" else any(cells[boundary_value - 1][x] == code for x in range(width))
                right = any(cells[y][boundary_value] == code for y in range(height)) if axis == "x" else any(cells[boundary_value][x] == code for x in range(width))
                if left and right:
                    checks.append({"check_id": "seam-crossing", "severity": "warning", "category": "manufacturability", "message": f"色号 {code} 跨越豆板接缝 {axis}={boundary_value}", "cells": [], "metrics": {"axis": axis, "boundary": boundary_value, "code": code}, "suggestion": "打印分板时检查轮廓或关键特征是否跨缝", "auto_fix_available": False})
    if active_count == 0:
        checks.append({"check_id": "empty-grid", "severity": "error", "category": "input", "message": "grid 没有任何实际拼豆格", "cells": [], "metrics": {}, "suggestion": "确认背景处理或输入图片", "auto_fix_available": False})
    errors = sum(check["severity"] == "error" for check in checks)
    warnings = sum(check["severity"] == "warning" for check in checks)
    report = {
        "schema_version": "1.0.0",
        "project_id": project["project_id"],
        "revision_id": target_revision,
        "grid_payload_sha256": grid_hash,
        "summary": {"status": "error" if errors else ("warning" if warnings else "pass"), "error_count": errors, "warning_count": warnings, "info_count": 0},
        "invariants": invariants,
        "checks": checks,
    }
    validate(report, "quality-report.schema.json", subject="quality report")
    report_path = root / f"revisions/{target_revision}/quality-report.json"
    write_json_atomic(str(report_path), report, overwrite=True)
    if target_revision == project.get("active_revision_id"):
        project["artifacts"]["active_quality_report"] = report_path.relative_to(root).as_posix()
        transition = transition_project(
            project,
            "reviewed",
            allowed_from={"palette_locked", "reviewed", "approved", "exported"},
            reason="quality_report_generated",
        )
        project["active_approval"] = None
        update_project(root, project)
    else:
        transition = {}
    append_event(root, {"event": "analyzed", "revision_id": target_revision, "grid_payload_sha256": grid_hash, "status": report["summary"]["status"], **transition})
    return {"status": "success", "command": "analyze", "artifacts": {"quality_report": report_path.relative_to(root).as_posix()}, "warnings": [check["message"] for check in checks if check["severity"] == "warning"], "summary": report["summary"]}
