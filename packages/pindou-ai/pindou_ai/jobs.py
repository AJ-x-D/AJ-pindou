from __future__ import annotations

import copy
import shutil
from collections.abc import Callable
from datetime import datetime, timezone
from importlib.resources import files
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from PIL import Image

from pindou_ai.canonical import (
    canonical_sha256,
    file_sha256,
    read_json,
    write_json_atomic,
)
from pindou_ai.errors import ApprovalError, PlanError, ProviderError
from pindou_ai.providers.base import CandidateProvider
from pindou_ai.providers.fake import FakeProvider
from pindou_ai.providers.openai_images import OpenAIImagesProvider

PRIVACY_NOTICE_VERSION = "2026-08-09"
PRIVACY_NOTICE = (
    "Executing a remote provider uploads the source image and composed prompt to that provider. "
    "OpenAI states API data is not used for training unless the customer opts in, but default abuse-monitoring "
    "logs can be retained for up to 30 days. Do not upload an image without the subject's permission."
)
FAKE_PRIVACY_NOTICE = (
    "The fake provider runs locally for tests and does not upload the source image or prompt."
)
MEMBERSHIP_LOCAL_NOTICE = (
    "This automated OpenAI provider uses Platform API billing. To avoid additional API charges, "
    "use built-in ChatGPT/Codex image generation when it is included in your plan or workspace, "
    "download the candidate image, and register it with the core 'candidate register' local-file flow. "
    "ChatGPT/Codex included usage and Platform API billing are separate; free or promotional API credits, "
    "when available, may offset API charges."
)
EXPLICIT_API_OPT_IN_NOTICE = (
    "Platform API is never an automatic fallback when ChatGPT/Codex included image generation "
    "is unavailable, rate-limited, or exhausted. Report the included-usage status first, propose "
    "this API route as an option, and create or execute a provider plan only after the user explicitly opts in."
)
PRICING_SOURCE = (
    "https://developers.openai.com/api/docs/guides/image-generation#calculating-costs"
)
PRICING_AS_OF = "2026-08-09"

_GPT_IMAGE_2_OUTPUT_USD = {
    ("1024x1024", "low"): 0.006,
    ("1024x1024", "medium"): 0.053,
    ("1024x1024", "high"): 0.211,
    ("1024x1536", "low"): 0.005,
    ("1024x1536", "medium"): 0.041,
    ("1024x1536", "high"): 0.165,
    ("1536x1024", "low"): 0.005,
    ("1536x1024", "medium"): 0.041,
    ("1536x1024", "high"): 0.165,
}

_PROVIDER_CAPABILITIES = {
    "openai-images": {
        "image-reference",
        "identity-reference",
        "mask",
        "exact-resolution",
    },
    "fake": {
        "image-reference",
        "identity-reference",
        "mask",
        "exact-resolution",
        "discrete-palette",
        "pose-control",
    },
}

INCLUDED_GENERATION_STATUSES = (
    "included_available",
    "included_unknown",
    "included_exhausted",
    "included_rate_limited",
    "included_unavailable",
)
_INCLUDED_STATUS_REPORT_REQUIRED = {
    "included_exhausted",
    "included_rate_limited",
    "included_unavailable",
}


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _validator() -> Draft202012Validator:
    schema = read_json(
        Path(str(files("pindou_ai.resources").joinpath("provider-job.schema.json")))
    )
    return Draft202012Validator(schema)


def validate_manifest(manifest: dict[str, Any]) -> None:
    errors = sorted(
        _validator().iter_errors(manifest), key=lambda item: list(item.absolute_path)
    )
    if errors:
        first = errors[0]
        location = "/".join(str(part) for part in first.absolute_path) or "<root>"
        raise PlanError(
            f"provider job manifest invalid at {location}: {first.message}",
            category="manifest_invalid",
        )


def _next_job_id(root: Path) -> str:
    maximum = 0
    directory = root / "provider-jobs"
    if directory.exists():
        for path in directory.iterdir():
            if path.is_dir() and path.name.startswith("provider-job-"):
                suffix = path.name.removeprefix("provider-job-")
                if suffix.isdigit():
                    maximum = max(maximum, int(suffix))
    return f"provider-job-{maximum + 1:04d}"


