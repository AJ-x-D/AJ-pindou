from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from pindou_core.canonical import read_json, write_json_atomic
from pindou_core.errors import ConstraintError, InputError
from pindou_core.grid.fit import load_source_grid
from pindou_core.project.operations import append_event, load_project, update_project
from pindou_core.validation import validate


def _check_regions(payload: dict[str, Any], width: int, height: int) -> None:
    validate(payload, "protected-regions.schema.json", subject="protected-regions")
    ids: set[str] = set()
    for region in payload["regions"]:
        region_id = region["region_id"]
        if region_id in ids:
            raise ConstraintError(f"保护区 id 重复: {region_id}")
        ids.add(region_id)
        geometry = region["geometry"]
        if geometry["x0"] > geometry["x1"] or geometry["y0"] > geometry["y1"]:
            raise ConstraintError(f"保护区坐标反向: {region_id}")
        if geometry["x1"] >= width or geometry["y1"] >= height:
            raise ConstraintError(f"保护区越界: {region_id}")


def attach_regions(project_path: str, source_file: str) -> dict[str, Any]:
    root, project = load_project(project_path)
    arrays, meta = load_source_grid(root, project)
    source = Path(source_file)
    if not source.exists():
        raise InputError(f"保护区文件不可读: {source}")
    payload = read_json(str(source))
    payload.setdefault("source_grid_payload_sha256", meta["source_grid_payload_sha256"])
    if payload.get("grid_revision_id") is not None and payload["grid_revision_id"] != project.get("active_revision_id"):
        raise ConstraintError("保护区绑定的 grid revision 不是项目活动 revision")
    if payload.get("source_grid_payload_sha256") != meta["source_grid_payload_sha256"]:
        raise ConstraintError("保护区绑定的 source-grid hash 不匹配")
    _check_regions(payload, int(arrays["active_mask"].shape[1]), int(arrays["active_mask"].shape[0]))
    existing = sorted((root / "regions").glob("protected-regions-*.json"))
    number = len(existing) + 1
    target = root / f"regions/protected-regions-{number:04d}.json"
    write_json_atomic(str(target), payload, overwrite=False)
    relative = target.relative_to(root).as_posix()
    project["artifacts"]["active_protected_regions"] = relative
    update_project(root, project)
    append_event(root, {"event": "regions_attached", "path": relative, "source_grid_payload_sha256": meta["source_grid_payload_sha256"]})
    return {"status": "success", "command": "regions attach", "artifacts": {"protected_regions": relative}, "warnings": []}


def load_regions(root: Path, project: dict[str, Any], width: int, height: int) -> dict[str, Any]:
    relative = project["artifacts"].get("active_protected_regions")
    if not relative:
        return {"schema_version": "1.0.0", "grid_revision_id": None, "source_grid_payload_sha256": None, "regions": []}
    path = root / relative
    if not path.exists():
        raise InputError(f"活动保护区文件缺失: {path}")
    payload = read_json(str(path))
    _check_regions(payload, width, height)
    _, meta = load_source_grid(root, project)
    if payload.get("source_grid_payload_sha256") != meta["source_grid_payload_sha256"]:
        raise ConstraintError("活动保护区与 source-grid hash 不匹配")
    return payload


def region_masks(payload: dict[str, Any], width: int, height: int) -> dict[str, np.ndarray]:
    masks: dict[str, np.ndarray] = {}
    for region in payload.get("regions", []):
        geometry = region["geometry"]
        mask = np.zeros((height, width), dtype=bool)
        mask[geometry["y0"]:geometry["y1"] + 1, geometry["x0"]:geometry["x1"] + 1] = True
        masks[region["region_id"]] = mask
    return masks
