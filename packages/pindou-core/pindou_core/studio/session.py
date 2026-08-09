from __future__ import annotations

import copy
import os
import re
import threading
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pindou_core.canonical import read_json, write_json_atomic
from pindou_core.errors import ConstraintError, InputError
from pindou_core.palette import find_palette
from pindou_core.project.operations import append_event, load_project, update_project
from pindou_core.project.state import transition_project
from pindou_core.quantize.engine import grid_payload_sha256, load_grid
from pindou_core.validation import validate

_SESSION_MUTEXES: dict[str, threading.RLock] = {}
_SESSION_MUTEXES_GUARD = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _mutex(path: str | Path) -> threading.RLock:
    key = str(Path(path).resolve())
    with _SESSION_MUTEXES_GUARD:
        return _SESSION_MUTEXES.setdefault(key, threading.RLock())


def _next_number(directory: Path, pattern: re.Pattern[str]) -> int:
    maximum = 0
    if directory.exists():
        for path in directory.iterdir():
            match = pattern.match(path.name)
            if match:
                maximum = max(maximum, int(match.group(1)))
    return maximum + 1


def _check_point(session: dict[str, Any], x: int, y: int) -> None:
    width = session["dimensions"]["width"]
    height = session["dimensions"]["height"]
    if isinstance(x, bool) or isinstance(y, bool) or not isinstance(x, int) or not isinstance(y, int):
        raise ConstraintError("Studio 坐标必须是整数")
    if not (0 <= x < width and 0 <= y < height):
        raise ConstraintError(f"Studio 坐标越界: ({x}, {y}) / {width}x{height}")


def _point_key(point: dict[str, int]) -> tuple[int, int]:
    return int(point["x"]), int(point["y"])


def _locked_set(session: dict[str, Any]) -> set[tuple[int, int]]:
    return {_point_key(point) for point in session["locked_cells"]}


def _set_locked(session: dict[str, Any], locked: set[tuple[int, int]]) -> None:
    session["locked_cells"] = [{"x": x, "y": y} for x, y in sorted(locked, key=lambda item: (item[1], item[0]))]


def _validate_session(session: dict[str, Any]) -> None:
    validate(session, "studio-session.schema.json", subject="Studio session")
    width = session["dimensions"]["width"]
    height = session["dimensions"]["height"]
    cells = session["cells"]
    if len(cells) != height or any(len(row) != width for row in cells):
        raise ConstraintError("Studio session cells 尺寸与 dimensions 不一致")
    allowed = set(session["allowed_palette_codes"])
    invalid = sorted({cell for row in cells for cell in row if cell is not None and cell not in allowed})
    if invalid:
        raise ConstraintError(f"Studio session 包含未授权色号: {', '.join(invalid)}")
    if session["cursor"] > len(session["history"]):
        raise ConstraintError("Studio session cursor 超出历史长度")
    if session["status"] == "committed" and not session["committed_revision_id"]:
        raise ConstraintError("已提交 Studio session 缺少 committed_revision_id")
    if session["status"] == "open" and session["committed_revision_id"] is not None:
        raise ConstraintError("开放 Studio session 不应有 committed_revision_id")
    seen: set[tuple[int, int]] = set()
    for point in session["locked_cells"]:
        _check_point(session, point["x"], point["y"])
        key = _point_key(point)
        if key in seen:
            raise ConstraintError("Studio session locked_cells 包含重复坐标")
        seen.add(key)


def _save_session(path: str | Path, session: dict[str, Any]) -> None:
    session["updated_at"] = _now()
    _validate_session(session)
    write_json_atomic(str(path), session, overwrite=True)


def load_session(session_path: str | Path) -> dict[str, Any]:
    path = Path(session_path)
    with _mutex(path):
        if not path.exists():
            raise InputError(f"Studio session 不可读: {path}")
        session = read_json(str(path))
        _validate_session(session)
        return session