def _inside(root: Path, path: Path) -> Path:
    resolved = path.resolve()
    try:
        resolved.relative_to(root.resolve())
    except ValueError as exc:
        raise PlanError(
            f"path is outside project: {resolved}", category="path_escape"
        ) from exc
    return resolved


def _source_details(path: Path) -> tuple[str, int, int]:
    try:
        with Image.open(path) as image:
            image.load()
            image_format = image.format
            width, height = image.size
    except Exception as exc:
        raise PlanError(
            f"source image is unreadable: {path}", category="input_unreadable"
        ) from exc
    mime = (
        Image.MIME.get(image_format or "")
        or f"image/{(image_format or 'unknown').lower()}"
    )
    return mime, width, height


def _compose_prompt(style: dict[str, Any], project: dict[str, Any]) -> str:
    negative = ", ".join(style["prompt"]["negative"])
    composition = style["composition"]
    visual = style["visual"]
    board = project["board"]
    return (
        f"{style['prompt']['positive']} "
        f"Composition: {composition['crop']} crop, subject about {composition['subject_fill_percent']}% of frame, "
        f"safe margin {composition['safe_margin_cells']} target grid cells. "
        f"Visual constraints: {visual['outline']} outline, {visual['shading_steps']} shading steps, "
        f"large connected regions, approximately {visual['color_budget']} dominant colors, "
        f"background detail {visual['background_detail']}. "
        f"The image will later be deterministically previewed at {board['grid_w']}x{board['grid_h']} cells. "
        f"Avoid: {negative}. Do not draw a bead grid, labels, text, or watermarks."
    )


def _cost_estimate(
    provider_id: str, *, count: int, size: str, quality: str, max_retries: int
) -> dict[str, Any]:
    if provider_id == "fake":
        per_image = 0.0
    else:
        try:
            per_image = _GPT_IMAGE_2_OUTPUT_USD[(size, quality)]
        except KeyError as exc:
            raise PlanError(
                "No pinned GPT Image 2 output estimate exists for this size/quality",
                category="pricing_unknown",
            ) from exc
    attempts = 1 + max_retries
    return {
        "currency": "USD",
        "per_image_output_usd": per_image,
        "expected_output_usd": round(per_image * count, 6),
        "maximum_output_usd": round(per_image * count * attempts, 6),
        "input_text_and_image_cost_included": False,
        "billing_hard_cap": False,
        "pricing_as_of": PRICING_AS_OF,
        "pricing_source": PRICING_SOURCE,
    }


def _api_plan_gate(
    provider_id: str,
    *,
    included_generation_status: str,
    included_status_reported: bool,
    confirm_api_opt_in: bool,
) -> dict[str, Any] | None:
    """Enforce the included-first policy before any provider job is created."""
    if provider_id == "fake":
        return None
    if included_generation_status not in INCLUDED_GENERATION_STATUSES:
        raise PlanError(
            "included_generation_status must be one of: "
            + ", ".join(INCLUDED_GENERATION_STATUSES),
            category="argument_invalid",
        )
    if not confirm_api_opt_in:
        raise ApprovalError(
            "Platform API was not explicitly selected; use included generation or the local-file flow first",
            category="api_opt_in_required",
        )
    if (
        included_generation_status in _INCLUDED_STATUS_REPORT_REQUIRED
        and not included_status_reported
    ):
        raise ApprovalError(
            "included generation exhaustion, rate limiting, or unavailability must be reported before planning Platform API usage",
            category="included_status_report_required",
        )
    return {
        "status": included_generation_status,
        "status_reported": bool(included_status_reported),
        "api_opt_in_confirmed": True,
    }


