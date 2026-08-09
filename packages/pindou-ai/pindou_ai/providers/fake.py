from __future__ import annotations

from pathlib import Path
from typing import Any

from PIL import Image

from pindou_ai.canonical import file_sha256


class FakeProvider:
    """Deterministic offline provider for CI; never opens a network connection."""

    provider_id = "fake"
    adapter_version = "1"

    def execute(
        self, manifest: dict[str, Any], job_dir: Path, *, api_key: str | None = None
    ) -> dict[str, Any]:
        output_dir = job_dir / "outputs"
        output_dir.mkdir(parents=True, exist_ok=True)
        outputs: list[dict[str, Any]] = []
        for index in range(1, int(manifest["request"]["count"]) + 1):
            path = output_dir / f"output-{index:04d}.png"
            color = ((index * 67) % 256, (index * 113) % 256, (index * 173) % 256)
            Image.new("RGB", (64, 64), color).save(path, format="PNG", optimize=False)
            outputs.append(
                {
                    "index": index,
                    "path": path.relative_to(job_dir.parent.parent).as_posix(),
                    "sha256": file_sha256(path),
                    "mime_type": "image/png",
                    "dimensions": {"width": 64, "height": 64},
                }
            )
        manifest["attempts"].append(
            {
                "attempt": 1,
                "status": "succeeded",
                "request_id": "fake-request-0001",
                "error": None,
                "billing_status": "not_charged",
            }
        )
        manifest["usage"] = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
        manifest["outputs"] = outputs
        manifest["cost"]["actual"] = {
            "currency": "USD",
            "amount": 0.0,
            "basis": "fake-provider",
            "billing_confirmed": True,
        }
        return manifest