def _allowed_palette_codes(project: dict[str, Any], grid: dict[str, Any]) -> list[str]:
    palette_ref = grid["palette_ref"]
    palette, digest, _ = find_palette(palette_ref["brand"], palette_ref["palette_id"], palette_ref["version"])
    if digest != palette_ref["payload_sha256"]:
        raise ConstraintError("Studio 色板 hash 与 base grid 不匹配")
    excluded = set(project["palette"].get("excluded_codes", []))
    hard_stock = project["palette"].get("stock_policy") == "hard"
    stock = project["palette"].get("stock", {})
    codes = []
    for color in palette["colors"]:
        code = color["code"]
        if color.get("deprecated") or code in excluded:
            continue
        if hard_stock and (color.get("availability") == "out_of_stock" or stock.get(code, 1) <= 0):
            continue
        codes.append(code)
    if not codes:
        raise ConstraintError("Studio 没有可编辑的项目色板颜色")
    return sorted(codes)


def create_session(
    project_path: str,
    revision_id: str | None = None,
    *,
    actor: str | None = None,
) -> dict[str, Any]:
    root, project = load_project(project_path)
    target_revision = revision_id or project.get("active_revision_id")
    if not target_revision:
        raise ConstraintError("项目尚未生成可供 Studio 编辑的 grid revision")
    grid, grid_hash = load_grid(root, project, target_revision)
    entry = next(item for item in project["revisions"] if item["revision_id"] == target_revision)
    sessions_dir = root / "studio" / "sessions"
    sessions_dir.mkdir(parents=True, exist_ok=True)
    number = _next_number(sessions_dir, re.compile(r"studio-(\d+)\.json$"))
    session_id = f"studio-{number:04d}"
    session_path = sessions_dir / f"{session_id}.json"
    timestamp = _now()
    session: dict[str, Any] = {
        "schema_version": "1.0.0",
        "session_id": session_id,
        "project_id": project["project_id"],
        "base_revision_id": target_revision,
        "base_grid_path": entry["grid_path"],
        "base_grid_payload_sha256": grid_hash,
        "dimensions": copy.deepcopy(grid["dimensions"]),
        "allowed_palette_codes": _allowed_palette_codes(project, grid),
        "cells": copy.deepcopy(grid["cells"]),
        "locked_cells": [],
        "history": [],
        "cursor": 0,
        "status": "open",
        "created_at": timestamp,
        "updated_at": timestamp,
        "committed_revision_id": None,
    }
    _validate_session(session)
    write_json_atomic(str(session_path), session, overwrite=False)
    append_event(
        root,
        {
            "event": "studio_session_created",
            "session_id": session_id,
            "base_revision_id": target_revision,
            "base_grid_payload_sha256": grid_hash,
            "actor": actor,
        },
    )
    return {
        "status": "success",
        "command": "studio session create",
        "artifacts": {"session": session_path.relative_to(root).as_posix()},
        "warnings": [],
        "session_id": session_id,
        "base_revision_id": target_revision,
    }


def list_sessions(project_path: str) -> list[dict[str, Any]]:
    root, project = load_project(project_path)
    sessions_dir = root / "studio" / "sessions"
    results: list[dict[str, Any]] = []
    if not sessions_dir.exists():
        return results
    for path in sorted(sessions_dir.glob("studio-*.json")):
        session = load_session(path)
        if session["project_id"] != project["project_id"]:
            continue
        results.append(
            {
                "session_id": session["session_id"],
                "path": path.relative_to(root).as_posix(),
                "base_revision_id": session["base_revision_id"],
                "status": session["status"],
                "updated_at": session["updated_at"],
                "cursor": session["cursor"],
                "history_length": len(session["history"]),
                "committed_revision_id": session["committed_revision_id"],
            }
        )
    return results


def _operation(
    session: dict[str, Any],
    *,
    kind: str,
    cell_changes: list[dict[str, Any]] | None = None,
    lock_changes: list[dict[str, Any]] | None = None,
    actor: str | None = None,
    label: str | None = None,
) -> dict[str, Any]:
    return {
        "op_id": f"op-{session['cursor'] + 1:04d}",
        "kind": kind,
        "actor": actor,
        "at": _now(),
        "label": label,
        "cell_changes": cell_changes or [],
        "lock_changes": lock_changes or [],
    }


