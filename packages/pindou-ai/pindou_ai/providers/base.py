from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol


@dataclass(frozen=True)
class HTTPResponse:
    status_code: int
    headers: dict[str, str]
    body: bytes


class HTTPTransport(Protocol):
    def post_multipart(
        self,
        *,
        url: str,
        headers: dict[str, str],
        fields: dict[str, str],
        files: list[tuple[str, Path, str]],
        timeout_seconds: float,
    ) -> HTTPResponse: ...


class CandidateProvider(Protocol):
    provider_id: str
    adapter_version: str

    def execute(
        self, manifest: dict[str, Any], job_dir: Path, *, api_key: str | None = None
    ) -> dict[str, Any]: ...
