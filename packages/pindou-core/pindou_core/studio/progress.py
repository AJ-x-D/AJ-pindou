from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pindou_core.canonical import read_json, write_json_atomic
from pindou_core.errors import ConstraintError, InputError
from pindou_core.project.operations import load_project
from pindou_core.quantize.engine import load_grid
from pindou_core.validation import validate

_PROGRESS_MUTEXES: dict[str, threading.RLock] = {}
_PROGRESS_MUTEXES_GUARD = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _mutex(path: str | Path) -> threading.RLock:
    key = str(Path(path).resolve())
    with _PROGRESS_MUTEXES_GUARD:
        return _PROGRESS_MUTEXES.setdefault(key, threading.RLock())


def _point_key(point: dict[str, int]) -> tuple[int, int]:
    return int(point["x"]), int(point["y"])


def _progress_path(root: Path, revision_id: str) -> Path:
    return root / "production" / f"progress-{revision_id}.json"


def _grid_context(project_path: str | Path, revision_id: str | None = None) -> tuple[Path, dict[str, Any], dict[str, Any], str, dict[str, Any]]:
    root, project = load_project(str(project_path))
    target_revision = revision_id or project.get("active_revision_id")
    if not target_revision:
        raise ConstraintError("项目尚未生成可跟踪生产进度的 grid revision")
    grid, grid_hash = load_grid(root, project, target_revision)
    entry = next((item for item in project["revisions"] if item["revision_id"] == target_revision), None)
    if entry is None:
        raise ConstraintError(f"项目 revision 不存在: {target_revision}")
    return root, project, grid, grid_hash, entry


def _tile_bounds(grid: dict[str, Any]) -> list[dict[str, int]]:
    layout = grid["board_layout"]
    width = grid["dimensions"]["width"]
    height = grid["dimensions"]["height"]
    x_edges = [0, *layout["seam_boundaries"]["x"], width]
    y_edges = [0, *layout["seam_boundaries"]["y"], height]
    if len(x_edges) != layout["tiles_x"] + 1 or len(y_edges) != layout["tiles_y"] + 1:
        raise ConstraintError("grid board_layout 切分边界与 tile 数量不一致")
    if x_edges != sorted(set(x_edges)) or y_edges != sorted(set(y_edges)):
        raise ConstraintError("grid board_layout 切分边界无效")
    return [
        {
            "tile_x": tile_x,
            "tile_y": tile_y,
            "tile_index": tile_y * layout["tiles_x"] + tile_x + 1,
            "x0": x_edges[tile_x],
            "y0": y_edges[tile_y],
            "x1": x_edges[tile_x + 1],
            "y1": y_edges[tile_y + 1],
        }
        for tile_y in range(layout["tiles_y"])
        for tile_x in range(layout["tiles_x"])
    ]


def _recompute(progress: dict[str, Any], grid: dict[str, Any]) -> None:
    width = grid["dimensions"]["width"]
    height = grid["dimensions"]["height"]
    placed: set[tuple[int, int]] = set()
    for point in progress["placed_cells"]:
        x, y = _point_key(point)
        if not (0 <= x < width and 0 <= y < height):
            raise ConstraintError(f"production progress 坐标越界: ({x}, {y})")
        if grid["cells"][y][x] is None:
            raise ConstraintError(f"production progress 不能标记空 cell: ({x}, {y})")
        if (x, y) in placed:
            raise ConstraintError(f"production progress 包含重复坐标: ({x}, {y})")
        placed.add((x, y))
    progress["placed_cells"] = [
        {"x": x, "y": y} for x, y in sorted(placed, key=lambda item: (item[1], item[0]))
    ]

    totals: dict[str, int] = {}
    placed_by_code: dict[str, int] = {}
    total_cells = 0
    for y, row in enumerate(grid["cells"]):
        for x, code in enumerate(row):
            if code is None:
                continue
            total_cells += 1
            totals[code] = totals.get(code, 0) + 1
            if (x, y) in placed:
                placed_by_code[code] = placed_by_code.get(code, 0) + 1
    progress["color_progress"] = {
        code: {
            "total": totals[code],
            "placed": placed_by_code.get(code, 0),
            "remaining": totals[code] - placed_by_code.get(code, 0),
        }
        for code in sorted(totals)
    }

    tiles: list[dict[str, Any]] = []
    for bounds in _tile_bounds(grid):
        tile_total = 0
        tile_placed = 0
        for y in range(bounds["y0"], bounds["y1"]):
            for x in range(bounds["x0"], bounds["x1"]):
                if grid["cells"][y][x] is None:
                    continue
                tile_total += 1
                tile_placed += int((x, y) in placed)
        tiles.append(
            {
                "tile_x": bounds["tile_x"],
                "tile_y": bounds["tile_y"],
                "tile_index": bounds["tile_index"],
                "bounds": {key: bounds[key] for key in ("x0", "y0", "x1", "y1")},
                "total": tile_total,
                "placed": tile_placed,
                "remaining": tile_total - tile_placed,
            }
        )
    progress["tiles"] = tiles
    placed_count = len(placed)
    progress["summary"] = {
        "total": total_cells,
        "placed": placed_count,
        "remaining": total_cells - placed_count,
    }
    progress["status"] = "not_started" if placed_count == 0 else ("complete" if placed_count == total_cells else "in_progress")