def _apply_operation(session: dict[str, Any], operation: dict[str, Any], *, forward: bool) -> None:
    key = "after" if forward else "before"
    for change in operation["cell_changes"]:
        session["cells"][change["y"]][change["x"]] = change[key]
    locked = _locked_set(session)
    for change in operation["lock_changes"]:
        point = (change["x"], change["y"])
        if change[key]:
            locked.add(point)
        else:
            locked.discard(point)
    _set_locked(session, locked)


def _record(session_path: str | Path, operation: dict[str, Any]) -> dict[str, Any]:
    path = Path(session_path)
    with _mutex(path):
        session = load_session(path)
        if session["status"] != "open":
            raise ConstraintError("已提交的 Studio session 不可继续编辑")
        if not operation["cell_changes"] and not operation["lock_changes"]:
            return session
        locked = _locked_set(session)
        for change in operation["cell_changes"]:
            current = session["cells"][change["y"]][change["x"]]
            if current != change["before"] or (change["x"], change["y"]) in locked:
                raise ConstraintError("Studio session 已被并发修改；请刷新后重试")
        for change in operation["lock_changes"]:
            current = (change["x"], change["y"]) in locked
            if current != change["before"]:
                raise ConstraintError("Studio session 锁定状态已被并发修改；请刷新后重试")
        if session["cursor"] < len(session["history"]):
            session["history"] = session["history"][: session["cursor"]]
        operation["op_id"] = f"op-{len(session['history']) + 1:04d}"
        _apply_operation(session, operation, forward=True)
        session["history"].append(operation)
        session["cursor"] = len(session["history"])
        _save_session(path, session)
        return session


def draw_cell(
    session_path: str | Path,
    x: int,
    y: int,
    code: str,
    *,
    actor: str | None = None,
) -> dict[str, Any]:
    session = load_session(session_path)
    _check_point(session, x, y)
    if code not in set(session["allowed_palette_codes"]):
        raise ConstraintError(f"Studio 色号不在项目可用色板: {code}")
    if (x, y) in _locked_set(session):
        raise ConstraintError(f"Studio cell 已锁定: ({x}, {y})")
    before = session["cells"][y][x]
    operation = _operation(
        session,
        kind="draw",
        actor=actor,
        cell_changes=[] if before == code else [{"x": x, "y": y, "before": before, "after": code}],
    )
    return _record(session_path, operation)


def erase_cell(
    session_path: str | Path,
    x: int,
    y: int,
    *,
    actor: str | None = None,
) -> dict[str, Any]:
    session = load_session(session_path)
    _check_point(session, x, y)
    if (x, y) in _locked_set(session):
        raise ConstraintError(f"Studio cell 已锁定: ({x}, {y})")
    before = session["cells"][y][x]
    operation = _operation(
        session,
        kind="erase",
        actor=actor,
        cell_changes=[] if before is None else [{"x": x, "y": y, "before": before, "after": None}],
    )
    return _record(session_path, operation)


def replace_color(
    session_path: str | Path,
    old_code: str,
    new_code: str,
    *,
    actor: str | None = None,
) -> dict[str, Any]:
    session = load_session(session_path)
    allowed = set(session["allowed_palette_codes"])
    if old_code not in allowed or new_code not in allowed:
        raise ConstraintError("Studio replace 的色号必须都在项目可用色板中")
    locked = _locked_set(session)
    changes = [
        {"x": x, "y": y, "before": old_code, "after": new_code}
        for y, row in enumerate(session["cells"])
        for x, code in enumerate(row)
        if code == old_code and (x, y) not in locked and old_code != new_code
    ]
    return _record(session_path, _operation(session, kind="replace", actor=actor, cell_changes=changes))


def _normalize_points(session: dict[str, Any], points: Iterable[dict[str, int] | tuple[int, int]]) -> list[tuple[int, int]]:
    normalized: set[tuple[int, int]] = set()
    for point in points:
        if isinstance(point, dict):
            x, y = point.get("x"), point.get("y")
        else:
            try:
                x, y = point
            except (TypeError, ValueError) as exc:
                raise ConstraintError("Studio lock point 必须是 {x,y} 或 (x,y)") from exc
        _check_point(session, x, y)
        normalized.add((x, y))
    return sorted(normalized, key=lambda item: (item[1], item[0]))


