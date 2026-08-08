from __future__ import annotations

import copy
import re
import shutil
from pathlib import Path
from typing import Any

from pindou_core.board import check_dimensions, load_board_profile
from pindou_core.canonical import (
    canonical_sha256,
    file_sha256,
    read_json,
    write_json_atomic,
)
from pindou_core.errors import ConstraintError, InputError
from pindou_core.validation import validate


def _defaults(raw: dict[str, Any]) -> dict[str, Any]:
    spec = copy.deepcopy(raw)
    spec.setdefault("schema_version", "1.0.0")
    spec.setdefault("input", {})
    spec["input"].setdefault("type", "photo")
    spec["input"].setdefault("sampling_mode", "discrete-majority" if spec["input"]["type"] == "pixel-art" else "continuous-dominant")
    spec.setdefault("design", {})
    spec["design"].setdefault("mode", "original")
    spec["design"].setdefault("style", None)
    spec["design"].setdefault("preserve_features", [])
    spec["design"].setdefault("background", {})
    background = spec["design"]["background"]
    background.setdefault("mode", "keep")
    background.setdefault("display_color_srgb", "#FFFFFF")
    background.setdefault("source_color_srgb", None)
    background.setdefault("auto_border", False)
    background.setdefault("delta_e_tolerance", 5.0)
    spec.setdefault("board", {})
    board = spec["board"]
    board.setdefault("profile_id", "square-29")
    board.setdefault("profile_version", "1.0.0")
    board.setdefault("tiles_x", 1)
    board.setdefault("tiles_y", 1)
    spec.setdefault("palette", {})
    palette = spec["palette"]
    palette.setdefault("brand", "test")
    palette.setdefault("palette_id", "221-test")
    palette.setdefault("palette_version", "1.0.0")
    palette.setdefault("max_colors", None)
    palette.setdefault("required_assignments", [])
    palette.setdefault("excluded_codes", [])
    palette.setdefault("preferred_codes", [])
    palette.setdefault("stock_policy", "advisory")
    palette.setdefault("stock", {})
    spec.setdefault("quantization", {})
    spec["quantization"].setdefault("metric", "ciede2000")
    spec["quantization"].setdefault("protected_weight", 4.0)
    spec["quantization"].setdefault("dithering", "off")
    spec.setdefault("manufacturing", {})
    spec["manufacturing"].setdefault("connectivity", "warn")
    spec["manufacturing"].setdefault("small_regions", "warn")
    spec["manufacturing"].setdefault("spare_rate", 0.05)
    spec.setdefault("export", {})
    spec["export"].setdefault("default_formats", ["svg", "png", "bom"])
    if "grid_w" not in board:
        board["grid_w"] = 29 * board["tiles_x"]
    if "grid_h" not in board:
        board["grid_h"] = 29 * board["tiles_y"]
    return spec


def normalize_spec(raw: dict[str, Any]) -> dict[str, Any]:
    spec = _defaults(raw)
    validate(spec, "spec.schema.json", subject="spec")
    profile, _, _ = load_board_profile(spec["board"]["profile_id"], spec["board"]["profile_version"])
    check_dimensions(spec, profile)
    return spec


def _project_view(spec: dict[str, Any]) -> dict[str, Any]:
    return {
        "input": {"type": spec["input"]["type"], "path": None, "sha256": None},
        "design": copy.deepcopy(spec["design"]),
        "board": copy.deepcopy(spec["board"]),
        "palette": {
            "brand": spec["palette"]["brand"],
            "palette_id": spec["palette"]["palette_id"],
            "palette_version": spec["palette"]["palette_version"],
            "palette_payload_sha256": None,
            "max_colors": spec["palette"]["max_colors"],
            "required_assignments": copy.deepcopy(spec["palette"]["required_assignments"]),
            "excluded_codes": copy.deepcopy(spec["palette"]["excluded_codes"]),
            "preferred_codes": copy.deepcopy(spec["palette"]["preferred_codes"]),
            "stock_policy": spec["palette"]["stock_policy"],
            "stock": copy.deepcopy(spec["palette"]["stock"]),
        },
        "quantization": copy.deepcopy(spec["quantization"]),
        "manufacturing": copy.deepcopy(spec["manufacturing"]),
    }


def _next_number(directory: Path, prefix: str, suffix: str) -> int:
    maximum = 0
    pattern = re.compile(re.escape(prefix) + r"(\d+)" + re.escape(suffix) + r"$")
    if directory.exists():
        for path in directory.iterdir():
            match = pattern.match(path.name)
            if match:
                maximum = max(maximum, int(match.group(1)))
    return maximum + 1