def _validate_progress(progress: dict[str, Any]) -> None:
    validate(progress, "production-progress.schema.json", subject="Production progress")
    summary = progress["summary"]
    if summary["placed"] + summary["remaining"] != summary["total"]:
        raise ConstraintError("production progress summary 计数不守恒")
    if summary["placed"] != len(progress["placed_cells"]):
        raise ConstraintError("production progress placed_cells 与 summary 不一致")
    if sum(item["total"] for item in progress["color_progress"].values()) != summary["total"]:
        raise ConstraintError("production progress 按颜色总数与 summary 不一致")
    if sum(item["placed"] for item in progress["color_progress"].values()) != summary["placed"]:
        raise ConstraintError("production progress 按颜色完成数与 summary 不一致")
    if sum(item["total"] for item in progress["tiles"]) != summary["total"]:
        raise ConstraintError("production progress 按板块总数与 summary 不一致")
    if sum(item["placed"] for item in progress["tiles"]) != summary["placed"]:
        raise ConstraintError("production progress 按板块完成数与 summary 不一致")
    for item in [*progress["color_progress"].values(), *progress["tiles"]]:
        if item["placed"] + item["remaining"] != item["total"]:
            raise ConstraintError("production progress 子计数不守恒")


def _save_progress(path: str | Path, progress: dict[str, Any]) -> None:
    progress["updated_at"] = _now()
    _validate_progress(progress)
    write_json_atomic(str(path), progress, overwrite=True)


def load_progress(progress_path: str | Path, project_path: str | Path | None = None) -> dict[str, Any]:
    path = Path(progress_path)
    with _mutex(path):
        if not path.exists():
            raise InputError(f"production progress 不可读: {path}")
        progress = read_json(str(path))
        _validate_progress(progress)
        if project_path is not None:
            _, project, grid, grid_hash, entry = _grid_context(project_path, progress["revision_id"])
            if project["project_id"] != progress["project_id"]:
                raise ConstraintError("production progress 与项目不匹配")
            if entry["grid_path"] != progress["grid_path"] or grid_hash != progress["grid_payload_sha256"]:
                raise ConstraintError("production progress 绑定的 grid 已变化")
            expected = dict(progress)
            _recompute(expected, grid)
            for key in ("placed_cells", "color_progress", "tiles", "summary", "status"):
                if expected[key] != progress[key]:
                    raise ConstraintError(f"production progress 派生字段不一致: {key}")
        return progress


