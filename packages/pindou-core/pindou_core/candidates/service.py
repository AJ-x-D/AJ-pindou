from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageOps

from pindou_core.candidates.qc import build_grid_proxy_and_qc
from pindou_core.canonical import (
    canonical_sha256,
    file_sha256,
    read_json,
    write_json_atomic,
)
from pindou_core.errors import ConstraintError, InputError
from pindou_core.palette import find_palette
from pindou_core.project.operations import (
    append_event,
    copy_input_into_project,
    load_active_spec,
    load_project,
    update_project,
)
from pindou_core.project.state import transition_project
from pindou_core.style import load_style_pack
from pindou_core.validation import validate


def _inside_project(root: Path, relative: str) -> Path:
    candidate = (root / relative).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError as exc:
        raise ConstraintError(f"候选产物路径越出项目目录: {relative}") from exc
    return candidate


def _active_candidate_ref(project: dict[str, Any]) -> dict[str, str]:
    active = project.get("active_candidate_set_id")
    if not active:
        raise ConstraintError("项目没有活动 candidate set")
    reference = next((item for item in project.get("candidate_sets", []) if item["candidate_set_id"] == active), None)
    if reference is None:
        raise ConstraintError("活动 candidate set 索引缺失")
    return reference


def _load_candidate_set(root: Path, project: dict[str, Any]) -> tuple[Path, dict[str, Any], dict[str, str]]:
    reference = _active_candidate_ref(project)
    path = _inside_project(root, reference["path"])
    if not path.exists():
        raise InputError(f"candidate set 不可读: {path}")
    payload = read_json(str(path))
    validate(payload, "candidate-set.schema.json", subject="candidate set")
    if canonical_sha256(payload) != reference["payload_sha256"]:
        raise ConstraintError("candidate set payload hash 不匹配")
    return path, payload, reference


def _save_candidate_set(root: Path, project: dict[str, Any], path: Path, payload: dict[str, Any]) -> str:
    validate(payload, "candidate-set.schema.json", subject="candidate set")
    write_json_atomic(str(path), payload, overwrite=True)
    digest = canonical_sha256(payload)
    reference = next(
        (item for item in project.setdefault("candidate_sets", []) if item["candidate_set_id"] == payload["candidate_set_id"]),
        None,
    )
    record = {
        "candidate_set_id": payload["candidate_set_id"],
        "path": path.relative_to(root).as_posix(),
        "payload_sha256": digest,
    }
    if reference is None:
        project["candidate_sets"].append(record)
    else:
        reference.update(record)
    return digest


def _read_image(path: Path) -> tuple[Image.Image, str]:
    try:
        with Image.open(path) as opened:
            source_format = opened.format
            image = ImageOps.exif_transpose(opened)
            image.load()
    except Exception as exc:
        raise InputError(f"候选图片不可读: {path}") from exc
    mime = Image.MIME.get(source_format or "") or f"image/{(source_format or 'unknown').lower()}"
    return image, mime


def _style_is_locked_to(configured: Any, style_id: str, style_version: str) -> bool:
    if configured is None:
        return True
    if isinstance(configured, str):
        return configured in {style_id, f"{style_id}@{style_version}"}
    if isinstance(configured, dict):
        return configured.get("style_id") == style_id and configured.get("version") == style_version
    return False


