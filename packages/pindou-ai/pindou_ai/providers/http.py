from __future__ import annotations

import mimetypes
import socket
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from pindou_ai.errors import ProviderError
from pindou_ai.providers.base import HTTPResponse


class UrllibMultipartTransport:
    """Small dependency-free multipart transport with an injectable test seam."""

    def post_multipart(
        self,
        *,
        url: str,
        headers: dict[str, str],
        fields: dict[str, str],
        files: list[tuple[str, Path, str]],
        timeout_seconds: float,
    ) -> HTTPResponse:
        boundary = f"pindou-{uuid.uuid4().hex}"
        chunks: list[bytes] = []
        for name, value in fields.items():
            chunks.extend(
                [
                    f"--{boundary}\r\n".encode(),
                    f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode(),
                    value.encode("utf-8"),
                    b"\r\n",
                ]
            )
        for name, path, mime_type in files:
            safe_name = path.name.replace('"', "_")
            mime = (
                mime_type
                or mimetypes.guess_type(path.name)[0]
                or "application/octet-stream"
            )
            chunks.extend(
                [
                    f"--{boundary}\r\n".encode(),
                    f'Content-Disposition: form-data; name="{name}"; filename="{safe_name}"\r\n'.encode(),
                    f"Content-Type: {mime}\r\n\r\n".encode(),
                    path.read_bytes(),
                    b"\r\n",
                ]
            )
        chunks.append(f"--{boundary}--\r\n".encode())
        request_headers = dict(headers)
        request_headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        request = urllib.request.Request(
            url, data=b"".join(chunks), headers=request_headers, method="POST"
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
                return HTTPResponse(
                    status_code=int(response.status),
                    headers={
                        key.lower(): value for key, value in response.headers.items()
                    },
                    body=response.read(),
                )
        except urllib.error.HTTPError as exc:
            return HTTPResponse(
                status_code=int(exc.code),
                headers={key.lower(): value for key, value in exc.headers.items()},
                body=exc.read(),
            )
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            category = (
                "provider_timeout"
                if isinstance(exc, (TimeoutError, socket.timeout))
                else "provider_connection"
            )
            raise ProviderError(
                str(exc),
                category=category,
                details={"retryable": False, "billing_status": "unknown"},
            ) from exc