def create_progress(project_path: str | Path, revision_id: str | None = None) -> dict[str, Any]:
    root, project, grid, grid_hash, entry = _grid_context(project_path, revision_id)
    target_revision = grid["revision_id"]
    path = _progress_path(root, target_revision)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _mutex(path):
        if path.exists():
            progress = load_progress(path, root)
            return {
                "status": "success",
                "command": "studio progress create",
                "artifacts": {"progress": path.relative_to(root).as_posix()},
                "warnings": ["production progress 已存在；已恢复现有记录"],
                "progress": progress,
            }
        timestamp = _now()
        progress: dict[str, Any] = {
            "schema_version": "1.0.0",
            "progress_id": f"progress-{target_revision}",
            "project_id": project["project_id"],
            "revision_id": target_revision,
            "grid_path": entry["grid_path"],
            "grid_payload_sha256": grid_hash,
            "dimensions": dict(grid["dimensions"]),
            "placed_cells": [],
            "color_progress": {},
            "tiles": [],
            "summary": {"total": 0, "placed": 0, "remaining": 0},
            "status": "not_started",
            "created_at": timestamp,
            "updated_at": timestamp,
        }
        _recompute(progress, grid)
        _validate_progress(progress)
        write_json_atomic(str(path), progress, overwrite=False)
        return {
            "status": "success",
            "command": "studio progress create",
            "artifacts": {"progress": path.relative_to(root).as_posix()},
            "warnings": [],
            "progress": progress,
        }


def _mutate(
    project_path: str | Path,
    progress_path: str | Path,
    mutation: Callable[[set[tuple[int, int]], dict[str, Any]], None],
) -> dict[str, Any]:
    path = Path(progress_path)
    with _mutex(path):
        progress = load_progress(path, project_path)
        _, _, grid, _, _ = _grid_context(project_path, progress["revision_id"])
        placed = {_point_key(point) for point in progress["placed_cells"]}
        mutation(placed, grid)
        progress["placed_cells"] = [{"x": x, "y": y} for x, y in placed]
        _recompute(progress, grid)
        _save_progress(path, progress)
        return progress


def mark_cell(
    project_path: str | Path,
    progress_path: str | Path,
    x: int,
    y: int,
    *,
    placed: bool = True,
) -> dict[str, Any]:
    if not isinstance(placed, bool):
        raise ConstraintError("production progress placed 必须是 boolean")

    def mutation(points: set[tuple[int, int]], grid: dict[str, Any]) -> None:
        width = grid["dimensions"]["width"]
        height = grid["dimensions"]["height"]
        if isinstance(x, bool) or isinstance(y, bool) or not isinstance(x, int) or not isinstance(y, int):
            raise ConstraintError("production progress 坐标必须是整数")
        if not (0 <= x < width and 0 <= y < height):
            raise ConstraintError(f"production progress 坐标越界: ({x}, {y})")
        if grid["cells"][y][x] is None:
            raise ConstraintError(f"不能标记空 cell: ({x}, {y})")
        (points.add if placed else points.discard)((x, y))

    return _mutate(project_path, progress_path, mutation)


def mark_color(
    project_path: str | Path,
    progress_path: str | Path,
    code: str,
    *,
    placed: bool = True,
) -> dict[str, Any]:
    if not isinstance(placed, bool):
        raise ConstraintError("production progress placed 必须是 boolean")

    def mutation(points: set[tuple[int, int]], grid: dict[str, Any]) -> None:
        matching = {(x, y) for y, row in enumerate(grid["cells"]) for x, value in enumerate(row) if value == code}
        if not matching:
            raise ConstraintError(f"grid 中不存在色号: {code}")
        points.update(matching) if placed else points.difference_update(matching)

    return _mutate(project_path, progress_path, mutation)


def mark_tile(
    project_path: str | Path,
    progress_path: str | Path,
    tile_x: int,
    tile_y: int,
    *,
    placed: bool = True,
) -> dict[str, Any]:
    if not isinstance(placed, bool):
        raise ConstraintError("production progress placed 必须是 boolean")

    def mutation(points: set[tuple[int, int]], grid: dict[str, Any]) -> None:
        if isinstance(tile_x, bool) or isinstance(tile_y, bool) or not isinstance(tile_x, int) or not isinstance(tile_y, int):
            raise ConstraintError("production progress tile 坐标必须是整数")
        bounds = next(
            (item for item in _tile_bounds(grid) if item["tile_x"] == tile_x and item["tile_y"] == tile_y),
            None,
        )
        if bounds is None:
            raise ConstraintError(f"production progress tile 越界: ({tile_x}, {tile_y})")
        matching = {
            (x, y)
            for y in range(bounds["y0"], bounds["y1"])
            for x in range(bounds["x0"], bounds["x1"])
            if grid["cells"][y][x] is not None
        }
        points.update(matching) if placed else points.difference_update(matching)

    return _mutate(project_path, progress_path, mutation)
