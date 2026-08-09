from __future__ import annotations

import base64
import io
import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PIL import Image

from pindou_ai.canonical import file_sha256
from pindou_ai.errors import ProviderError, ProviderHTTPError
from pindou_ai.providers.base import HTTPTransport
from pindou_ai.providers.http import UrllibMultipartTransport


def _error_category(
    status_code: int, provider_code: str | None
) -> tuple[str, bool, str]:
    if provider_code and "moderation" in provider_code.lower():
        return "provider_moderation", False, "not_charged"
    if status_code == 400 or status_code == 422:
        return "provider_invalid_request", False, "not_charged"
    if status_code == 401:
        return "provider_auth", False, "not_charged"
    if status_code == 403:
        return "provider_permission", False, "not_charged"
    if status_code == 404:
        return "provider_not_found", False, "not_charged"
    if status_code == 429:
        return "provider_rate_limited", True, "not_charged"
    if status_code == 408:
        return "provider_timeout", False, "unknown"
    if status_code == 409:
        return "provider_conflict", False, "unknown"
    if status_code >= 500:
        return "provider_transient", True, "unknown"
    return "provider_http", False, "unknown"


class OpenAIImagesProvider:
    provider_id = "openai-images"
    adapter_version = "1"
    endpoint = "https://api.openai.com/v1/images/edits"

    def __init__(
        self,
        transport: HTTPTransport | None = None,
        *,
        sleep_fn: Callable[[float], None] = time.sleep,
    ):
        self.transport = transport or UrllibMultipartTransport()
        self.sleep_fn = sleep_fn

    def _one_attempt(
        self, manifest: dict[str, Any], source: Path, api_key: str
    ) -> tuple[dict[str, Any], str | None]:
        request = manifest["request"]
        response = self.transport.post_multipart(
            url=self.endpoint,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Accept": "application/json",
            },
            fields={
                "model": manifest["model"]["snapshot"] or manifest["model"]["id"],
                "prompt": request["prompt"],
                "n": str(request["count"]),
                "size": request["size"],
                "quality": request["quality"],
                "output_format": "png",
                "moderation": "auto",
            },
            files=[("image[]", source, manifest["source"]["mime_type"])],
            timeout_seconds=float(request["timeout_seconds"]),
        )
        request_id = response.headers.get("x-request-id")
        try:
            payload = json.loads(response.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ProviderError(
                "OpenAI returned a non-JSON response",
                category="provider_bad_response",
                details={
                    "status_code": response.status_code,
                    "request_id": request_id,
                    "retryable": response.status_code >= 500,
                },
            ) from exc
        if not 200 <= response.status_code < 300:
            error = payload.get("error") if isinstance(payload, dict) else None
            provider_code = error.get("code") if isinstance(error, dict) else None
            message = (
                error.get("message")
                if isinstance(error, dict)
                else f"HTTP {response.status_code}"
            )
            category, retryable, billing_status = _error_category(
                response.status_code, provider_code
            )
            raise ProviderHTTPError(
                message,
                category=category,
                status_code=response.status_code,
                request_id=request_id,
                provider_code=provider_code,
                retryable=retryable,
                billing_status=billing_status,
            )
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            raise ProviderError(
                "OpenAI response is missing data[]",
                category="provider_bad_response",
                details={"request_id": request_id, "retryable": False},
            )
        return payload, request_id

    def execute(
        self, manifest: dict[str, Any], job_dir: Path, *, api_key: str | None = None
    ) -> dict[str, Any]:
        if not api_key:
            raise ProviderError(
                "OPENAI_API_KEY is required",
                category="provider_auth",
                details={"retryable": False},
            )
        source = job_dir.parent.parent / manifest["source"]["path"]
        if not source.is_file() or file_sha256(source) != manifest["source"]["sha256"]:
            raise ProviderError(
                "provider source is missing or changed",
                category="provider_input_changed",
                details={"retryable": False},
            )
        max_attempts = 1 + int(manifest["request"]["max_retries"])
        last_error: ProviderError | None = None
        payload: dict[str, Any] | None = None
        request_id: str | None = None
        for attempt_number in range(1, max_attempts + 1):
            try:
                payload, request_id = self._one_attempt(manifest, source, api_key)
                manifest["attempts"].append(
                    {
                        "attempt": attempt_number,
                        "status": "succeeded",
                        "request_id": request_id,
                        "error": None,
                        "billing_status": "estimated",
                    }
                )
                break
            except ProviderError as exc:
                retryable = bool(exc.details.get("retryable"))
                billing_status = str(
                    exc.details.get(
                        "billing_status", "unknown" if retryable else "not_charged"
                    )
                )
                manifest["attempts"].append(
                    {
                        "attempt": attempt_number,
                        "status": "failed",
                        "request_id": exc.details.get("request_id"),
                        "error": {
                            "category": exc.category,
                            "message": exc.message,
                            **exc.details,
                        },
                        "billing_status": billing_status,
                    }
                )
                last_error = exc
                if not retryable or attempt_number >= max_attempts:
                    raise
                self.sleep_fn(float(attempt_number))
        if payload is None:
            assert last_error is not None
            raise last_error

        output_dir = job_dir / "outputs"
        output_dir.mkdir(parents=True, exist_ok=True)
        outputs: list[dict[str, Any]] = []
        for index, item in enumerate(payload["data"], start=1):
            encoded = item.get("b64_json") if isinstance(item, dict) else None
            if not isinstance(encoded, str):
                raise ProviderError(
                    "OpenAI output is missing b64_json",
                    category="provider_bad_response",
                    details={"request_id": request_id, "retryable": False},
                )
            try:
                content = base64.b64decode(encoded, validate=True)
                with Image.open(io.BytesIO(content)) as image:
                    image.load()
                    width, height = image.size
                    detected_format = image.format
            except Exception as exc:
                raise ProviderError(
                    "OpenAI output is not a valid image",
                    category="provider_bad_response",
                    details={"request_id": request_id, "retryable": False},
                ) from exc
            if detected_format != "PNG":
                raise ProviderError(
                    "OpenAI output did not honor output_format=png",
                    category="provider_bad_response",
                    details={"request_id": request_id, "retryable": False},
                )
            path = output_dir / f"output-{index:04d}.png"
            temporary = path.with_name(f".{path.name}.tmp")
            temporary.write_bytes(content)
            temporary.replace(path)
            outputs.append(
                {
                    "index": index,
                    "path": path.relative_to(job_dir.parent.parent).as_posix(),
                    "sha256": file_sha256(path),
                    "mime_type": "image/png",
                    "dimensions": {"width": width, "height": height},
                }
            )
            manifest["outputs"] = list(outputs)
        if len(outputs) != int(manifest["request"]["count"]):
            raise ProviderError(
                "OpenAI returned fewer outputs than requested",
                category="provider_partial_response",
                details={"request_id": request_id, "retryable": False},
            )
        manifest["usage"] = payload.get("usage")
        manifest["outputs"] = outputs
        manifest["cost"]["actual"] = {
            "currency": "USD",
            "amount": None,
            "basis": "provider_usage_without_billing_amount",
            "billing_confirmed": False,
        }
        return manifest
