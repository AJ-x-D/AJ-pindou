from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from pindou_core.candidates.service import _load_candidate_set, _save_candidate_set
from pindou_core.canonical import file_sha256, read_json, write_json_atomic
from pindou_core.errors import ConstraintError, InputError
from pindou_core.project.operations import append_event, load_project, update_project
from pindou_core.project.state import transition_project
from pindou_core.validation import validate

_PRIORITY_WEIGHT = {"low": 2.0, "medium": 4.0, "high": 6.0, "critical": 8.0}


def _selected_candidate(candidate_set: dict[str, Any], project: dict[str, Any]) -> dict[str, Any]:
    candidate_id = project.get("selected_candidate_id")
    if not candidate_id:
        raise ConstraintError("请先执行 candidate select，再登记 feature map")
    candidate = next((item for item in candidate_set["candidates"] if item["candidate_id"] == candidate_id), None)
    if candidate is None:
        raise ConstraintError("项目选择的 candidate 不在活动 candidate set 中")
    return candidate


def _check_feature_map(payload: dict[str, Any], candidate_id: str) -> None:
    validate(payload, "feature-map.schema.json", subject="feature map")
    if payload["candidate_id"] != candidate_id:
        raise ConstraintError("feature map 的 candidate_id 与项目选择不一致")
    feature_ids = [item["feature_id"] for item in payload["features"]]
    if len(feature_ids) != len(set(feature_ids)):
        raise ConstraintError("feature map 的 feature_id 必须唯一")


def attach_feature_map(project_path: str, source_file: str) -> dict[str, Any]:
    root, project = load_project(project_path)
    if project["state"] not in {"candidate_selected", "features_confirmed"}:
        raise ConstraintError(f"当前状态不能登记 feature map: {project['state']}")
    candidate_set_path, candidate_set, _ = _load_candidate_set(root, project)
    candidate = _selected_candidate(candidate_set, project)
    source = Path(source_file)
    if not source.exists():
        raise InputError(f"feature map 不可读: {source}")
    payload = read_json(str(source))
    _check_feature_map(payload, candidate["candidate_id"])
    target = root / "candidates" / f"{candidate['candidate_id']}-feature-map.json"
    write_json_atomic(str(target), payload, overwrite=True)
    relative = target.relative_to(root).as_posix()
    digest = file_sha256(str(target))
    candidate["feature_map"] = {"path": relative, "sha256": digest}
    candidate_set_hash = _save_candidate_set(root, project, candidate_set_path, candidate_set)
    project["artifacts"]["active_feature_map"] = relative
    update_project(root, project)
    append_event(
        root,
        {
            "event": "feature_map_attached",
            "candidate_id": candidate["candidate_id"],
            "feature_map": relative,
            "feature_map_sha256": digest,
            "candidate_set_payload_sha256": candidate_set_hash,
        },
    )
    return {
        "status": "success",
        "command": "features attach",
        "artifacts": {"feature_map": relative},
        "warnings": ["feature map 尚未确认；只有 user_confirmed=true 的特征会在 grid fit 时转成保护区"],
        "candidate_id": candidate["candidate_id"],
        "feature_count": len(payload["features"]),
    }