def plan_job(
    project_path: str,
    source_path: str,
    style_pack_path: str | None = None,
    *,
    style_id: str | None = None,
    style_version: str = "1.0.0",
    provider_id: str = "openai-images",
    model: str = "gpt-image-2",
    model_snapshot: str | None = "gpt-image-2-2026-04-21",
    count: int = 3,
    size: str = "1024x1024",
    quality: str = "medium",
    timeout_seconds: int = 300,
    max_retries: int = 1,
    included_generation_status: str = "included_unknown",
    included_status_reported: bool = False,
    confirm_api_opt_in: bool = False,
    now: Callable[[], str] = _utcnow,
) -> dict[str, Any]:
    if provider_id not in {"openai-images", "fake"}:
        raise PlanError(
            f"unsupported provider: {provider_id}", category="provider_unknown"
        )
    if not 1 <= count <= 10:
        raise PlanError("count must be between 1 and 10", category="argument_invalid")
    if max_retries not in {0, 1}:
        raise PlanError("max_retries must be 0 or 1", category="argument_invalid")
    if not 30 <= timeout_seconds <= 600:
        raise PlanError(
            "timeout_seconds must be between 30 and 600", category="argument_invalid"
        )
    included_generation = _api_plan_gate(
        provider_id,
        included_generation_status=included_generation_status,
        included_status_reported=included_status_reported,
        confirm_api_opt_in=confirm_api_opt_in,
    )
    root = Path(project_path).resolve()
    project_file = root / "project.json"
    if not project_file.is_file():
        raise PlanError(
            f"project.json not found: {project_file}", category="project_unreadable"
        )
    project = read_json(project_file)
    if project.get("state") not in {"spec_locked", "candidates_ready"}:
        raise PlanError(
            f"project state cannot plan candidates: {project.get('state')}",
            category="state_conflict",
        )
    source = Path(source_path).resolve()
    if not source.is_file():
        raise PlanError("source image is unreadable", category="input_unreadable")
    if (style_pack_path is None) == (style_id is None):
        raise PlanError(
            "provide exactly one of style_pack_path or style_id",
            category="argument_invalid",
        )
    if style_pack_path is not None:
        style_path = Path(style_pack_path).resolve()
        if not style_path.is_file():
            raise PlanError("style pack is unreadable", category="input_unreadable")
        style = read_json(style_path)
    else:
        try:
            from pindou_core.errors import PindouError
            from pindou_core.style import load_style_pack

            style, _, style_path = load_style_pack(str(style_id), style_version)
        except PindouError as exc:
            raise PlanError(
                f"bundled style pack is unavailable: {style_id}@{style_version}",
                category="style_invalid",
            ) from exc
    required_style_keys = {
        "style_id",
        "version",
        "prompt",
        "composition",
        "visual",
        "provider_capabilities",
    }
    if not required_style_keys.issubset(style):
        raise PlanError(
            "style pack is missing provider fields", category="style_invalid"
        )
    try:
        from pindou_core.errors import PindouError
        from pindou_core.style import load_style_pack

        _, bundled_style_hash, _ = load_style_pack(style["style_id"], style["version"])
    except PindouError as exc:
        raise PlanError(
            "style pack is not registered in the deterministic core",
            category="style_invalid",
        ) from exc
    if canonical_sha256(style) != bundled_style_hash:
        raise PlanError(
            "style pack payload differs from the registered core style pack",
            category="style_hash_mismatch",
        )
    configured_style = project.get("design", {}).get("style")
    if isinstance(configured_style, str):
        style_matches = configured_style in {
            style["style_id"],
            f"{style['style_id']}@{style['version']}",
        }
    elif isinstance(configured_style, dict):
        style_matches = (
            configured_style.get("style_id") == style["style_id"]
            and configured_style.get("version") == style["version"]
        )
    else:
        style_matches = configured_style is None
    if not style_matches:
        raise PlanError(
            "provider style conflicts with the active project spec",
            category="style_conflict",
        )
    required_capabilities = set(style["provider_capabilities"])
    missing_capabilities = required_capabilities - _PROVIDER_CAPABILITIES[provider_id]
    if "image-reference" not in required_capabilities:
        raise PlanError(
            "style pack does not declare image-reference capability",
            category="capability_mismatch",
        )
    if missing_capabilities:
        raise PlanError(
            f"provider lacks required capabilities: {', '.join(sorted(missing_capabilities))}",
            category="capability_mismatch",
        )

    job_id = _next_job_id(root)
    job_dir = root / "provider-jobs" / job_id
    manifest_path = job_dir / "manifest.json"
    if manifest_path.exists():
        raise PlanError(
            f"provider job already exists: {manifest_path}",
            category="overwrite_refused",
        )
    job_dir.mkdir(parents=True, exist_ok=False)
    source_suffix = source.suffix.lower() or ".img"
    copied_source = job_dir / f"input{source_suffix}"
    shutil.copy2(source, copied_source)
    mime, width, height = _source_details(copied_source)

    adapter_version = "1"
    endpoint = OpenAIImagesProvider.endpoint if provider_id == "openai-images" else None
    prompt = _compose_prompt(style, project)
    request = {
        "prompt": prompt,
        "prompt_sha256": canonical_sha256(prompt),
        "count": count,
        "size": size,
        "quality": quality,
        "output_format": "png",
        "moderation": "auto",
        "timeout_seconds": timeout_seconds,
        "max_retries": max_retries,
    }
    estimate = _cost_estimate(
        provider_id, count=count, size=size, quality=quality, max_retries=max_retries
    )
    created = now()
    remote_upload = provider_id != "fake"
    privacy_notice = PRIVACY_NOTICE if remote_upload else FAKE_PRIVACY_NOTICE
    manifest: dict[str, Any] = {
        "schema_version": "1.0.0",
        "provider_job_id": job_id,
        "project_id": project["project_id"],
        "status": "planned",
        "provider": {
            "id": provider_id,
            "adapter_version": adapter_version,
            "endpoint": endpoint,
        },
        "model": {"id": model, "snapshot": model_snapshot},
        "spec_ref": {
            "revision_id": project["active_spec_revision_id"],
            "payload_sha256": next(
                item["spec_payload_sha256"]
                for item in project["spec_revisions"]
                if item["spec_revision_id"] == project["active_spec_revision_id"]
            ),
        },
        "style_ref": {
            "style_id": style["style_id"],
            "version": style["version"],
            "payload_sha256": canonical_sha256(style),
        },
        "source": {
            "path": copied_source.relative_to(root).as_posix(),
            "sha256": file_sha256(copied_source),
            "mime_type": mime,
            "dimensions": {"width": width, "height": height},
        },
        "privacy": {
            "notice_version": PRIVACY_NOTICE_VERSION,
            "notice": privacy_notice,
            "remote_upload": remote_upload,
        },
        "included_generation": included_generation,
        "request": request,
        "parameters_sha256": canonical_sha256(
            {
                "provider": provider_id,
                "model": {"id": model, "snapshot": model_snapshot},
                "style_sha256": canonical_sha256(style),
                "source_sha256": file_sha256(copied_source),
                "included_generation": included_generation,
                "request": request,
            }
        ),
        "approval": None,
        "attempts": [],
        "outputs": [],
        "usage": None,
        "cost": {"estimate": estimate, "actual": None},
        "created_at": created,
        "updated_at": created,
    }
    validate_manifest(manifest)
    write_json_atomic(manifest_path, manifest)
    if remote_upload:
        warnings = [
            MEMBERSHIP_LOCAL_NOTICE,
            EXPLICIT_API_OPT_IN_NOTICE,
            PRIVACY_NOTICE,
            "The estimate covers output only; input image/text charges are additional.",
            "The approved amount is a local preflight guard, not a provider-side billing hard cap.",
            "A timeout or retry can leave billing status unknown.",
        ]
        billing_mode = "platform-api"
        fallback_policy = "explicit-user-opt-in-only"
    else:
        warnings = [FAKE_PRIVACY_NOTICE]
        billing_mode = "offline-test"
        fallback_policy = "not-applicable"
    return {
        "status": "success",
        "command": "provider plan",
        "artifacts": {
            "provider_job_manifest": manifest_path.relative_to(root).as_posix()
        },
        "warnings": warnings,
        "billing_mode": billing_mode,
        "fallback_policy": fallback_policy,
        "included_generation": included_generation,
        "provider_job_id": job_id,
        "estimated_maximum_output_cost_usd": estimate["maximum_output_usd"],
        "manifest_payload_sha256": canonical_sha256(manifest),
    }