def _change_locks(
    session_path: str | Path,
    points: Iterable[dict[str, int] | tuple[int, int]],
    *,
    locked: bool,
    actor: str | None,
    label: str | None,
) -> dict[str, Any]:
    session = load_session(session_path)
    current = _locked_set(session)
    changes = [
        {"x": x, "y": y, "before": (x, y) in current, "after": locked}
        for x, y in _normalize_points(session, points)
        if ((x, y) in current) != locked
    ]
    kind = "lock" if locked else "unlock"
    return _record(session_path, _operation(session, kind=kind, actor=actor, label=label, lock_changes=changes))


def lock_cells(
    session_path: str | Path,
    points: Iterable[dict[str, int] | tuple[int, int]],
    *,
    actor: str | None = None,
    label: str | None = None,
) -> dict[str, Any]:
    return _change_locks(session_path, points, locked=True, actor=actor, label=label)


def unlock_cells(
    session_path: str | Path,
    points: Iterable[dict[str, int] | tuple[int, int]],
    *,
    actor: str | None = None,
    label: str | None = None,
) -> dict[str, Any]:
    return _change_locks(session_path, points, locked=False, actor=actor, label=label)


def lock_region(
    session_path: str | Path,
    *,
    rect: dict[str, int] | None = None,
    cells: Iterable[dict[str, int] | tuple[int, int]] | None = None,
    locked: bool = True,
    actor: str | None = None,
    label: str | None = None,
) -> dict[str, Any]:
    session = load_session(session_path)
    if (rect is None) == (cells is None):
        raise ConstraintError("Studio region lock 必须且只能提供 rect 或 cells")
    if rect is not None:
        try:
            x0, y0, x1, y1 = (rect[key] for key in ("x0", "y0", "x1", "y1"))
        except (KeyError, TypeError) as exc:
            raise ConstraintError("Studio rect 需要 x0/y0/x1/y1") from exc
        if not all(isinstance(value, int) and not isinstance(value, bool) for value in (x0, y0, x1, y1)):
            raise ConstraintError("Studio rect 边界必须是整数")
        if not (0 <= x0 < x1 <= session["dimensions"]["width"] and 0 <= y0 < y1 <= session["dimensions"]["height"]):
            raise ConstraintError("Studio rect 越界或为空")
        targets = [(x, y) for y in range(y0, y1) for x in range(x0, x1)]
    else:
        targets = list(cells or [])
    return _change_locks(session_path, targets, locked=locked, actor=actor, label=label)


def undo(session_path: str | Path) -> dict[str, Any]:
    path = Path(session_path)
    with _mutex(path):
        session = load_session(path)
        if session["status"] != "open":
            raise ConstraintError("已提交的 Studio session 不可 undo")
        if session["cursor"] == 0:
            return session
        operation = session["history"][session["cursor"] - 1]
        _apply_operation(session, operation, forward=False)
        session["cursor"] -= 1
        _save_session(path, session)
        return session


def redo(session_path: str | Path) -> dict[str, Any]:
    path = Path(session_path)
    with _mutex(path):
        session = load_session(path)
        if session["status"] != "open":
            raise ConstraintError("已提交的 Studio session 不可 redo")
        if session["cursor"] >= len(session["history"]):
            return session
        operation = session["history"][session["cursor"]]
        _apply_operation(session, operation, forward=True)
        session["cursor"] += 1
        _save_session(path, session)
        return session


def _next_revision_number(root: Path, project: dict[str, Any]) -> int:
    maximum = 0
    for item in project["revisions"]:
        match = re.fullmatch(r"rev-(\d+)", item["revision_id"])
        if match:
            maximum = max(maximum, int(match.group(1)))
    revisions_dir = root / "revisions"
    if revisions_dir.exists():
        for path in revisions_dir.iterdir():
            match = re.fullmatch(r"rev-(\d+)", path.name)
            if match:
                maximum = max(maximum, int(match.group(1)))
    return maximum + 1