def confirm_features(
    project_path: str,
    *,
    feature_ids: list[str] | None = None,
    confirm_all: bool = False,
    confirmed_by: str = "user",
) -> dict[str, Any]:
    root, project = load_project(project_path)
    candidate_set_path, candidate_set, _ = _load_candidate_set(root, project)
    candidate = _selected_candidate(candidate_set, project)
    reference = candidate.get("feature_map")
    if reference is None:
        raise ConstraintError("所选 candidate 尚未登记 feature map")
    path = root / reference["path"]
    if not path.exists() or file_sha256(str(path)) != reference["sha256"]:
        raise ConstraintError("feature map 文件缺失或 hash 不匹配")
    payload = read_json(str(path))
    _check_feature_map(payload, candidate["candidate_id"])
    requested = set(feature_ids or [])
    known = {item["feature_id"] for item in payload["features"]}
    unknown = requested - known
    if unknown:
        raise InputError(f"feature map 中不存在: {', '.join(sorted(unknown))}")
    if not confirm_all and not requested:
        raise ConstraintError("features confirm 必须指定 --all 或至少一个 --feature")
    for feature in payload["features"]:
        if confirm_all or feature["feature_id"] in requested:
            feature["user_confirmed"] = True
    confirmed = [item["feature_id"] for item in payload["features"] if item["user_confirmed"]]
    if not confirmed:
        raise ConstraintError("没有已确认特征，拒绝进入 features_confirmed")
    write_json_atomic(str(path), payload, overwrite=True)
    digest = file_sha256(str(path))
    candidate["feature_map"] = {"path": reference["path"], "sha256": digest}
    candidate_set_hash = _save_candidate_set(root, project, candidate_set_path, candidate_set)
    transition = transition_project(
        project,
        "features_confirmed",
        allowed_from={"candidate_selected", "features_confirmed"},
        reason="user_confirmed_feature_map",
    )
    update_project(root, project)
    append_event(
        root,
        {
            "event": "features_confirmed",
            "candidate_id": candidate["candidate_id"],
            "feature_ids": confirmed,
            "confirmed_by": confirmed_by,
            "feature_map_sha256": digest,
            "candidate_set_payload_sha256": candidate_set_hash,
            **transition,
        },
    )
    return {
        "status": "success",
        "command": "features confirm",
        "artifacts": {"feature_map": reference["path"]},
        "warnings": ["确认表示这些区域应被保护，不代表最终特征存活率已经通过"],
        "candidate_id": candidate["candidate_id"],
        "confirmed_features": confirmed,
    }


def _grid_coordinate(value: float, size: int) -> int:
    return max(0, min(size - 1, round(float(value) * (size - 1))))


def materialize_confirmed_feature_regions(
    root: Path,
    project: dict[str, Any],
    *,
    source_grid_payload_sha256: str,
    width: int,
    height: int,
) -> str | None:
    relative = project["artifacts"].get("active_feature_map")
    if not relative:
        return None
    path = root / relative
    if not path.exists():
        raise InputError(f"活动 feature map 缺失: {path}")
    payload = read_json(str(path))
    _check_feature_map(payload, str(project.get("selected_candidate_id")))
    regions = []
    for feature in payload["features"]:
        if not feature["user_confirmed"]:
            continue
        coordinates = feature["geometry"]["coordinates"]
        xs = [_grid_coordinate(point[0], width) for point in coordinates]
        ys = [_grid_coordinate(point[1], height) for point in coordinates]
        safe_id = re.sub(r"[^a-zA-Z0-9_-]+", "-", feature["feature_id"]).strip("-") or "feature"
        regions.append(
            {
                "region_id": f"feature-{safe_id}",
                "label": f"feature: {feature['label']}",
                "geometry": {"type": "rect", "x0": min(xs), "y0": min(ys), "x1": max(xs), "y1": max(ys)},
                "rules": {
                    "weight": _PRIORITY_WEIGHT[feature["priority"]],
                    "allow_cleanup": False,
                    "preserve_palette_codes": [],
                },
            }
        )
    if not regions:
        return None
    protected = {
        "schema_version": "1.0.0",
        "grid_revision_id": None,
        "source_grid_payload_sha256": source_grid_payload_sha256,
        "regions": regions,
    }
    validate(protected, "protected-regions.schema.json", subject="feature-map protected regions")
    target = root / "regions" / "feature-map-protected-regions.json"
    write_json_atomic(str(target), protected, overwrite=True)
    protected_relative = target.relative_to(root).as_posix()
    project["artifacts"]["active_protected_regions"] = protected_relative
    append_event(
        root,
        {
            "event": "feature_regions_materialized",
            "feature_map": relative,
            "protected_regions": protected_relative,
            "region_count": len(regions),
            "source_grid_payload_sha256": source_grid_payload_sha256,
        },
    )
    return protected_relative