def execute_job(
    project_path: str,
    job_id: str,
    *,
    approve_upload: bool,
    approved_max_cost_usd: float,
    approved_by: str,
    api_key: str | None = None,
    provider_override: CandidateProvider | None = None,
    now: Callable[[], str] = _utcnow,
) -> dict[str, Any]:
    root = Path(project_path).resolve()
    job_dir = _inside(root, root / "provider-jobs" / job_id)
    manifest_path = job_dir / "manifest.json"
    if not manifest_path.is_file():
        raise PlanError(f"provider job not found: {job_id}", category="job_unreadable")
    manifest = read_json(manifest_path)
    validate_manifest(manifest)
    if manifest["status"] != "planned":
        raise ApprovalError(
            f"provider job is not planned: {manifest['status']}",
            category="state_conflict",
        )
    is_remote = bool(manifest["privacy"]["remote_upload"])
    if is_remote and not approve_upload:
        raise ApprovalError(
            "remote image upload was not explicitly approved",
            category="privacy_unapproved",
        )
    estimate = float(manifest["cost"]["estimate"]["maximum_output_usd"])
    if approved_max_cost_usd < estimate:
        raise ApprovalError(
            f"approved maximum USD {approved_max_cost_usd:.6f} is below output estimate {estimate:.6f}",
            category="cost_unapproved",
        )
    if not approved_by.strip():
        raise ApprovalError(
            "approved_by must not be empty", category="approval_invalid"
        )
    manifest["approval"] = {
        "approved_by": approved_by,
        "approved_at": now(),
        "privacy_notice_version": manifest["privacy"]["notice_version"],
        "remote_upload_approved": bool(approve_upload),
        "approved_max_cost_usd": approved_max_cost_usd,
        "cost_limit_enforcement": "local-preflight-only",
    }
    manifest["status"] = "running"
    manifest["updated_at"] = now()
    validate_manifest(manifest)
    write_json_atomic(manifest_path, manifest)
    provider: CandidateProvider
    if provider_override is not None:
        provider = provider_override
    elif manifest["provider"]["id"] == "openai-images":
        provider = OpenAIImagesProvider()
    elif manifest["provider"]["id"] == "fake":
        provider = FakeProvider()
    else:
        raise PlanError(
            f"unsupported provider: {manifest['provider']['id']}",
            category="provider_unknown",
        )
    working = copy.deepcopy(manifest)
    try:
        completed = provider.execute(working, job_dir, api_key=api_key)
        completed["status"] = "succeeded"
        completed["updated_at"] = now()
        validate_manifest(completed)
        write_json_atomic(manifest_path, completed)
    except ProviderError as exc:
        failed = working
        failed["status"] = "failed"
        failed["updated_at"] = now()
        failed["failure"] = {
            "category": exc.category,
            "message": exc.message,
            "details": exc.details,
        }
        validate_manifest(failed)
        write_json_atomic(manifest_path, failed)
        raise
    return {
        "status": "success",
        "command": "provider execute",
        "artifacts": {
            "provider_job_manifest": manifest_path.relative_to(root).as_posix(),
            "candidate_outputs": [item["path"] for item in completed["outputs"]],
        },
        "warnings": [
            "Provider outputs are unselected candidates; core registration and user selection are still required.",
            "Provider response usage does not contain an authoritative billed USD amount.",
        ],
        "provider_job_id": job_id,
        "manifest_payload_sha256": canonical_sha256(completed),
        "handoff": {
            "provider": completed["provider"]["id"],
            "provider_version": completed["provider"]["adapter_version"],
            "model": completed["model"]["id"],
            "model_version": completed["model"]["snapshot"],
            "parameters_sha256": completed["parameters_sha256"],
            "manifest_path": manifest_path.relative_to(root).as_posix(),
            "manifest_sha256": canonical_sha256(completed),
            "outputs": completed["outputs"],
        },
    }