def _recover_committed_session(
    root: Path,
    project: dict[str, Any],
    session_path: Path,
    session: dict[str, Any],
) -> str | None:
    for entry in reversed(project["revisions"]):
        if entry.get("parent_revision_id") != session["base_revision_id"]:
            continue
        grid, _ = load_grid(root, project, entry["revision_id"])
        if grid["provenance"]["algorithm_id"] == "studio-manual-edit-v1" and grid["cells"] == session["cells"]:
            session["status"] = "committed"
            session["committed_revision_id"] = entry["revision_id"]
            _save_session(session_path, session)
            return entry["revision_id"]
    return None


def commit_session(
    project_path: str,
    session_path: str | Path,
    *,
    actor: str | None = None,
) -> dict[str, Any]:
    path = Path(session_path)
    with _mutex(path):
        session = load_session(path)
        root, project = load_project(project_path)
        try:
            session_relative = path.resolve().relative_to(root.resolve()).as_posix()
        except ValueError as exc:
            raise ConstraintError("Studio session 必须位于项目目录内") from exc
        if session["project_id"] != project["project_id"]:
            raise ConstraintError("Studio session 与项目不匹配")
        if session["status"] == "committed":
            return {
                "status": "success",
                "command": "studio commit",
                "artifacts": {"session": session_relative},
                "warnings": ["Studio session 已提交；未重复创建 revision"],
                "revision_id": session["committed_revision_id"],
            }
        if project.get("active_revision_id") != session["base_revision_id"]:
            recovered = _recover_committed_session(root, project, path, session)
            if recovered:
                return {
                    "status": "success",
                    "command": "studio commit",
                    "artifacts": {"session": session_relative},
                    "warnings": ["从已写入的 Studio revision 恢复 session 提交状态"],
                    "revision_id": recovered,
                }
            raise ConstraintError("项目活动 revision 已变化；请新建 Studio session，避免覆盖并发修改")
        base_grid, base_hash = load_grid(root, project, session["base_revision_id"])
        if base_hash != session["base_grid_payload_sha256"]:
            raise ConstraintError("Studio base grid hash 已变化")
        number = _next_revision_number(root, project)
        revision_id = f"rev-{number:04d}"
        grid = copy.deepcopy(base_grid)
        grid["grid_id"] = f"grid-{number:04d}"
        grid["revision_id"] = revision_id
        grid["parent_revision_id"] = session["base_revision_id"]
        grid["cells"] = copy.deepcopy(session["cells"])
        grid["provenance"]["algorithm_id"] = "studio-manual-edit-v1"
        validate(grid, "grid.schema.json", subject="Studio committed grid")
        payload_hash = grid_payload_sha256(grid)
        grid_path = root / f"revisions/{revision_id}/grid.json"
        write_json_atomic(str(grid_path), grid, overwrite=False)
        project["active_revision_id"] = revision_id
        project["revisions"].append(
            {
                "revision_id": revision_id,
                "parent_revision_id": session["base_revision_id"],
                "grid_path": grid_path.relative_to(root).as_posix(),
                "grid_payload_sha256": payload_hash,
            }
        )
        project["artifacts"]["active_grid"] = grid_path.relative_to(root).as_posix()
        project["artifacts"]["active_quality_report"] = None
        project["active_approval"] = None
        transition = transition_project(
            project,
            "palette_locked",
            allowed_from={"palette_locked", "reviewed", "approved", "exported"},
            reason="studio_manual_edit_committed",
        )
        update_project(root, project)
        append_event(
            root,
            {
                "event": "studio_committed",
                "session_id": session["session_id"],
                "revision_id": revision_id,
                "parent_revision_id": session["base_revision_id"],
                "grid_payload_sha256": payload_hash,
                "operation_count": session["cursor"],
                "actor": actor or os.environ.get("USERNAME") or os.environ.get("USER") or "pindou-studio",
                **transition,
            },
        )
        session["status"] = "committed"
        session["committed_revision_id"] = revision_id
        _save_session(path, session)
        return {
            "status": "success",
            "command": "studio commit",
            "artifacts": {
                "session": session_relative,
                "grid": grid_path.relative_to(root).as_posix(),
            },
            "warnings": ["新 revision 尚未 analyze/approve，不能直接正式导出"],
            "revision_id": revision_id,
            "grid_payload_sha256": payload_hash,
        }