def init_project(spec_path: str, output_path: str) -> dict[str, Any]:
    source = Path(spec_path)
    target = Path(output_path)
    if not source.exists():
        raise InputError(f"spec 不可读: {source}")
    raw = read_json(str(source))
    spec = normalize_spec(raw)
    project_json = target / "project.json"
    if project_json.exists():
        raise ConstraintError(f"项目已存在，不覆盖: {project_json}")
    for relative in ("inputs/spec.original.json", "specs/spec-0001.json", "events/project-events.jsonl"):
        if (target / relative).exists():
            raise ConstraintError(f"项目产物已存在，不覆盖: {target / relative}")
    target.mkdir(parents=True, exist_ok=True)
    for directory in ("inputs", "specs", "candidates", "intermediates", "regions", "events", "revisions", "exports"):
        (target / directory).mkdir(exist_ok=True)
    write_json_atomic(str(target / "inputs/spec.original.json"), raw, overwrite=False)
    spec_path_out = target / "specs/spec-0001.json"
    write_json_atomic(str(spec_path_out), spec, overwrite=False)
    _, profile_hash, _ = load_board_profile(spec["board"]["profile_id"], spec["board"]["profile_version"])
    project: dict[str, Any] = {
        "schema_version": "1.0.0",
        "project_id": spec["project_slug"],
        "state": "spec_locked",
        "active_spec_revision_id": "spec-0001",
        "spec_revisions": [{"spec_revision_id": "spec-0001", "path": "specs/spec-0001.json", "spec_payload_sha256": canonical_sha256(spec)}],
        **_project_view(spec),
        "active_revision_id": None,
        "revisions": [],
        "artifacts": {
            "source": None,
            "candidate_contact_sheet": None,
            "active_source_grid": None,
            "active_source_grid_meta": None,
            "active_protected_regions": None,
            "active_grid": None,
            "active_quality_report": None,
            "event_log": "events/project-events.jsonl",
            "exports_by_revision": {},
        },
        "board_profile_payload_sha256": profile_hash,
    }
    validate(project, "project.schema.json", subject="project")
    write_json_atomic(str(project_json), project, overwrite=False)
    (target / "events/project-events.jsonl").write_text(
        '{"event":"project_initialized","from_state":"draft","to_state":"spec_locked","state_transition_reason":"project_init_validated_spec","spec_revision_id":"spec-0001"}\n',
        encoding="utf-8",
    )
    return project


def load_project(project_path: str) -> tuple[Path, dict[str, Any]]:
    root = Path(project_path)
    path = root / "project.json"
    if not path.exists():
        raise InputError(f"project.json 不可读: {path}")
    project = read_json(str(path))
    validate(project, "project.schema.json", subject="project")
    return root, project


def load_active_spec(root: Path, project: dict[str, Any]) -> dict[str, Any]:
    revision = next((item for item in project["spec_revisions"] if item["spec_revision_id"] == project["active_spec_revision_id"]), None)
    if revision is None:
        raise ConstraintError("project 缺少活动 spec revision")
    path = root / revision["path"]
    if not path.exists():
        raise InputError(f"活动 spec 不可读: {path}")
    spec = read_json(str(path))
    if canonical_sha256(spec) != revision["spec_payload_sha256"]:
        raise ConstraintError("活动 spec payload hash 不匹配")
    return spec


def update_project(root: Path, project: dict[str, Any]) -> None:
    validate(project, "project.schema.json", subject="project")
    write_json_atomic(str(root / "project.json"), project, overwrite=True)


def append_event(root: Path, event: dict[str, Any]) -> None:
    import json

    path = root / "events/project-events.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")


def copy_input_into_project(root: Path, input_path: str) -> tuple[str, str]:
    source = Path(input_path)
    if not source.exists():
        raise InputError(f"输入图片不可读: {source}")
    digest = file_sha256(str(source))
    existing = None
    for candidate in sorted((root / "inputs").glob("source*")):
        if candidate.is_file() and file_sha256(str(candidate)) == digest:
            existing = candidate
            break
    if existing is not None:
        return existing.relative_to(root).as_posix(), digest
    suffix = source.suffix.lower() or ".bin"
    number = _next_number(root / "inputs", "source-", suffix)
    target = root / (f"inputs/source{suffix}" if number == 1 else f"inputs/source-{number}{suffix}")
    shutil.copy2(source, target)
    return target.relative_to(root).as_posix(), digest
