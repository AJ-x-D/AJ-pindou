from __future__ import annotations

from typing import Any


class PindouAIError(Exception):
    exit_code = 3

    def __init__(
        self, message: str, *, category: str, details: dict[str, Any] | None = None
    ):
        super().__init__(message)
        self.message = message
        self.category = category
        self.details = details or {}


class PlanError(PindouAIError):
    exit_code = 2


class ApprovalError(PindouAIError):
    exit_code = 5


class ProviderError(PindouAIError):
    exit_code = 3


class ProviderHTTPError(ProviderError):
    def __init__(
        self,
        message: str,
        *,
        category: str,
        status_code: int,
        request_id: str | None = None,
        provider_code: str | None = None,
        retryable: bool = False,
        billing_status: str = "not_charged",
    ):
        super().__init__(
            message,
            category=category,
            details={
                "status_code": status_code,
                "request_id": request_id,
                "provider_code": provider_code,
                "retryable": retryable,
                "billing_status": billing_status,
            },
        )
        self.status_code = status_code
        self.request_id = request_id
        self.provider_code = provider_code
        self.retryable = retryable