def register_job_outputs(project_path: str, job_id: str) -> dict[str, Any]:
    """Register successful outputs through pindou-core without selecting them.

    The immutable Provider manifest is not changed: core candidates retain its
    exact hash. Registration progress is written to a separate sidecar so a
    partially completed retry does not duplicate already registered outputs.
    """

    from pindou_core.candidates.service import register_provider_output

    root = Path(project_path).resolve()
    job_dir = _inside(root, root / "provider-jobs" / job_id)
    manifest_path = job_dir / "manifest.json"
    if not manifest_path.is_file():
        raise PlanError(f"provider job not found: {job_id}", category="job_unreadable")
    manifest = read_json(manifest_path)
    validate_manifest(manifest)
    if manifest["status"] != "succeeded":
        raise PlanError(
            f"provider job is not succeeded: {manifest['status']}",
            category="state_conflict",
        )
    project = read_json(root / "project.json")
    if project.get("project_id") != manifest["project_id"]:
        raise PlanError(
            "provider job belongs to another project", category="project_mismatch"
        )
    manifest_hash = canonical_sha256(manifest)
    source_path = _inside(root, root / manifest["source"]["path"])
    if (
        not source_path.is_file()
        or file_sha256(source_path) != manifest["source"]["sha256"]
    ):
        raise PlanError(
            "provider source is missing or changed", category="input_changed"
        )

    registration_path = job_dir / "registration.json"
    if registration_path.is_file():
        registration = read_json(registration_path)
        if registration.get("manifest_payload_sha256") != manifest_hash:
            raise PlanError(
                "registration sidecar refers to another manifest",
                category="hash_mismatch",
            )
    else:
        registration = {
            "schema_version": "1.0.0",
            "provider_job_id": job_id,
            "manifest_path": manifest_path.relative_to(root).as_posix(),
            "manifest_payload_sha256": manifest_hash,
            "registrations": [],
        }
    completed_indices = {
        int(item["output_index"]) for item in registration["registrations"]
    }
    successful_attempt = next(
        (
            item
            for item in reversed(manifest["attempts"])
            if item["status"] == "succeeded"
        ),
        None,
    )
    if successful_attempt is None:
        raise PlanError(
            "succeeded manifest has no successful attempt", category="manifest_invalid"
        )
    actual_cost = manifest["cost"]["actual"]
    total_actual = actual_cost.get("amount") if isinstance(actual_cost, dict) else None
    output_count = len(manifest["outputs"])
    if total_actual is None:
        per_output_cost = float(manifest["cost"]["estimate"]["per_image_output_usd"])
        billing_status = "estimated"
    else:
        per_output_cost = float(total_actual) / max(1, output_count)
        billing_status = "charged" if per_output_cost > 0 else "not-billed"
    for output in manifest["outputs"]:
        output_index = int(output["index"])
        if output_index in completed_indices:
            continue
        output_path = _inside(root, root / output["path"])
        if not output_path.is_file() or file_sha256(output_path) != output["sha256"]:
            raise PlanError(
                f"provider output is missing or changed: {output['path']}",
                category="output_changed",
            )
        provider_job = {
            "provider": manifest["provider"]["id"],
            "provider_version": manifest["provider"]["adapter_version"],
            "model": manifest["model"]["id"],
            "model_version": manifest["model"]["snapshot"],
            "attempt": int(successful_attempt["attempt"]),
            "parameters_sha256": manifest["parameters_sha256"],
            "request_id": successful_attempt["request_id"],
            # Keep the exact 1-based output index recorded in the immutable
            # provider manifest.  Translating it here would make the candidate
            # metadata disagree with both the manifest and registration sidecar.
            "output_index": output_index,
            "billing_status": billing_status,
            "cost": {"currency": "USD", "amount": round(per_output_cost, 9)},
        }
        result = register_provider_output(
            str(root),
            str(output_path),
            style_id=manifest["style_ref"]["style_id"],
            style_version=manifest["style_ref"]["version"],
            source_path=str(source_path),
            provider_job=provider_job,
            provider_job_manifest=str(manifest_path),
            label=f"{manifest['style_ref']['style_id']} / provider output {output_index}",
        )
        registration["registrations"].append(
            {
                "output_index": output_index,
                "output_sha256": output["sha256"],
                "candidate_id": result["candidate_id"],
                "candidate_set_id": result["candidate_set_id"],
            }
        )
        write_json_atomic(registration_path, registration)
    return {
        "status": "success",
        "command": "provider register",
        "artifacts": {
            "provider_job_manifest": manifest_path.relative_to(root).as_posix(),
            "registration": registration_path.relative_to(root).as_posix(),
        },
        "warnings": ["Candidates are registered but not selected."],
        "provider_job_id": job_id,
        "registrations": registration["registrations"],
    }