def _render_contact_sheet(root: Path, candidate_set: dict[str, Any]) -> tuple[str, str]:
    panel_w, panel_h = 300, 300
    panels: list[tuple[str, Path]] = []
    if candidate_set["source"] is not None:
        panels.append(("original source", _inside_project(root, candidate_set["source"]["path"])))
    for candidate in candidate_set["candidates"]:
        style = candidate["style_ref"]["style_id"]
        panels.append((f"{candidate['candidate_id']} / {style}", _inside_project(root, candidate["path"])))
        proxy = candidate["proxies"]["grid_preview"]
        if proxy is not None:
            panels.append((f"{proxy['grid_w']}x{proxy['grid_h']} style-budget proxy", _inside_project(root, proxy["path"])))
        palette_proxy = candidate["proxies"]["palette_preview"]
        if palette_proxy is not None:
            ref = palette_proxy["palette_ref"]
            panels.append((f"{ref['brand']} palette proxy (approx.)", _inside_project(root, palette_proxy["path"])))
    columns = 3
    rows = (len(panels) + columns - 1) // columns
    sheet = Image.new("RGB", (columns * panel_w, max(1, rows) * panel_h), "white")
    draw = ImageDraw.Draw(sheet)
    for index, (label, path) in enumerate(panels):
        image, _ = _read_image(path)
        thumb = ImageOps.contain(image.convert("RGB"), (panel_w - 24, panel_h - 52), method=Image.Resampling.LANCZOS)
        left = (index % columns) * panel_w + (panel_w - thumb.width) // 2
        top = (index // columns) * panel_h + 34
        sheet.paste(thumb, (left, top))
        draw.text(((index % columns) * panel_w + 10, (index // columns) * panel_h + 10), label, fill="black")
    path = root / "candidates" / f"{candidate_set['candidate_set_id']}-contact-sheet.png"
    sheet.save(path, format="PNG", optimize=False)
    return path.relative_to(root).as_posix(), file_sha256(str(path))


def register_candidate(
    project_path: str,
    input_path: str,
    *,
    style_id: str,
    style_version: str = "1.0.0",
    source_path: str | None = None,
    label: str | None = None,
    provider: str = "local-file",
    provider_job: dict[str, Any] | None = None,
    provider_job_manifest: str | None = None,
) -> dict[str, Any]:
    root, project = load_project(project_path)
    external_provider = provider not in {"local-file", "mock"}
    if external_provider and provider_job is None:
        raise ConstraintError("外部 Provider 候选必须携带结构化 provider job")
    if external_provider and not provider_job_manifest:
        raise ConstraintError("外部 Provider 候选必须携带项目内 job manifest")
    if provider_job is not None:
        required_job_fields = {
            "provider", "provider_version", "model", "model_version", "attempt", "parameters_sha256", "cost"
        }
        allowed_job_fields = required_job_fields | {
            "request_id", "output_index", "billing_status", "job_manifest"
        }
        missing = required_job_fields - set(provider_job)
        unknown = set(provider_job) - allowed_job_fields
        if missing or unknown:
            raise ConstraintError(
                f"provider job 字段不合法；missing={sorted(missing)} unknown={sorted(unknown)}"
            )
    spec = load_active_spec(root, project)
    style_pack, style_hash, style_path = load_style_pack(style_id, style_version)
    configured_style = spec["design"].get("style")
    if not _style_is_locked_to(configured_style, style_id, style_version):
        raise ConstraintError("候选 style 与活动 spec 中锁定的 style ref 不一致")
    source = Path(input_path)
    if not source.exists():
        raise InputError(f"候选图片不可读: {source}")
    image, mime = _read_image(source)

    project.setdefault("candidate_sets", [])
    project.setdefault("active_candidate_set_id", None)
    project.setdefault("selected_candidate_id", None)
    project.setdefault("active_approval", None)
    if project["state"] == "spec_locked":
        number = len(project["candidate_sets"]) + 1
        candidate_set_id = f"candidate-set-{number:04d}"
        candidate_set_path = root / "candidates" / f"{candidate_set_id}.json"
        spec_hash = next(
            item["spec_payload_sha256"]
            for item in project["spec_revisions"]
            if item["spec_revision_id"] == project["active_spec_revision_id"]
        )
        candidate_set = {
            "schema_version": "1.0.0",
            "candidate_set_id": candidate_set_id,
            "project_id": project["project_id"],
            "spec_revision_id": project["active_spec_revision_id"],
            "spec_payload_sha256": spec_hash,
            "source": None,
            "status": "ready",
            "candidates": [],
            "contact_sheet": None,
            "selection": None,
        }
        project["active_candidate_set_id"] = candidate_set_id
    elif project["state"] == "candidates_ready":
        candidate_set_path, candidate_set, _ = _load_candidate_set(root, project)
    else:
        raise ConstraintError(f"当前状态不能登记候选: {project['state']}")

    if source_path:
        source_relative, source_hash = copy_input_into_project(root, source_path)
        source_record = {"path": source_relative, "sha256": source_hash}
        if candidate_set["source"] not in (None, source_record):
            raise ConstraintError("同一 candidate set 已锁定另一张原始图片")
        candidate_set["source"] = source_record
        project["artifacts"]["source"] = source_relative
    elif candidate_set["source"] is None and project["artifacts"].get("source"):
        existing_source = project["artifacts"]["source"]
        candidate_set["source"] = {"path": existing_source, "sha256": file_sha256(str(_inside_project(root, existing_source)))}

    candidate_number = len(candidate_set["candidates"]) + 1
    candidate_id = f"candidate-{candidate_number:04d}"
    suffix = source.suffix.lower() or ".img"
    target = root / "candidates" / f"{candidate_id}{suffix}"
    if target.exists():
        raise ConstraintError(f"候选产物已存在，不覆盖: {target}")
    shutil.copy2(source, target)
    digest = file_sha256(str(target))
    proxy_path = root / "candidates" / f"{candidate_id}-grid-proxy.png"
    palette_proxy_path = root / "candidates" / f"{candidate_id}-palette-proxy.png"
    quality_path = root / "candidates" / f"{candidate_id}-quality.json"
    palette_spec = spec["palette"]
    palette, palette_hash, _ = find_palette(
        palette_spec["brand"],
        palette_spec["palette_id"],
        palette_spec["palette_version"],
    )
    proxy, palette_proxy, quality = build_grid_proxy_and_qc(
        target,
        candidate_id=candidate_id,
        candidate_sha256=digest,
        proxy_path=proxy_path,
        palette_proxy_path=palette_proxy_path,
        quality_path=quality_path,
        grid_w=int(spec["board"]["grid_w"]),
        grid_h=int(spec["board"]["grid_h"]),
        color_budget=min(int(style_pack["visual"]["color_budget"]), int(spec["palette"].get("max_colors") or 64)),
        background_hex=spec["design"]["background"]["display_color_srgb"],
        palette=palette,
        palette_payload_sha256=palette_hash,
        excluded_codes=set(palette_spec["excluded_codes"]),
        max_colors=palette_spec.get("max_colors"),
    )
    proxy["path"] = proxy_path.relative_to(root).as_posix()
    palette_proxy["path"] = palette_proxy_path.relative_to(root).as_posix()
    quality["path"] = quality_path.relative_to(root).as_posix()
    if provider_job is None:
        provider_job = {
            "provider": provider,
            "provider_version": "1",
            "model": None,
            "model_version": None,
            "attempt": 1,
            "parameters_sha256": canonical_sha256(
                {"provider": provider, "style_id": style_id, "style_version": style_version}
            ),
            "request_id": None,
            "output_index": None,
            "billing_status": "not-billed",
            "job_manifest": None,
            "cost": {"currency": None, "amount": 0},
        }
    else:
        provider_job = dict(provider_job)
        if provider_job.get("provider") != provider:
            raise ConstraintError("provider job 与登记 Provider 不一致")
        if provider_job_manifest:
            manifest_input = Path(provider_job_manifest)
            manifest_path = manifest_input.resolve() if manifest_input.is_absolute() else _inside_project(root, provider_job_manifest)
            try:
                manifest_relative = manifest_path.relative_to(root.resolve()).as_posix()
            except ValueError as exc:
                raise ConstraintError("provider job manifest 必须位于项目目录内") from exc
            if not manifest_path.is_file():
                raise InputError(f"provider job manifest 不可读: {manifest_path}")
            provider_job["job_manifest"] = {
                "path": manifest_relative,
                "sha256": file_sha256(str(manifest_path)),
            }
        provider_job.setdefault("request_id", None)
        provider_job.setdefault("output_index", None)
        provider_job.setdefault("billing_status", "unknown" if external_provider else "not-billed")
        provider_job.setdefault("job_manifest", None)

    candidate_set["candidates"].append(
        {
            "candidate_id": candidate_id,
            "label": label or style_pack["display_name"]["zh"],
            "path": target.relative_to(root).as_posix(),
            "sha256": digest,
            "mime_type": mime,
            "dimensions": {"width": image.width, "height": image.height},
            "style_ref": {"style_id": style_id, "version": style_version, "payload_sha256": style_hash},
            "feature_map": None,
            "provider_job": provider_job,
            "proxies": {"grid_preview": proxy, "palette_preview": palette_proxy, "quality_report": quality},
        }
    )
    contact_path, contact_hash = _render_contact_sheet(root, candidate_set)
    candidate_set["contact_sheet"] = {"path": contact_path, "sha256": contact_hash}
    candidate_set_hash = _save_candidate_set(root, project, candidate_set_path, candidate_set)
    project["artifacts"]["candidate_contact_sheet"] = contact_path
    transition = transition_project(
        project,
        "candidates_ready",
        allowed_from={"spec_locked", "candidates_ready"},
        reason="local_candidate_registered",
    )
    update_project(root, project)
    append_event(
        root,
        {
            "event": "candidate_registered",
            "candidate_set_id": candidate_set["candidate_set_id"],
            "candidate_set_payload_sha256": candidate_set_hash,
            "candidate_id": candidate_id,
            "candidate_sha256": digest,
            "style_id": style_id,
            "style_version": style_version,
            "style_pack_payload_sha256": style_hash,
            "style_pack_path": style_path.name,
            "provider": provider,
            **transition,
        },
    )
    return {
        "status": "success",
        "command": "candidate register",
        "artifacts": {
            "candidate": target.relative_to(root).as_posix(),
            "grid_proxy": proxy["path"],
            "palette_proxy": palette_proxy["path"],
            "quality_report": quality["path"],
            "candidate_set": candidate_set_path.relative_to(root).as_posix(),
            "contact_sheet": contact_path,
        },
        "warnings": ["palette proxy 是候选阶段近似预演，不等同最终制造网格", "特征存活率仍需用户在最终网格确认"],
        "candidate_id": candidate_id,
        "candidate_set_id": candidate_set["candidate_set_id"],
    }


def register_provider_output(
    project_path: str,
    output_path: str,
    *,
    style_id: str,
    style_version: str,
    source_path: str,
    provider_job: dict[str, Any],
    provider_job_manifest: str,
    label: str | None = None,
) -> dict[str, Any]:
    """Register one external Provider output through the deterministic QC boundary.

    Provider packages may create candidate images and job manifests, but this
    function is their only supported bridge into the candidate set. It copies
    the image, hashes it, builds both proxies, runs deterministic QC and never
    writes a manufacturing ``grid.json``.
    """

    provider = provider_job.get("provider")
    if not isinstance(provider, str) or not provider:
        raise ConstraintError("provider job 缺少 provider")
    return register_candidate(
        project_path,
        output_path,
        style_id=style_id,
        style_version=style_version,
        source_path=source_path,
        label=label,
        provider=provider,
        provider_job=provider_job,
        provider_job_manifest=provider_job_manifest,
    )


def rebuild_contact_sheet(project_path: str) -> dict[str, Any]:
    root, project = load_project(project_path)
    path, candidate_set, _ = _load_candidate_set(root, project)
    contact_path, contact_hash = _render_contact_sheet(root, candidate_set)
    candidate_set["contact_sheet"] = {"path": contact_path, "sha256": contact_hash}
    _save_candidate_set(root, project, path, candidate_set)
    project["artifacts"]["candidate_contact_sheet"] = contact_path
    update_project(root, project)
    append_event(root, {"event": "candidate_contact_sheet_rebuilt", "candidate_set_id": candidate_set["candidate_set_id"], "path": contact_path})
    return {"status": "success", "command": "candidate contact-sheet", "artifacts": {"contact_sheet": contact_path}, "warnings": []}


def select_candidate(project_path: str, candidate_id: str, *, selected_by: str = "user") -> dict[str, Any]:
    root, project = load_project(project_path)
    path, candidate_set, _ = _load_candidate_set(root, project)
    candidate = next((item for item in candidate_set["candidates"] if item["candidate_id"] == candidate_id), None)
    if candidate is None:
        raise InputError(f"candidate set 中不存在: {candidate_id}")
    candidate_set["status"] = "selected"
    candidate_set["selection"] = {"candidate_id": candidate_id, "selected_by": selected_by}
    candidate_set_hash = _save_candidate_set(root, project, path, candidate_set)
    project["selected_candidate_id"] = candidate_id
    transition = transition_project(
        project,
        "candidate_selected",
        allowed_from={"candidates_ready"},
        reason="user_selected_candidate",
    )
    update_project(root, project)
    append_event(
        root,
        {
            "event": "candidate_selected",
            "candidate_set_id": candidate_set["candidate_set_id"],
            "candidate_set_payload_sha256": candidate_set_hash,
            "candidate_id": candidate_id,
            "candidate_sha256": candidate["sha256"],
            "selected_by": selected_by,
            **transition,
        },
    )
    return {
        "status": "success",
        "command": "candidate select",
        "artifacts": {"candidate": candidate["path"], "candidate_set": path.relative_to(root).as_posix()},
        "warnings": [],
        "candidate_id": candidate_id,
        "candidate_sha256": candidate["sha256"],
    }


def selected_candidate(root: Path, project: dict[str, Any]) -> dict[str, Any] | None:
    candidate_id = project.get("selected_candidate_id")
    if not candidate_id:
        return None
    _, candidate_set, _ = _load_candidate_set(root, project)
    candidate = next((item for item in candidate_set["candidates"] if item["candidate_id"] == candidate_id), None)
    if candidate is None:
        raise ConstraintError("项目选择的 candidate 不在活动 candidate set 中")
    return candidate


def list_candidates(project_path: str) -> dict[str, Any]:
    root, project = load_project(project_path)
    _, candidate_set, _ = _load_candidate_set(root, project)
    return {
        "status": "success",
        "command": "candidate list",
        "artifacts": {"contact_sheet": candidate_set["contact_sheet"]["path"] if candidate_set["contact_sheet"] else None},
        "warnings": [],
        "candidate_set_id": candidate_set["candidate_set_id"],
        "state": project["state"],
        "selection": candidate_set["selection"],
        "candidates": candidate_set["candidates"],
    }
